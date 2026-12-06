"""Homelab domain validation and execution for controlled actions."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bridge.audit import redact_text
from bridge.policy import BridgeConfig, PolicyViolationError, validate_service_id

HOMELAB_ACTIONS = frozenset({"homelab_restart_service", "homelab_run_maintenance_script"})
MAX_ACTION_OUTPUT_CHARS = 4096


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _load_homelab_allowlist_or_deny(path: Path | None, *, for_execution: bool) -> Any:
    try:
        from bridge.adapters.homelab import load_homelab_allowlist
    except ModuleNotFoundError as exc:
        err = "Homelab adapter is not installed"
        raise (PermissionError(err) if for_execution else PolicyViolationError(err)) from exc
    return load_homelab_allowlist(path)


def validate_homelab_action(
    action_name: str,
    args: dict[str, Any],
    *,
    cfg: BridgeConfig,
    for_execution: bool,
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Validate and canonicalize homelab action arguments against the allowlist."""
    if action_name == "homelab_restart_service":
        allowed_keys = {"service_name", "kind", "unit_name", "systemd_scope"}
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        service_name = validate_service_id(args.get("service_name"))
        try:
            allowlist = _load_homelab_allowlist_or_deny(
                cfg.homelab_config_path, for_execution=for_execution
            )
        except PermissionError as exc:
            raise denied_exc_cls(str(exc)) from exc
        spec = allowlist.services.get(service_name)
        if spec is None:
            err = f"Service {service_name!r} is not in the homelab allowlist"
            raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        if not spec.allow_restart or spec.kind not in {"systemd", "windows_service"}:
            err = f"Service {service_name!r} is not approved for restart"
            raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        canonical: dict[str, Any] = {
            "service_name": service_name,
            "kind": spec.kind,
            "unit_name": spec.unit_name,
            "systemd_scope": spec.systemd_scope,
        }
        for k in ("kind", "unit_name", "systemd_scope"):
            if k in args and args[k] != canonical[k]:
                err = f"Service {service_name!r} configuration changed for {k}"
                raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        return canonical

    if action_name == "homelab_run_maintenance_script":
        allowed_keys = {"script_id", "path", "sha256", "args"}
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        script_id = validate_service_id(args.get("script_id"))
        try:
            allowlist = _load_homelab_allowlist_or_deny(
                cfg.homelab_config_path, for_execution=for_execution
            )
        except PermissionError as exc:
            raise denied_exc_cls(str(exc)) from exc
        script_spec = allowlist.maintenance_scripts.get(script_id)
        if script_spec is None:
            err = f"Maintenance script {script_id!r} is not in the homelab allowlist"
            raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        script_path = Path(script_spec.path)
        if not script_path.is_file():
            err = f"Maintenance script file missing: {script_path.name}"
            raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        actual_hash = _sha256_file(script_path)
        if actual_hash != script_spec.sha256:
            err = f"Maintenance script SHA-256 mismatch for {script_id!r}"
            raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        canonical = {
            "script_id": script_id,
            "path": script_spec.path,
            "sha256": script_spec.sha256,
            "args": list(script_spec.args),
        }
        for k in ("path", "sha256", "args"):
            if k in args and args[k] != canonical[k]:
                err = f"Maintenance script {script_id!r} specification mismatch for {k}"
                raise denied_exc_cls(err) if for_execution else PolicyViolationError(err)
        return canonical

    raise PolicyViolationError(f"Unsupported homelab action: {action_name!r}")


def execute_homelab_action(
    *,
    approval_id: str,
    action_name: str,
    validated_args: dict[str, Any],
    now_iso: str,
    idempotency_key: str,
    cfg: BridgeConfig,
    command_runner: Callable[[list[str], float], tuple[int, str, str]],
    default_runner: Callable[[list[str], float], tuple[int, str, str]],
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Execute a validated homelab service restart or maintenance script."""
    import bridge.actions as _actions_pkg

    if action_name == "homelab_restart_service":
        kind = validated_args["kind"]
        unit_name = str(validated_args["unit_name"])
        if kind == "systemd":
            systemctl_bin = _actions_pkg.shutil.which("systemctl")
            if not systemctl_bin:
                raise denied_exc_cls("systemctl binary not available on this host")
            argv = [systemctl_bin]
            if validated_args.get("systemd_scope") == "user":
                argv.append("--user")
            argv.extend(["restart", "--", unit_name])
            rc, stdout, stderr = command_runner(argv, 10.0)
        else:
            if os.name != "nt" and command_runner is default_runner:
                raise denied_exc_cls("Windows service restart requires Windows")
            sc_bin = _actions_pkg.shutil.which("sc") or "sc"
            rc_stop, out_stop, err_stop = command_runner([sc_bin, "stop", unit_name], 10.0)
            rc_start, out_start, err_start = command_runner([sc_bin, "start", unit_name], 10.0)
            rc = rc_start if rc_stop == 0 else rc_stop
            stdout = f"{out_stop}\n{out_start}".strip()
            stderr = f"{err_stop}\n{err_start}".strip()

        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "service_name": validated_args["service_name"],
            "unit_name": unit_name,
            "exit_code": rc,
            "stdout": redact_text(stdout[:MAX_ACTION_OUTPUT_CHARS]),
            "stderr": redact_text(stderr[:MAX_ACTION_OUTPUT_CHARS]),
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    if action_name == "homelab_run_maintenance_script":
        script_id = str(validated_args["script_id"])
        try:
            allowlist = _load_homelab_allowlist_or_deny(
                cfg.homelab_config_path, for_execution=True
            )
        except PermissionError as exc:
            raise denied_exc_cls(str(exc)) from exc
        script_spec = allowlist.maintenance_scripts.get(script_id)
        if script_spec is None:
            raise denied_exc_cls(f"Maintenance script {script_id!r} removed from allowlist")
        script_path = Path(script_spec.path)
        if not script_path.is_file() or _sha256_file(script_path) != script_spec.sha256:
            raise denied_exc_cls(f"Maintenance script SHA-256 mismatch for {script_id!r}")
        argv = [script_spec.path, *script_spec.args]
        rc, stdout, stderr = command_runner(argv, float(script_spec.timeout_seconds))
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "script_id": script_id,
            "exit_code": rc,
            "stdout": redact_text(stdout[:MAX_ACTION_OUTPUT_CHARS]),
            "stderr": redact_text(stderr[:MAX_ACTION_OUTPUT_CHARS]),
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    raise denied_exc_cls(f"Unsupported homelab action: {action_name!r}")
