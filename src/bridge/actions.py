"""Disabled-by-default controlled actions with preview, HMAC approval, and idempotency."""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess  # nosec B404
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import BridgeConfig, PolicyViolationError, validate_service_id
from bridge.policy_patterns import contains_secret_like_material

LABEL_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
IDEMPOTENCY_RE = re.compile(r"^[a-zA-Z0-9._:-]{4,64}$")
MAX_PREVIEW_TEXT_LEN = 256
MAX_ACTION_OUTPUT_CHARS = 4096
DEFAULT_QUOTA_PER_HOUR = 20

_ACTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS action_approvals (
    approval_id TEXT PRIMARY KEY,
    action_name TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    canonical_args TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    nonce TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    approved_by TEXT,
    approved_at TEXT,
    consumed_at TEXT
);

CREATE TABLE IF NOT EXISTS action_executions (
    idempotency_key TEXT PRIMARY KEY,
    approval_id TEXT NOT NULL,
    action_name TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    args_hash TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL,
    executed_at TEXT NOT NULL
);
"""


class ActionDeniedError(PermissionError):
    """Raised when a controlled action is denied by server policy or approval checks."""


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _validate_preview_args(args: dict[str, Any]) -> dict[str, str]:
    if not isinstance(args, dict):
        raise PolicyViolationError("args must be an object")
    unknown = set(args.keys()) - {"text", "label"}
    if unknown:
        raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise PolicyViolationError("text must be a non-empty string")
    if len(text) > MAX_PREVIEW_TEXT_LEN:
        raise PolicyViolationError(f"text exceeds {MAX_PREVIEW_TEXT_LEN} chars")
    if any(ord(ch) < 32 and ch not in {"\n", "\t"} for ch in text):
        raise PolicyViolationError("text contains prohibited control characters")
    if contains_secret_like_material(text):
        raise PolicyViolationError("Secret-like content prohibited in action args")
    label = str(args.get("label", "preview")).strip() or "preview"
    if not LABEL_RE.fullmatch(label):
        raise PolicyViolationError("label must match ^[a-z0-9_-]{1,32}$")
    return {"text": text, "label": label}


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
        raise ActionDeniedError(err) if for_execution else PolicyViolationError(err) from exc
    return load_homelab_allowlist(path)


def _load_calendar_module_or_deny(*, for_execution: bool) -> Any:
    try:
        from bridge.adapters import calendar_tasks
    except ModuleNotFoundError as exc:
        err = "Calendar & tasks adapter is not installed"
        raise ActionDeniedError(err) if for_execution else PolicyViolationError(err) from exc
    return calendar_tasks


def _load_voice_tts_module_or_deny(*, for_execution: bool) -> Any:
    try:
        from bridge.voice import tts
    except ModuleNotFoundError as exc:
        err = "Voice TTS module is not installed"
        raise ActionDeniedError(err) if for_execution else PolicyViolationError(err) from exc
    return tts


def _run_fixed_argv(argv: list[str], timeout_seconds: float) -> tuple[int, str, str]:
    # shell=False on allowlisted unit or SHA-256-verified path
    proc = subprocess.run(  # nosec B603
        argv,
        shell=False,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


class ControlledActionController:
    """Server-enforced preview, argument-bound approval, quota, and idempotency controller."""

    SUPPORTED_ACTIONS = frozenset(
        {
            "bounded_text_preview",
            "homelab_restart_service",
            "homelab_run_maintenance_script",
            "calendar_task_create",
            "calendar_task_update",
            "calendar_task_complete",
            "calendar_event_create",
            "calendar_event_update",
            "calendar_event_delete",
            "voice_speak_text",
        }
    )

    def __init__(
        self,
        db_path: Path,
        *,
        config: BridgeConfig | None = None,
        hmac_secret: bytes | None = None,
        quota_per_hour: int = DEFAULT_QUOTA_PER_HOUR,
        command_runner: Callable[[list[str], float], tuple[int, str, str]] | None = None,
        tts_runner: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._config = config or BridgeConfig()
        self._config_lock = threading.Lock()
        self._secret = hmac_secret or secrets.token_bytes(32)
        self._quota_per_hour = max(1, quota_per_hour)
        self._command_runner = command_runner or _run_fixed_argv
        self._tts_runner = tts_runner
        self._audit = get_audit_logger()
        self._init_db()

    def _snapshot_config(self) -> BridgeConfig:
        with self._config_lock:
            return self._config

    def update_config(self, config: BridgeConfig) -> None:
        """Update the controller's active BridgeConfig (e.g., runtime safety flags)."""
        with self._config_lock:
            self._config = config

    def _mark_approval_failed(self, approval_id: str) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "UPDATE action_approvals SET status = 'failed' WHERE approval_id = ?",
                    (approval_id,),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")

    def _validate_action_args(
        self,
        action_name: str,
        args: dict[str, Any],
        *,
        for_execution: bool = False,
        config: BridgeConfig | None = None,
    ) -> dict[str, Any]:
        cfg = config or self._snapshot_config()
        if action_name == "bounded_text_preview":
            return _validate_preview_args(args)

        if not isinstance(args, dict):
            raise PolicyViolationError("args must be an object")

        if action_name == "homelab_restart_service":
            allowed_keys = {"service_name", "kind", "unit_name", "systemd_scope"}
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            service_name = validate_service_id(args.get("service_name"))
            allowlist = _load_homelab_allowlist_or_deny(
                cfg.homelab_config_path, for_execution=for_execution
            )
            spec = allowlist.services.get(service_name)
            if spec is None:
                err = f"Service {service_name!r} is not in the homelab allowlist"
                raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            if not spec.allow_restart or spec.kind not in {"systemd", "windows_service"}:
                err = f"Service {service_name!r} is not approved for restart"
                raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            canonical: dict[str, Any] = {
                "service_name": service_name,
                "kind": spec.kind,
                "unit_name": spec.unit_name,
                "systemd_scope": spec.systemd_scope,
            }
            for k in ("kind", "unit_name", "systemd_scope"):
                if k in args and args[k] != canonical[k]:
                    err = f"Service {service_name!r} configuration changed for {k}"
                    raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            return canonical

        if action_name == "homelab_run_maintenance_script":
            allowed_keys = {"script_id", "path", "sha256", "args"}
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            script_id = validate_service_id(args.get("script_id"))
            allowlist = _load_homelab_allowlist_or_deny(
                cfg.homelab_config_path, for_execution=for_execution
            )
            script_spec = allowlist.maintenance_scripts.get(script_id)
            if script_spec is None:
                err = f"Maintenance script {script_id!r} is not in the homelab allowlist"
                raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            script_path = Path(script_spec.path)
            if not script_path.is_file():
                err = f"Maintenance script file missing: {script_path.name}"
                raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            actual_hash = _sha256_file(script_path)
            if actual_hash != script_spec.sha256:
                err = f"Maintenance script SHA-256 mismatch for {script_id!r}"
                raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            canonical = {
                "script_id": script_id,
                "path": script_spec.path,
                "sha256": script_spec.sha256,
                "args": list(script_spec.args),
            }
            for k in ("path", "sha256", "args"):
                if k in args and args[k] != canonical[k]:
                    err = f"Maintenance script {script_id!r} specification mismatch for {k}"
                    raise ActionDeniedError(err) if for_execution else PolicyViolationError(err)
            return canonical

        if action_name == "calendar_task_create":
            cal = _load_calendar_module_or_deny(for_execution=for_execution)
            allowed_keys = {"title", "notes", "priority", "due_at", "tags"}
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            due_raw = args.get("due_at")
            return {
                "title": cal.validate_title(args.get("title")),
                "notes": cal.validate_notes(args.get("notes"), field="notes"),
                "priority": cal.validate_priority(args.get("priority", "medium")),
                "due_at": (
                    cal.normalize_iso_datetime(due_raw, field="due_at") if due_raw else None
                ),
                "tags": cal.validate_tags(args.get("tags")),
            }

        if action_name == "calendar_task_update":
            cal = _load_calendar_module_or_deny(for_execution=for_execution)
            allowed_keys = {
                "task_id",
                "title",
                "notes",
                "status",
                "priority",
                "due_at",
                "tags",
                "current_title",
            }
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            raw_tid = args.get("task_id")
            if not isinstance(raw_tid, str) or not raw_tid.strip():
                raise PolicyViolationError("task_id is required")
            task_id = raw_tid.strip()
            patch_keys = {"title", "notes", "status", "priority", "due_at", "tags"}
            provided_patches = [k for k in patch_keys if k in args]
            if not provided_patches:
                raise PolicyViolationError("At least one field to update is required")
            canonical_patch: dict[str, Any] = {"task_id": task_id}
            if "current_title" in args:
                canonical_patch["current_title"] = cal.validate_title(args["current_title"])
            if "title" in args:
                canonical_patch["title"] = cal.validate_title(args["title"])
            if "notes" in args:
                canonical_patch["notes"] = cal.validate_notes(args["notes"], field="notes")
            if "status" in args:
                canonical_patch["status"] = cal.validate_task_status(args["status"])
            if "priority" in args:
                canonical_patch["priority"] = cal.validate_priority(args["priority"])
            if "due_at" in args:
                canonical_patch["due_at"] = (
                    cal.normalize_iso_datetime(args["due_at"], field="due_at")
                    if args["due_at"] is not None
                    else None
                )
            if "tags" in args:
                canonical_patch["tags"] = cal.validate_tags(args["tags"])
            if not for_execution:
                store = cal.CalendarTasksStore(self._config.resolved_calendar_db_path())
                existing = store.get_task(task_id)
                if existing is None:
                    raise PolicyViolationError(f"Task {task_id!r} not found")
                if "current_title" in canonical_patch and (
                    canonical_patch["current_title"] != existing["title"]
                ):
                    raise PolicyViolationError("current_title does not match target task")
                canonical_patch["current_title"] = existing["title"]
            return canonical_patch

        if action_name == "calendar_task_complete":
            cal = _load_calendar_module_or_deny(for_execution=for_execution)
            allowed_keys = {"task_id", "title"}
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            raw_tid = args.get("task_id")
            if not isinstance(raw_tid, str) or not raw_tid.strip():
                raise PolicyViolationError("task_id is required")
            task_id = raw_tid.strip()
            canonical_comp: dict[str, Any] = {"task_id": task_id}
            if "title" in args:
                canonical_comp["title"] = cal.validate_title(args["title"])
            if not for_execution:
                store = cal.CalendarTasksStore(self._config.resolved_calendar_db_path())
                existing = store.get_task(task_id)
                if existing is None:
                    raise PolicyViolationError(f"Task {task_id!r} not found")
                if "title" in canonical_comp and canonical_comp["title"] != existing["title"]:
                    raise PolicyViolationError("title does not match target task")
                canonical_comp["title"] = existing["title"]
            return canonical_comp

        if action_name == "calendar_event_create":
            cal = _load_calendar_module_or_deny(for_execution=for_execution)
            allowed_keys = {"title", "start_at", "end_at", "description", "location", "all_day"}
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            start_iso = cal.normalize_iso_datetime(args.get("start_at"), field="start_at")
            end_iso = cal.normalize_iso_datetime(args.get("end_at"), field="end_at")
            if datetime.fromisoformat(end_iso) < datetime.fromisoformat(start_iso):
                raise PolicyViolationError("end_at must not precede start_at")
            all_day = args.get("all_day", False)
            if not isinstance(all_day, bool):
                raise PolicyViolationError("all_day must be a boolean")
            return {
                "title": cal.validate_title(args.get("title")),
                "start_at": start_iso,
                "end_at": end_iso,
                "description": cal.validate_notes(args.get("description"), field="description"),
                "location": cal.validate_location(args.get("location")),
                "all_day": all_day,
            }

        if action_name == "calendar_event_update":
            cal = _load_calendar_module_or_deny(for_execution=for_execution)
            allowed_keys = {
                "event_id",
                "title",
                "start_at",
                "end_at",
                "description",
                "location",
                "all_day",
                "current_title",
            }
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            raw_eid = args.get("event_id")
            if not isinstance(raw_eid, str) or not raw_eid.strip():
                raise PolicyViolationError("event_id is required")
            event_id = raw_eid.strip()
            patch_keys = {"title", "start_at", "end_at", "description", "location", "all_day"}
            if not any(k in args for k in patch_keys):
                raise PolicyViolationError("At least one event field to update is required")
            canonical_evt: dict[str, Any] = {"event_id": event_id}
            if "current_title" in args:
                canonical_evt["current_title"] = cal.validate_title(args["current_title"])
            if "title" in args:
                canonical_evt["title"] = cal.validate_title(args["title"])
            if "start_at" in args:
                canonical_evt["start_at"] = cal.normalize_iso_datetime(
                    args["start_at"], field="start_at"
                )
            if "end_at" in args:
                canonical_evt["end_at"] = cal.normalize_iso_datetime(
                    args["end_at"], field="end_at"
                )
            if "description" in args:
                canonical_evt["description"] = cal.validate_notes(
                    args["description"], field="description"
                )
            if "location" in args:
                canonical_evt["location"] = cal.validate_location(args["location"])
            if "all_day" in args:
                if not isinstance(args["all_day"], bool):
                    raise PolicyViolationError("all_day must be a boolean")
                canonical_evt["all_day"] = args["all_day"]
            if not for_execution:
                store = cal.CalendarTasksStore(self._config.resolved_calendar_db_path())
                existing = store.get_event(event_id)
                if existing is None:
                    raise PolicyViolationError(f"Local calendar event {event_id!r} not found")
                if "current_title" in canonical_evt and (
                    canonical_evt["current_title"] != existing["title"]
                ):
                    raise PolicyViolationError("current_title does not match target event")
                eff_start = canonical_evt.get("start_at", existing["start_at"])
                eff_end = canonical_evt.get("end_at", existing["end_at"])
                if datetime.fromisoformat(eff_end) < datetime.fromisoformat(eff_start):
                    raise PolicyViolationError("end_at must not precede start_at")
                canonical_evt["current_title"] = existing["title"]
            return canonical_evt

        if action_name == "calendar_event_delete":
            cal = _load_calendar_module_or_deny(for_execution=for_execution)
            allowed_keys = {"event_id", "title", "start_at"}
            unknown = set(args.keys()) - allowed_keys
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            raw_eid = args.get("event_id")
            if not isinstance(raw_eid, str) or not raw_eid.strip():
                raise PolicyViolationError("event_id is required")
            event_id = raw_eid.strip()
            canonical_del: dict[str, Any] = {"event_id": event_id}
            if "title" in args:
                canonical_del["title"] = cal.validate_title(args["title"])
            if "start_at" in args:
                canonical_del["start_at"] = cal.normalize_iso_datetime(
                    args["start_at"], field="start_at"
                )
            if not for_execution:
                store = cal.CalendarTasksStore(self._config.resolved_calendar_db_path())
                existing = store.get_event(event_id)
                if existing is None:
                    raise PolicyViolationError(f"Local calendar event {event_id!r} not found")
                if "title" in canonical_del and canonical_del["title"] != existing["title"]:
                    raise PolicyViolationError("title does not match target event")
                if "start_at" in canonical_del and (
                    canonical_del["start_at"] != existing["start_at"]
                ):
                    raise PolicyViolationError("start_at does not match target event")
                canonical_del["title"] = existing["title"]
                canonical_del["start_at"] = existing["start_at"]
            return canonical_del

        if action_name == "voice_speak_text":
            tts_mod = _load_voice_tts_module_or_deny(for_execution=for_execution)
            unknown = set(args.keys()) - {"text", "voice", "speed"}
            if unknown:
                raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
            out_args: dict[str, Any] = {"text": tts_mod.validate_tts_text(args.get("text"))}
            if args.get("voice") is not None:
                from bridge.adapters.kayock_voice import validate_voice_id

                out_args["voice"] = validate_voice_id(str(args["voice"]))
            if args.get("speed") is not None:
                raw_speed = args["speed"]
                if isinstance(raw_speed, bool) or not isinstance(raw_speed, (int, float)):
                    raise PolicyViolationError("speed must be a number between 0.5 and 2.0")
                sp = float(raw_speed)
                if not (0.5 <= sp <= 2.0):
                    raise PolicyViolationError("speed must be between 0.5 and 2.0")
                out_args["speed"] = sp
            return out_args

        raise PolicyViolationError(f"Unsupported action: {action_name!r}")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("PRAGMA journal_mode = WAL;")
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_ACTION_SCHEMA)
            approval_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(action_approvals)").fetchall()
            }
            if "approved_by" not in approval_cols:
                conn.execute("ALTER TABLE action_approvals ADD COLUMN approved_by TEXT")
            if "approved_at" not in approval_cols:
                conn.execute("ALTER TABLE action_approvals ADD COLUMN approved_at TEXT")

            exec_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(action_executions)").fetchall()
            }
            if "args_hash" not in exec_cols:
                conn.execute(
                    "ALTER TABLE action_executions ADD COLUMN args_hash TEXT NOT NULL DEFAULT ''"
                )

    def _sign_token(
        self,
        *,
        approval_id: str,
        action_name: str,
        args_hash: str,
        actor_id: str,
        expires_at: str,
        nonce: str,
    ) -> str:
        msg = "|".join(
            [approval_id, action_name, args_hash, actor_id, expires_at, nonce]
        ).encode("utf-8")
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def preview(
        self,
        *,
        action_name: str,
        args: dict[str, Any],
        actor_id: str,
        ttl_seconds: int = 120,
    ) -> dict[str, Any]:
        """Generate a side-effect-free preview and queue a pending approval request."""
        if action_name not in self.SUPPORTED_ACTIONS:
            raise PolicyViolationError(f"Unsupported action: {action_name!r}")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise PolicyViolationError("actor_id is required")
        actor = actor_id.strip()[:64]
        validated_args = self._validate_action_args(action_name, args, for_execution=False)
        canonical = _canonical_json(validated_args)
        args_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        bounded_ttl = max(5, min(int(ttl_seconds), 900))
        now_dt = datetime.now(UTC)
        expires_dt = now_dt + timedelta(seconds=bounded_ttl)
        created_at = now_dt.isoformat()
        expires_at = expires_dt.isoformat()
        approval_id = f"apr_{uuid.uuid4().hex[:16]}"
        nonce = secrets.token_hex(12)

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT INTO action_approvals (
                        approval_id, action_name, args_hash, canonical_args,
                        actor_id, nonce, status, created_at, expires_at,
                        approved_by, approved_at, consumed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, NULL, NULL, NULL)
                    """,
                    (
                        approval_id,
                        action_name,
                        args_hash,
                        canonical,
                        actor,
                        nonce,
                        created_at,
                        expires_at,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        self._audit.record(
            "action.preview",
            outcome="pending_approval",
            actor=actor,
            details={"approval_id": approval_id, "action_name": action_name},
        )
        return {
            "approval_id": approval_id,
            "action_name": action_name,
            "args": validated_args,
            "actor_id": actor,
            "expires_at": expires_at,
            "status": "pending",
            "requires_human_approval": True,
            "side_effects": False,
        }

    def approve(self, approval_id: str, *, approved_by: str) -> dict[str, Any]:
        """Operator-only approval minting a one-time argument-bound execution token."""
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise PolicyViolationError("approved_by is required")
        approver = approved_by.strip()[:64]
        now_dt = datetime.now(UTC)
        now_iso = now_dt.isoformat()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT * FROM action_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if row is None:
                    raise ActionDeniedError(f"Approval {approval_id!r} not found")
                if row["status"] != "pending":
                    raise ActionDeniedError(f"Approval {approval_id!r} is already {row['status']}")
                if datetime.fromisoformat(row["expires_at"]) <= now_dt:
                    conn.execute(
                        "UPDATE action_approvals SET status = 'expired' WHERE approval_id = ?",
                        (approval_id,),
                    )
                    conn.execute("COMMIT;")
                    raise ActionDeniedError("Approval request has expired")

                token = self._sign_token(
                    approval_id=approval_id,
                    action_name=row["action_name"],
                    args_hash=row["args_hash"],
                    actor_id=row["actor_id"],
                    expires_at=row["expires_at"],
                    nonce=row["nonce"],
                )
                conn.execute(
                    """
                    UPDATE action_approvals
                    SET status = 'approved', approved_by = ?, approved_at = ?
                    WHERE approval_id = ?
                    """,
                    (approver, now_iso, approval_id),
                )
                conn.execute("COMMIT;")
            except ActionDeniedError:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        self._audit.record(
            "action.approve",
            outcome="approved",
            actor=approver,
            details={
                "approval_id": approval_id,
                "actor_id": row["actor_id"],
                "action_name": row["action_name"],
            },
        )
        return {
            "approval_id": approval_id,
            "status": "approved",
            "approved_by": approver,
            "approved_at": now_iso,
            "expires_at": row["expires_at"],
            "token": token,
        }

    def cancel(self, approval_id: str, *, actor_id: str) -> dict[str, Any]:
        """Cancel a pending or approved request so it cannot be executed later."""
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise PolicyViolationError("actor_id is required")
        actor = actor_id.strip()[:64]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT status, actor_id FROM action_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if row is None:
                    raise ActionDeniedError(f"Approval {approval_id!r} not found")
                if row["actor_id"] != actor:
                    raise ActionDeniedError("Actor mismatch on cancellation")
                if row["status"] not in {"pending", "approved"}:
                    raise ActionDeniedError(f"Approval already {row['status']}")
                conn.execute(
                    "UPDATE action_approvals SET status = 'cancelled' WHERE approval_id = ?",
                    (approval_id,),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        self._audit.record(
            "action.cancel",
            outcome="cancelled",
            actor=actor,
            details={"approval_id": approval_id},
        )
        return {"approval_id": approval_id, "status": "cancelled"}

    def reject(self, approval_id: str, *, actor_id: str) -> dict[str, Any]:
        """Explicitly reject a pending or approved request."""
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise PolicyViolationError("actor_id is required")
        actor = actor_id.strip()[:64]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT status FROM action_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if row is None:
                    raise ActionDeniedError(f"Approval {approval_id!r} not found")
                if row["status"] not in {"pending", "approved"}:
                    raise ActionDeniedError(f"Approval already {row['status']}")
                conn.execute(
                    "UPDATE action_approvals SET status = 'rejected' WHERE approval_id = ?",
                    (approval_id,),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        self._audit.record(
            "action.reject",
            outcome="rejected",
            actor=actor,
            details={"approval_id": approval_id},
        )
        return {"approval_id": approval_id, "status": "rejected"}

    def execute(
        self,
        *,
        approval_id: str,
        token: str,
        action_name: str,
        args: dict[str, Any],
        actor_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Execute an approved action only if all server-side safety gates pass."""
        if not isinstance(idempotency_key, str) or not IDEMPOTENCY_RE.fullmatch(idempotency_key):
            raise PolicyViolationError("Invalid idempotency_key format")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise PolicyViolationError("actor_id is required")
        actor = actor_id.strip()[:64]
        cfg = self._snapshot_config()

        if cfg.kill_switch:
            self._audit.record(
                "action.execute",
                outcome="denied_kill_switch",
                actor=actor,
                details={"approval_id": approval_id},
            )
            raise ActionDeniedError("Kill switch is active; all actions are halted")

        if cfg.read_only_mode:
            self._audit.record(
                "action.execute",
                outcome="denied_read_only",
                actor=actor,
                details={"approval_id": approval_id},
            )
            raise ActionDeniedError("Bridge is in read-only mode")

        if not cfg.actions_enabled:
            self._audit.record(
                "action.execute",
                outcome="denied_disabled",
                actor=actor,
                details={"approval_id": approval_id},
            )
            raise ActionDeniedError("Controlled actions are disabled by default")

        validated_args = self._validate_action_args(
            action_name, args, for_execution=True, config=cfg
        )
        args_hash = hashlib.sha256(_canonical_json(validated_args).encode("utf-8")).hexdigest()
        now_dt = datetime.now(UTC)
        now_iso = now_dt.isoformat()
        one_hour_ago = (now_dt - timedelta(hours=1)).isoformat()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                apr = conn.execute(
                    "SELECT * FROM action_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if apr is None:
                    raise ActionDeniedError(f"Approval {approval_id!r} not found")
                if apr["actor_id"] != actor:
                    raise ActionDeniedError("Approval actor mismatch")
                if apr["action_name"] != action_name:
                    raise ActionDeniedError("Approval action mismatch")
                if apr["args_hash"] != args_hash:
                    raise ActionDeniedError("Approval arguments do not match approved digest")

                expected = self._sign_token(
                    approval_id=approval_id,
                    action_name=action_name,
                    args_hash=args_hash,
                    actor_id=actor,
                    expires_at=apr["expires_at"],
                    nonce=apr["nonce"],
                )
                if not hmac.compare_digest(expected, token or ""):
                    raise ActionDeniedError("Invalid approval signature")

                existing_exec = conn.execute(
                    """
                    SELECT approval_id, action_name, actor_id, args_hash, result_json
                    FROM action_executions
                    WHERE idempotency_key = ?
                    """,
                    (idempotency_key,),
                ).fetchone()
                if existing_exec is not None:
                    if (
                        existing_exec["approval_id"] != approval_id
                        or existing_exec["actor_id"] != actor
                        or existing_exec["action_name"] != action_name
                        or (existing_exec["args_hash"] and existing_exec["args_hash"] != args_hash)
                    ):
                        raise ActionDeniedError("Idempotency key mismatch with original execution")
                    conn.execute("COMMIT;")
                    cached = json.loads(existing_exec["result_json"])
                    cached["idempotent_replay"] = True
                    self._audit.record(
                        "action.execute",
                        outcome="idempotent_replay",
                        actor=actor,
                        details={"approval_id": approval_id, "idempotency_key": idempotency_key},
                    )
                    return cached

                if apr["status"] == "pending":
                    raise ActionDeniedError("Approval has not been approved by an operator")
                if apr["status"] != "approved":
                    raise ActionDeniedError(
                        f"Approval {approval_id!r} is {apr['status']} and cannot be replayed"
                    )
                if datetime.fromisoformat(apr["expires_at"]) <= now_dt:
                    conn.execute(
                        "UPDATE action_approvals SET status = 'expired' WHERE approval_id = ?",
                        (approval_id,),
                    )
                    conn.execute("COMMIT;")
                    raise ActionDeniedError("Approval token has expired")

                quota_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM action_executions WHERE executed_at >= ?",
                    (one_hour_ago,),
                ).fetchone()
                if quota_row and int(quota_row["cnt"]) >= self._quota_per_hour:
                    raise ActionDeniedError("Hourly action quota exceeded")

                # Claim single-use execution atomically before releasing the SQLite write lock.
                conn.execute(
                    "UPDATE action_approvals SET status = 'executing' WHERE approval_id = ?",
                    (approval_id,),
                )
                conn.execute("COMMIT;")
            except ActionDeniedError as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                self._audit.record(
                    "action.execute",
                    outcome="denied",
                    actor=actor,
                    details={"approval_id": approval_id, "reason": str(exc)},
                )
                raise
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        try:
            result = self._execute_validated_action(
                approval_id=approval_id,
                action_name=action_name,
                validated_args=validated_args,
                now_iso=now_iso,
                idempotency_key=idempotency_key,
                config=cfg,
            )
        except ActionDeniedError as exc:
            self._mark_approval_failed(approval_id)
            self._audit.record(
                "action.execute",
                outcome="denied",
                actor=actor,
                details={"approval_id": approval_id, "reason": str(exc)},
            )
            raise
        except (
            subprocess.TimeoutExpired,
            OSError,
            TimeoutError,
            concurrent.futures.TimeoutError,
        ) as exc:
            denied_exc = ActionDeniedError(f"Action execution failed: {redact_text(str(exc))}")
            self._mark_approval_failed(approval_id)
            self._audit.record(
                "action.execute",
                outcome="denied",
                actor=actor,
                details={"approval_id": approval_id, "reason": str(denied_exc)},
            )
            raise denied_exc from exc
        except Exception as exc:
            denied_exc = ActionDeniedError(
                f"Action execution error: {redact_text(f'{type(exc).__name__}: {exc}')}"
            )
            self._mark_approval_failed(approval_id)
            self._audit.record(
                "action.execute",
                outcome="denied",
                actor=actor,
                details={"approval_id": approval_id, "reason": str(denied_exc)},
            )
            raise denied_exc from exc

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    UPDATE action_approvals
                    SET status = 'consumed', consumed_at = ?
                    WHERE approval_id = ?
                    """,
                    (now_iso, approval_id),
                )
                conn.execute(
                    """
                    INSERT INTO action_executions (
                        idempotency_key, approval_id, action_name,
                        actor_id, args_hash, result_json, executed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        idempotency_key,
                        approval_id,
                        action_name,
                        actor,
                        args_hash,
                        _canonical_json(result),
                        now_iso,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        self._audit.record(
            "action.execute",
            outcome="executed",
            actor=actor,
            details={"approval_id": approval_id, "action_name": action_name},
        )
        return result

    def _execute_validated_action(
        self,
        *,
        approval_id: str,
        action_name: str,
        validated_args: dict[str, Any],
        now_iso: str,
        idempotency_key: str,
        config: BridgeConfig | None = None,
    ) -> dict[str, Any]:
        cfg = config or self._snapshot_config()
        if action_name == "bounded_text_preview":
            return {
                "executed": True,
                "approval_id": approval_id,
                "action_name": action_name,
                "label": validated_args["label"],
                "preview_length": len(validated_args["text"]),
                "executed_at": now_iso,
                "idempotency_key": idempotency_key,
                "idempotent_replay": False,
            }

        if action_name == "homelab_restart_service":
            kind = validated_args["kind"]
            unit_name = str(validated_args["unit_name"])
            if kind == "systemd":
                systemctl_bin = shutil.which("systemctl")
                if not systemctl_bin:
                    raise ActionDeniedError("systemctl binary not available on this host")
                argv = [systemctl_bin]
                if validated_args.get("systemd_scope") == "user":
                    argv.append("--user")
                argv.extend(["restart", "--", unit_name])
                rc, stdout, stderr = self._command_runner(argv, 10.0)
            else:
                if os.name != "nt" and self._command_runner is _run_fixed_argv:
                    raise ActionDeniedError("Windows service restart requires Windows")
                sc_bin = shutil.which("sc") or "sc"
                rc_stop, out_stop, err_stop = self._command_runner(
                    [sc_bin, "stop", unit_name], 10.0
                )
                rc_start, out_start, err_start = self._command_runner(
                    [sc_bin, "start", unit_name], 10.0
                )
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
            allowlist = _load_homelab_allowlist_or_deny(
                cfg.homelab_config_path, for_execution=True
            )
            script_spec = allowlist.maintenance_scripts.get(script_id)
            if script_spec is None:
                raise ActionDeniedError(f"Maintenance script {script_id!r} removed from allowlist")
            script_path = Path(script_spec.path)
            if not script_path.is_file() or _sha256_file(script_path) != script_spec.sha256:
                raise ActionDeniedError(f"Maintenance script SHA-256 mismatch for {script_id!r}")
            argv = [script_spec.path, *script_spec.args]
            rc, stdout, stderr = self._command_runner(argv, float(script_spec.timeout_seconds))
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

        if action_name.startswith("calendar_"):
            cal = _load_calendar_module_or_deny(for_execution=True)
            store = cal.CalendarTasksStore(cfg.resolved_calendar_db_path())
            if action_name == "calendar_task_create":
                record = store.create_task(
                    title=validated_args["title"],
                    notes=validated_args["notes"],
                    priority=validated_args["priority"],
                    due_at=validated_args["due_at"],
                    tags=validated_args["tags"],
                )
                return {
                    "executed": True,
                    "approval_id": approval_id,
                    "action_name": action_name,
                    "task": record,
                    "executed_at": now_iso,
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": False,
                }
            if action_name == "calendar_task_update":
                task_id = str(validated_args["task_id"])
                existing_task = store.get_task(task_id)
                if existing_task is None:
                    raise ActionDeniedError(f"Task {task_id!r} no longer exists")
                if "current_title" in validated_args and (
                    validated_args["current_title"] != existing_task["title"]
                ):
                    raise ActionDeniedError("Target task title changed since approval")
                update_kwargs: dict[str, Any] = {
                    "title": validated_args.get("title"),
                    "notes": validated_args.get("notes"),
                    "status": validated_args.get("status"),
                    "priority": validated_args.get("priority"),
                    "tags": validated_args.get("tags"),
                }
                if "due_at" in validated_args:
                    update_kwargs["due_at"] = validated_args["due_at"]
                record = store.update_task(task_id, **update_kwargs)
                return {
                    "executed": True,
                    "approval_id": approval_id,
                    "action_name": action_name,
                    "task": record,
                    "executed_at": now_iso,
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": False,
                }
            if action_name == "calendar_task_complete":
                task_id = str(validated_args["task_id"])
                existing_task = store.get_task(task_id)
                if existing_task is None:
                    raise ActionDeniedError(f"Task {task_id!r} no longer exists")
                if "title" in validated_args and (
                    validated_args["title"] != existing_task["title"]
                ):
                    raise ActionDeniedError("Target task title changed since approval")
                record = store.complete_task(task_id)
                return {
                    "executed": True,
                    "approval_id": approval_id,
                    "action_name": action_name,
                    "task": record,
                    "executed_at": now_iso,
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": False,
                }
            if action_name == "calendar_event_create":
                evt = store.create_event(
                    title=validated_args["title"],
                    start_at=validated_args["start_at"],
                    end_at=validated_args["end_at"],
                    description=validated_args["description"],
                    location=validated_args["location"],
                    all_day=validated_args["all_day"],
                )
                return {
                    "executed": True,
                    "approval_id": approval_id,
                    "action_name": action_name,
                    "event": evt,
                    "executed_at": now_iso,
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": False,
                }
            if action_name == "calendar_event_update":
                event_id = str(validated_args["event_id"])
                existing_evt = store.get_event(event_id)
                if existing_evt is None:
                    raise ActionDeniedError(f"Local calendar event {event_id!r} no longer exists")
                if "current_title" in validated_args and (
                    validated_args["current_title"] != existing_evt["title"]
                ):
                    raise ActionDeniedError("Target event title changed since approval")
                evt = store.update_event(
                    event_id,
                    title=validated_args.get("title"),
                    start_at=validated_args.get("start_at"),
                    end_at=validated_args.get("end_at"),
                    description=validated_args.get("description"),
                    location=validated_args.get("location"),
                    all_day=validated_args.get("all_day"),
                )
                return {
                    "executed": True,
                    "approval_id": approval_id,
                    "action_name": action_name,
                    "event": evt,
                    "executed_at": now_iso,
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": False,
                }
            if action_name == "calendar_event_delete":
                event_id = str(validated_args["event_id"])
                existing_evt = store.get_event(event_id)
                if existing_evt is None:
                    raise ActionDeniedError(f"Local calendar event {event_id!r} no longer exists")
                if "title" in validated_args and validated_args["title"] != existing_evt["title"]:
                    raise ActionDeniedError("Target event title changed since approval")
                deleted = store.delete_event(event_id)
                return {
                    "executed": True,
                    "approval_id": approval_id,
                    "action_name": action_name,
                    "deleted": deleted,
                    "executed_at": now_iso,
                    "idempotency_key": idempotency_key,
                    "idempotent_replay": False,
                }

        if action_name == "voice_speak_text":
            text = str(validated_args["text"])
            voice_arg = (
                str(validated_args["voice"]) if validated_args.get("voice") is not None else None
            )
            speed_arg = (
                float(validated_args["speed"]) if validated_args.get("speed") is not None else None
            )
            if self._tts_runner is not None and voice_arg is None and speed_arg is None:
                speech_res = self._tts_runner(text)
            else:
                tts_mod = _load_voice_tts_module_or_deny(for_execution=True)
                svc = tts_mod.TTSService(cfg)

                async def _speak() -> dict[str, Any]:
                    return dict(
                        await svc.speak_text(
                            text,
                            consent_granted=True,
                            muted=False,
                            voice=voice_arg,
                            speed=speed_arg,
                        )
                    )

                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    speech_res = asyncio.run(_speak())
                else:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        speech_res = pool.submit(asyncio.run, _speak()).result(timeout=35.0)
            return {
                "executed": True,
                "approval_id": approval_id,
                "action_name": action_name,
                "speech": speech_res,
                "executed_at": now_iso,
                "idempotency_key": idempotency_key,
                "idempotent_replay": False,
            }

        raise ActionDeniedError(f"Unsupported action: {action_name!r}")

    def execution_count(self) -> int:
        """Return total executed actions recorded in SQLite."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM action_executions").fetchone()
            return int(row["cnt"]) if row else 0

    def _serialize_approval_row(self, row: sqlite3.Row, now_dt: datetime) -> dict[str, Any]:
        """Serialize an action_approvals row for operator inspection without exposing nonce."""
        raw_status = str(row["status"])
        expires_at = str(row["expires_at"])
        is_expired = False
        try:
            is_expired = datetime.fromisoformat(expires_at) <= now_dt
        except ValueError:
            is_expired = False
        effective_status = (
            "expired"
            if is_expired and raw_status in {"pending", "approved"}
            else raw_status
        )
        try:
            parsed_args = json.loads(row["canonical_args"])
        except json.JSONDecodeError:
            parsed_args = {}
        return {
            "approval_id": row["approval_id"],
            "action_name": row["action_name"],
            "args_hash": row["args_hash"],
            "args": parsed_args,
            "actor_id": row["actor_id"],
            "status": effective_status,
            "is_expired": is_expired,
            "created_at": row["created_at"],
            "expires_at": expires_at,
            "approved_by": row["approved_by"],
            "approved_at": row["approved_at"],
            "consumed_at": row["consumed_at"],
        }

    def list_approvals(
        self, *, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List action approval requests for operator inspection (never returns nonce/token)."""
        bounded = max(1, min(int(limit), 100))
        now_dt = datetime.now(UTC)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT approval_id, action_name, args_hash, canonical_args, actor_id,
                       status, created_at, expires_at, approved_by, approved_at, consumed_at
                FROM action_approvals
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        items = [self._serialize_approval_row(row, now_dt) for row in rows]
        if status and status != "all":
            items = [item for item in items if item["status"] == status]
        return items

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        """Return one safe approval record by ID (never returns nonce/token)."""
        if not isinstance(approval_id, str) or not approval_id.strip():
            return None
        now_dt = datetime.now(UTC)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT approval_id, action_name, args_hash, canonical_args, actor_id,
                       status, created_at, expires_at, approved_by, approved_at, consumed_at
                FROM action_approvals
                WHERE approval_id = ?
                """,
                (approval_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return self._serialize_approval_row(row, now_dt)
