"""Independently removable read-only adapter for local PC & allowlisted homelab status."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import time
from pathlib import Path
from typing import Any, Literal

import psutil
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BridgeConfig,
    PolicyViolationError,
    bounded_http_get_json,
    bounded_private_http_get_json,
    utc_now_iso,
    validate_homelab_health_url,
    validate_loopback_url,
    validate_service_id,
)
from bridge.policy_patterns import contains_secret_like_material

MAX_ALLOWLIST_BYTES = 128 * 1024
MAX_SUBPROCESS_BYTES = 512 * 1024
MAX_GPU_OUTPUT_BYTES = 16 * 1024
MAX_TEMP_SENSORS = 16

UNIT_NAME_RE = re.compile(r"^[a-zA-Z0-9@._:-]{1,128}$")
TAILSCALE_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]{1,128}$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
UNSAFE_ARG_CHARS = (";", "|", "&", "$", "`", "\n", "\r", "\x00")

ADAPTER_METADATA = {
    "service_id": "homelab",
    "owner": ALLOWLISTED_SERVICES["homelab"].owner,
    "permission_scope": ALLOWLISTED_SERVICES["homelab"].permission_scope,
    "read_only": True,
}


class AllowlistedServiceSpec(BaseModel):
    """Schema for one operator-allowlisted local service."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["systemd", "windows_service", "http_loopback"]
    unit_name: str | None = None
    health_url: str | None = None
    systemd_scope: Literal["user", "system"] = "user"
    allow_restart: bool = False

    @model_validator(mode="after")
    def _validate_fields(self) -> AllowlistedServiceSpec:
        if self.kind in {"systemd", "windows_service"}:
            if not self.unit_name or not UNIT_NAME_RE.fullmatch(self.unit_name.strip()):
                raise ValueError("systemd/windows_service requires valid unit_name")
            self.unit_name = self.unit_name.strip()
        elif self.kind == "http_loopback":
            if not self.health_url:
                raise ValueError("http_loopback service requires health_url")
            self.health_url = validate_loopback_url(self.health_url, allow_path=True)
        return self


class AllowlistedNodeSpec(BaseModel):
    """Schema for one operator-allowlisted homelab/LAN/Tailscale node."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["tailscale", "http_health"]
    tailscale_name: str | None = None
    health_url: str | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> AllowlistedNodeSpec:
        if self.kind == "tailscale":
            if not self.tailscale_name or not TAILSCALE_NAME_RE.fullmatch(
                self.tailscale_name.strip()
            ):
                raise ValueError("tailscale node requires valid tailscale_name")
            self.tailscale_name = self.tailscale_name.strip()
        elif self.kind == "http_health":
            if not self.health_url:
                raise ValueError("http_health node requires health_url")
            self.health_url = validate_homelab_health_url(self.health_url)
        return self


class AllowlistedScriptSpec(BaseModel):
    """Schema for one operator-allowlisted, SHA-256-pinned maintenance script."""

    model_config = ConfigDict(extra="forbid")

    path: str
    sha256: str
    description: str = ""
    timeout_seconds: float = Field(default=10.0, ge=1.0, le=30.0)
    args: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def _validate_fields(self) -> AllowlistedScriptSpec:
        raw_path = self.path.strip()
        if not raw_path or "\x00" in raw_path:
            raise ValueError("Script path must be non-empty")
        p = Path(raw_path)
        if not p.is_absolute() or ".." in p.parts:
            raise ValueError("Script path must be an absolute path without '..'")
        self.path = str(p)

        norm_hash = self.sha256.strip().lower()
        if not SHA256_RE.fullmatch(norm_hash):
            raise ValueError("Script sha256 must be 64 lowercase hex characters")
        self.sha256 = norm_hash

        desc = self.description.strip()[:256]
        if contains_secret_like_material(desc):
            raise ValueError("Secret-like content prohibited in script description")
        self.description = desc

        cleaned_args: list[str] = []
        for item in self.args:
            if len(item) > 128 or any(bad in item for bad in UNSAFE_ARG_CHARS):
                raise ValueError("Script argument contains unsafe characters or exceeds 128 chars")
            cleaned_args.append(item)
        self.args = cleaned_args
        return self


class HomelabAllowlistConfig(BaseModel):
    """Validated operator allowlist configuration (empty by default)."""

    model_config = ConfigDict(extra="forbid")

    services: dict[str, AllowlistedServiceSpec] = Field(default_factory=dict)
    nodes: dict[str, AllowlistedNodeSpec] = Field(default_factory=dict)
    maintenance_scripts: dict[str, AllowlistedScriptSpec] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_keys(self) -> HomelabAllowlistConfig:
        for group in (self.services, self.nodes, self.maintenance_scripts):
            for key in list(group.keys()):
                validate_service_id(key)
        return self


def load_homelab_allowlist(path: Path | None) -> HomelabAllowlistConfig:
    """Load and validate the operator homelab allowlist config (empty if unconfigured)."""
    if path is None:
        return HomelabAllowlistConfig()
    cfg_path = Path(path)
    if not cfg_path.is_file():
        raise PolicyViolationError(f"Homelab allowlist config not found: {cfg_path.name}")
    size = cfg_path.stat().st_size
    if size > MAX_ALLOWLIST_BYTES:
        raise PolicyViolationError(
            f"Homelab allowlist config exceeds {MAX_ALLOWLIST_BYTES} bytes"
        )
    try:
        raw = cfg_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PolicyViolationError(f"Invalid homelab allowlist JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise PolicyViolationError("Homelab allowlist JSON must be an object")
    try:
        return HomelabAllowlistConfig.model_validate(data)
    except (ValidationError, ValueError) as exc:
        raise PolicyViolationError(f"Invalid homelab allowlist schema: {exc}") from exc


async def _exec_bounded(
    argv: list[str],
    *,
    timeout_seconds: float,
    max_bytes: int = MAX_SUBPROCESS_BYTES,
) -> tuple[int, str, str]:
    """Execute a fixed non-shell argv command with timeout and output byte limits."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_seconds
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    rc = proc.returncode if proc.returncode is not None else -1
    if len(stdout_b) > max_bytes:
        raise PolicyViolationError(f"Command stdout exceeded {max_bytes} bytes")
    return (
        rc,
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b[:16384].decode("utf-8", errors="replace"),
    )


def _optional_float(raw: str) -> float | None:
    try:
        return float(raw.strip())
    except ValueError:
        return None


def _optional_int(raw: str) -> int | None:
    try:
        return int(float(raw.strip()))
    except ValueError:
        return None


def _parse_nvidia_smi_csv(stdout: str) -> list[dict[str, Any]]:
    gpus: list[dict[str, Any]] = []
    for line in stdout.splitlines()[:16]:
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue
        gpus.append(
            {
                "name": redact_text(parts[0][:100]),
                "utilization_percent": _optional_float(parts[1]),
                "memory_used_mib": _optional_int(parts[2]),
                "memory_total_mib": _optional_int(parts[3]),
                "temperature_c": _optional_float(parts[4]),
            }
        )
    return gpus


def _extract_tailscale_peer(
    payload: dict[str, Any], target_name: str
) -> dict[str, Any] | None:
    needle = target_name.strip().lower().rstrip(".")
    candidates: list[dict[str, Any]] = []
    self_node = payload.get("Self")
    if isinstance(self_node, dict):
        candidates.append(self_node)
    peers = payload.get("Peer")
    if isinstance(peers, dict):
        for peer in peers.values():
            if isinstance(peer, dict):
                candidates.append(peer)

    for node in candidates:
        host_name = str(node.get("HostName", "")).strip().lower().rstrip(".")
        dns_name = str(node.get("DNSName", "")).strip().lower().rstrip(".")
        dns_short = dns_name.split(".")[0] if dns_name else ""
        if needle in {host_name, dns_name, dns_short} and needle:
            raw_ips = node.get("TailscaleIPs")
            ip_list = raw_ips if isinstance(raw_ips, list) else []
            ips = [redact_text(str(ip)[:64]) for ip in ip_list][:4]
            return {
                "host_name": redact_text(str(node.get("HostName", ""))[:128]),
                "dns_name": redact_text(str(node.get("DNSName", "")).rstrip(".")[:128]),
                "os": redact_text(str(node.get("OS", ""))[:32]),
                "online": bool(node.get("Online", False)),
                "tailscale_ips": ips,
                "last_seen": redact_text(str(node.get("LastSeen", ""))[:64]) or None,
            }
    return None


class HomelabAdapter:
    """Read-only adapter for local host telemetry, allowlisted services, and homelab nodes."""

    service_id = "homelab"

    def __init__(self, config: BridgeConfig) -> None:
        self._config = config
        self._audit = get_audit_logger()

    def _load_allowlist(self) -> HomelabAllowlistConfig:
        return load_homelab_allowlist(self._config.homelab_config_path)

    async def check_health(self) -> dict[str, Any]:
        """Return bounded read-only health of the local telemetry and allowlist config."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record(
                "adapter.homelab.health",
                outcome="simulated",
                details={"service_id": self.service_id},
            )
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:homelab",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "error": None,
            }

        started = time.monotonic()
        try:
            allowlist = self._load_allowlist()
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.homelab.health",
                outcome="malformed",
                details={"error": err},
            )
            return {
                "service_id": self.service_id,
                "status": "malformed",
                "source": "local:psutil",
                "observed_at": observed_at,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "simulated": False,
                "error": err,
            }

        psutil.virtual_memory()
        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        self._audit.record(
            "adapter.homelab.health",
            outcome="healthy",
            details={
                "services_count": len(allowlist.services),
                "nodes_count": len(allowlist.nodes),
                "scripts_count": len(allowlist.maintenance_scripts),
            },
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": "local:psutil",
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "configured_services": len(allowlist.services),
            "configured_nodes": len(allowlist.nodes),
            "configured_scripts": len(allowlist.maintenance_scripts),
            "error": None,
        }

    async def get_host_metrics(self) -> dict[str, Any]:
        """Collect bounded local CPU, RAM, disk, temperature, and GPU telemetry."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.homelab.metrics", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:homelab",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "platform": "simulated-linux",
                "cpu": {
                    "percent": 12.5,
                    "logical_cores": 8,
                    "physical_cores": 4,
                    "load_avg": [0.4, 0.35, 0.3],
                },
                "memory": {
                    "total_bytes": 16 * 1024**3,
                    "used_bytes": 6 * 1024**3,
                    "available_bytes": 10 * 1024**3,
                    "percent": 37.5,
                },
                "disk": {
                    "mount": "/",
                    "total_bytes": 500 * 1024**3,
                    "used_bytes": 200 * 1024**3,
                    "free_bytes": 300 * 1024**3,
                    "percent": 40.0,
                },
                "temperatures": [],
                "gpu_status": "simulated",
                "gpus": [
                    {
                        "name": "Simulated RTX GPU",
                        "utilization_percent": 5.0,
                        "memory_used_mib": 512,
                        "memory_total_mib": 6144,
                        "temperature_c": 42.0,
                    }
                ],
                "error": None,
            }

        started = time.monotonic()
        cpu_pct = float(psutil.cpu_percent(interval=0.05))
        vm = psutil.virtual_memory()
        disk_root = "C:\\" if os.name == "nt" else "/"
        disk = psutil.disk_usage(disk_root)
        load_avg: list[float] | None = None
        if hasattr(os, "getloadavg"):
            try:
                load_avg = [round(v, 2) for v in os.getloadavg()]
            except OSError:
                load_avg = None

        temps: list[dict[str, Any]] = []
        if hasattr(psutil, "sensors_temperatures"):
            try:
                raw_temps = psutil.sensors_temperatures() or {}
                for chip, entries in raw_temps.items():
                    for entry in entries:
                        if len(temps) >= MAX_TEMP_SENSORS:
                            break
                        temps.append(
                            {
                                "sensor": redact_text(f"{chip}:{entry.label or 'temp'}"[:64]),
                                "current_c": float(entry.current),
                            }
                        )
                    if len(temps) >= MAX_TEMP_SENSORS:
                        break
            except Exception:
                temps = []

        gpus: list[dict[str, Any]] = []
        gpu_status = "unavailable"
        nvidia_bin = shutil.which("nvidia-smi")
        if nvidia_bin:
            try:
                rc, stdout, _stderr = await _exec_bounded(
                    [
                        nvidia_bin,
                        "--query-gpu=name,utilization.gpu,memory.used,"
                        "memory.total,temperature.gpu",
                        "--format=csv,noheader,nounits",
                    ],
                    timeout_seconds=min(self._config.timeout_seconds, 2.0),
                    max_bytes=MAX_GPU_OUTPUT_BYTES,
                )
                if rc == 0:
                    gpus = _parse_nvidia_smi_csv(stdout)
                    gpu_status = "available" if gpus else "unavailable"
            except (TimeoutError, PolicyViolationError, OSError):
                gpu_status = "unavailable"

        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        self._audit.record(
            "adapter.homelab.metrics",
            outcome="healthy",
            details={"latency_ms": latency_ms, "gpu_count": len(gpus)},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": "local:psutil",
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "platform": redact_text(platform.platform()[:128]),
            "cpu": {
                "percent": cpu_pct,
                "logical_cores": psutil.cpu_count(logical=True),
                "physical_cores": psutil.cpu_count(logical=False),
                "load_avg": load_avg,
            },
            "memory": {
                "total_bytes": int(vm.total),
                "used_bytes": int(vm.used),
                "available_bytes": int(vm.available),
                "percent": float(vm.percent),
            },
            "disk": {
                "mount": disk_root,
                "total_bytes": int(disk.total),
                "used_bytes": int(disk.used),
                "free_bytes": int(disk.free),
                "percent": float(disk.percent),
            },
            "temperatures": temps,
            "gpu_status": gpu_status,
            "gpus": gpus,
            "error": None,
        }

    async def get_service_status(self, service_name: str) -> dict[str, Any]:
        """Check status of one explicitly allowlisted local service."""
        observed_at = utc_now_iso()
        try:
            validated_name = validate_service_id(service_name)
            allowlist = self._load_allowlist()
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.homelab.service_status",
                outcome="rejected",
                details={"error": err},
            )
            return {
                "service_id": self.service_id,
                "service_name": redact_text(str(service_name)[:64]),
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": self._config.mode == "simulated",
                "untrusted_data": True,
                "error": err,
            }

        spec = allowlist.services.get(validated_name)
        if spec is None:
            err = f"Service {validated_name!r} is not in the homelab allowlist"
            self._audit.record(
                "adapter.homelab.service_status",
                outcome="rejected_unlisted",
                details={"service_name": validated_name},
            )
            return {
                "service_id": self.service_id,
                "service_name": validated_name,
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": self._config.mode == "simulated",
                "untrusted_data": True,
                "error": err,
            }

        if self._config.mode == "simulated":
            self._audit.record(
                "adapter.homelab.service_status",
                outcome="simulated",
                details={"service_name": validated_name},
            )
            return {
                "service_id": self.service_id,
                "service_name": validated_name,
                "kind": spec.kind,
                "status": "healthy",
                "source": f"simulated:homelab:{validated_name}",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "allow_restart": spec.allow_restart,
                "error": None,
            }

        started = time.monotonic()
        if spec.kind == "http_loopback":
            if spec.health_url is None:
                raise PolicyViolationError("http_loopback service missing health_url")
            http_res = await bounded_http_get_json(
                spec.health_url,
                timeout_seconds=self._config.timeout_seconds,
                max_bytes=min(self._config.max_bytes, 64 * 1024),
            )
            self._audit.record(
                "adapter.homelab.service_status",
                outcome=http_res.status,
                details={"service_name": validated_name, "kind": spec.kind},
            )
            return {
                "service_id": self.service_id,
                "service_name": validated_name,
                "kind": spec.kind,
                "status": http_res.status,
                "source": spec.health_url,
                "observed_at": observed_at,
                "latency_ms": http_res.latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "allow_restart": spec.allow_restart,
                "error": redact_text(http_res.error) if http_res.error else None,
            }

        if spec.kind == "systemd":
            if spec.unit_name is None:
                raise PolicyViolationError("systemd service missing unit_name")
            systemctl_bin = shutil.which("systemctl")
            if not systemctl_bin:
                return {
                    "service_id": self.service_id,
                    "service_name": validated_name,
                    "kind": spec.kind,
                    "status": "unavailable",
                    "source": "systemd",
                    "observed_at": observed_at,
                    "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                    "simulated": False,
                    "untrusted_data": True,
                    "allow_restart": spec.allow_restart,
                    "error": "systemctl binary not available on this host",
                }
            argv = [systemctl_bin]
            if spec.systemd_scope == "user":
                argv.append("--user")
            argv.extend(["is-active", "--", spec.unit_name])
            try:
                rc, stdout, stderr = await _exec_bounded(
                    argv, timeout_seconds=min(self._config.timeout_seconds, 3.0)
                )
                state_text = redact_text((stdout.strip() or stderr.strip() or "unknown")[:64])
                status = "healthy" if rc == 0 and stdout.strip() == "active" else "unavailable"
                err_sys: str | None = (
                    None if status == "healthy" else f"systemd state: {state_text}"
                )
            except (TimeoutError, OSError, PolicyViolationError) as exc:
                status = "unavailable"
                err_sys = redact_text(f"systemctl failed: {type(exc).__name__}")
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            self._audit.record(
                "adapter.homelab.service_status",
                outcome=status,
                details={"service_name": validated_name, "kind": spec.kind},
            )
            return {
                "service_id": self.service_id,
                "service_name": validated_name,
                "kind": spec.kind,
                "unit_name": spec.unit_name,
                "status": status,
                "source": f"systemd:{spec.systemd_scope}:{spec.unit_name}",
                "observed_at": observed_at,
                "latency_ms": latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "allow_restart": spec.allow_restart,
                "error": err_sys,
            }

        # windows_service
        if spec.unit_name is None:
            raise PolicyViolationError("windows_service missing unit_name")
        if os.name != "nt":
            return {
                "service_id": self.service_id,
                "service_name": validated_name,
                "kind": spec.kind,
                "status": "unavailable",
                "source": "windows-scm",
                "observed_at": observed_at,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "simulated": False,
                "untrusted_data": True,
                "allow_restart": spec.allow_restart,
                "error": "Windows service checks require Windows",
            }
        sc_bin = shutil.which("sc") or "sc"
        try:
            rc, stdout, _ = await _exec_bounded(
                [sc_bin, "query", spec.unit_name],
                timeout_seconds=min(self._config.timeout_seconds, 3.0),
            )
            running = rc == 0 and "RUNNING" in stdout.upper()
            status = "healthy" if running else "unavailable"
            err_msg: str | None = None if running else "Windows service is not RUNNING"
        except (TimeoutError, OSError, PolicyViolationError) as exc:
            status = "unavailable"
            err_msg = redact_text(f"sc query failed: {type(exc).__name__}")
        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        self._audit.record(
            "adapter.homelab.service_status",
            outcome=status,
            details={"service_name": validated_name, "kind": spec.kind},
        )
        return {
            "service_id": self.service_id,
            "service_name": validated_name,
            "kind": spec.kind,
            "unit_name": spec.unit_name,
            "status": status,
            "source": f"windows-scm:{spec.unit_name}",
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "allow_restart": spec.allow_restart,
            "error": err_msg,
        }

    async def get_node_status(self, node_id: str) -> dict[str, Any]:
        """Check reachability and status of one explicitly allowlisted homelab node."""
        observed_at = utc_now_iso()
        try:
            validated_id = validate_service_id(node_id)
            allowlist = self._load_allowlist()
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.homelab.node_status",
                outcome="rejected",
                details={"error": err},
            )
            return {
                "service_id": self.service_id,
                "node_id": redact_text(str(node_id)[:64]),
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": self._config.mode == "simulated",
                "untrusted_data": True,
                "error": err,
            }

        spec = allowlist.nodes.get(validated_id)
        if spec is None:
            err = f"Node {validated_id!r} is not in the homelab allowlist"
            self._audit.record(
                "adapter.homelab.node_status",
                outcome="rejected_unlisted",
                details={"node_id": validated_id},
            )
            return {
                "service_id": self.service_id,
                "node_id": validated_id,
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": self._config.mode == "simulated",
                "untrusted_data": True,
                "error": err,
            }

        if self._config.mode == "simulated":
            self._audit.record(
                "adapter.homelab.node_status",
                outcome="simulated",
                details={"node_id": validated_id},
            )
            return {
                "service_id": self.service_id,
                "node_id": validated_id,
                "kind": spec.kind,
                "status": "healthy",
                "source": f"simulated:homelab:node:{validated_id}",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "online": True,
                "error": None,
            }

        started = time.monotonic()
        if spec.kind == "http_health":
            if spec.health_url is None:
                raise PolicyViolationError("http_health node missing health_url")
            http_res = await bounded_private_http_get_json(
                spec.health_url,
                timeout_seconds=self._config.timeout_seconds,
                max_bytes=min(self._config.max_bytes, 64 * 1024),
            )
            self._audit.record(
                "adapter.homelab.node_status",
                outcome=http_res.status,
                details={"node_id": validated_id, "kind": spec.kind},
            )
            return {
                "service_id": self.service_id,
                "node_id": validated_id,
                "kind": spec.kind,
                "status": http_res.status,
                "source": spec.health_url,
                "observed_at": observed_at,
                "latency_ms": http_res.latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "online": http_res.status == "healthy",
                "error": redact_text(http_res.error) if http_res.error else None,
            }

        # tailscale
        if spec.tailscale_name is None:
            raise PolicyViolationError("tailscale node missing tailscale_name")
        ts_bin = shutil.which("tailscale")
        if not ts_bin:
            return {
                "service_id": self.service_id,
                "node_id": validated_id,
                "kind": spec.kind,
                "status": "unavailable",
                "source": "tailscale",
                "observed_at": observed_at,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "simulated": False,
                "untrusted_data": True,
                "online": False,
                "error": "tailscale CLI is not available",
            }
        try:
            rc, stdout, _stderr = await _exec_bounded(
                [ts_bin, "status", "--json"],
                timeout_seconds=min(self._config.timeout_seconds, 3.0),
                max_bytes=MAX_SUBPROCESS_BYTES,
            )
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            if rc != 0:
                self._audit.record(
                    "adapter.homelab.node_status",
                    outcome="unavailable",
                    details={"node_id": validated_id, "rc": rc},
                )
                return {
                    "service_id": self.service_id,
                    "node_id": validated_id,
                    "kind": spec.kind,
                    "status": "unavailable",
                    "source": "tailscale:status",
                    "observed_at": observed_at,
                    "latency_ms": latency_ms,
                    "simulated": False,
                    "untrusted_data": True,
                    "online": False,
                    "error": f"tailscale status exited with {rc}",
                }
            parsed = json.loads(stdout)
            if not isinstance(parsed, dict):
                raise ValueError("tailscale status did not return JSON object")
        except (
            TimeoutError,
            OSError,
            json.JSONDecodeError,
            ValueError,
            PolicyViolationError,
        ) as exc:
            err = redact_text(f"tailscale check failed: {type(exc).__name__}")
            self._audit.record(
                "adapter.homelab.node_status",
                outcome="malformed",
                details={"node_id": validated_id, "error": err},
            )
            return {
                "service_id": self.service_id,
                "node_id": validated_id,
                "kind": spec.kind,
                "status": "malformed",
                "source": "tailscale:status",
                "observed_at": observed_at,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "simulated": False,
                "untrusted_data": True,
                "online": False,
                "error": err,
            }

        peer_info = _extract_tailscale_peer(parsed, spec.tailscale_name)
        if peer_info is None:
            self._audit.record(
                "adapter.homelab.node_status",
                outcome="unavailable",
                details={"node_id": validated_id, "reason": "peer_not_found"},
            )
            return {
                "service_id": self.service_id,
                "node_id": validated_id,
                "kind": spec.kind,
                "status": "unavailable",
                "source": f"tailscale:{spec.tailscale_name}",
                "observed_at": observed_at,
                "latency_ms": latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "online": False,
                "error": f"Allowlisted Tailscale peer {spec.tailscale_name!r} not found",
            }

        status = "healthy" if peer_info["online"] else "unavailable"
        self._audit.record(
            "adapter.homelab.node_status",
            outcome=status,
            details={"node_id": validated_id, "online": peer_info["online"]},
        )
        return {
            "service_id": self.service_id,
            "node_id": validated_id,
            "kind": spec.kind,
            "status": status,
            "source": f"tailscale:{spec.tailscale_name}",
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "peer": peer_info,
            "online": peer_info["online"],
            "error": None if peer_info["online"] else "Tailscale peer is offline",
        }
