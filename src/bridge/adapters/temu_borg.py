"""Independently removable read-only adapter for local/LAN Temu Borg Swarm Gateway."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bridge.audit import get_audit_logger, redact_text, redact_value
from bridge.orchestrator.secrets import get_temu_borg_api_key
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BoundedHttpResult,
    BridgeConfig,
    PolicyViolationError,
    bounded_private_http_get_json,
    utc_now_iso,
    validate_temu_borg_url,
)

MAX_TEMU_MODELS = 100
MAX_TEMU_GPUS = 16

ADAPTER_METADATA = {
    "service_id": "temu-borg",
    "owner": ALLOWLISTED_SERVICES["temu-borg"].owner,
    "permission_scope": ALLOWLISTED_SERVICES["temu-borg"].permission_scope,
    "read_only": True,
}


def _bounded_str_list(raw: Any, limit: int = MAX_TEMU_MODELS) -> tuple[list[str], int, bool]:
    if not isinstance(raw, list):
        return [], 0, False
    raw_count = len(raw)
    items = [redact_text(str(x)[:160]) for x in raw[:limit]]
    return items, raw_count, raw_count > limit


def _bounded_gpus(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:MAX_TEMU_GPUS]:
        if isinstance(item, dict):
            out.append(dict(redact_value(item)))
    return out


class TemuBorgAdapter:
    """Strict read-only adapter for Temu Borg daemon (/health, /api/node/identity, /v1/models)."""

    service_id = "temu-borg"

    def __init__(
        self,
        config: BridgeConfig,
        *,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._config = config
        self._spec = ALLOWLISTED_SERVICES[self.service_id]
        self._client_factory = client_factory
        self._audit = get_audit_logger()

    async def _fetch(
        self, path: str, *, use_api_key: bool = False
    ) -> tuple[str, BoundedHttpResult]:
        base = validate_temu_borg_url(self._config.temu_borg_base_url)
        url = f"{base}{path}"
        headers: dict[str, str] | None = None
        if use_api_key:
            key, _ = get_temu_borg_api_key()
            if key:
                headers = {"Authorization": f"Bearer {key}"}
        res = await bounded_private_http_get_json(
            url,
            timeout_seconds=self._config.timeout_seconds,
            max_bytes=self._config.max_bytes,
            headers=headers,
            client_factory=self._client_factory,
        )
        return url, res

    async def check_health(self) -> dict[str, Any]:
        """Query Temu Borg /health (or explicit simulated fixture) read-only."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.temu_borg.health", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:temu-borg",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "service": "lm-swarm-gateway",
                "state": "online",
                "hostname": "simulated-host",
                "os": "linux",
                "node_id": "sim-node-01",
                "tailscale_ip": "100.64.0.10",
                "inference_backend": {
                    "status": "online",
                    "url": "http://127.0.0.1:1234",
                    "loaded_models": ["simulated-qwen-local"],
                },
                "loaded_models": ["simulated-qwen-local"],
                "thermal": {"cpu_temperature_c": 42.0, "gpus": []},
                "vram": {"total_mb": 6144, "used_mb": 1024, "free_mb": 5120},
                "mcp_tool_count": 6,
                "error": None,
            }

        try:
            url, http_res = await self._fetch(self._spec.health_path, use_api_key=False)
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.temu_borg.health", outcome="rejected", details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": False,
                "untrusted_data": True,
                "error": err,
            }

        if http_res.status != "healthy" or http_res.payload is None:
            err = redact_text(http_res.error or f"Temu Borg returned status {http_res.status}")
            self._audit.record(
                "adapter.temu_borg.health", outcome=http_res.status, details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": http_res.status,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": http_res.latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "loaded_models": [],
                "error": err,
            }

        p = http_res.payload
        loaded_models, _, _ = _bounded_str_list(p.get("loaded_models"))
        raw_thermal = p.get("thermal")
        thermal_raw: dict[str, Any] = raw_thermal if isinstance(raw_thermal, dict) else {}
        raw_backend = p.get("inference_backend")
        backend_raw: dict[str, Any] = raw_backend if isinstance(raw_backend, dict) else {}
        raw_vram = p.get("vram")
        vram_raw: dict[str, Any] = raw_vram if isinstance(raw_vram, dict) else {}
        raw_mcp = p.get("mcp_tools")
        mcp_tools: list[Any] = raw_mcp if isinstance(raw_mcp, list) else []

        self._audit.record(
            "adapter.temu_borg.health",
            outcome="healthy",
            details={"latency_ms": http_res.latency_ms, "loaded_count": len(loaded_models)},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": url,
            "observed_at": observed_at,
            "latency_ms": http_res.latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "service": redact_text(str(p.get("service", "")))[:64],
            "state": redact_text(str(p.get("state", "")))[:32],
            "hostname": redact_text(str(p.get("hostname", "")))[:128],
            "os": redact_text(str(p.get("os", "")))[:32],
            "node_id": redact_text(str(p.get("node_id", "")))[:128],
            "tailscale_ip": (
                redact_text(str(p["tailscale_ip"]))[:64] if p.get("tailscale_ip") else None
            ),
            "inference_backend": dict(redact_value(backend_raw)),
            "loaded_models": loaded_models,
            "thermal": {
                "cpu_temperature_c": thermal_raw.get("cpu_temperature_c"),
                "gpus": _bounded_gpus(thermal_raw.get("gpus")),
            },
            "vram": dict(redact_value(vram_raw)),
            "mcp_tool_count": len(mcp_tools),
            "error": None,
        }

    async def get_node_identity(self) -> dict[str, Any]:
        """Fetch bounded read-only node identity, GPU telemetry, and model catalog."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.temu_borg.identity", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:temu-borg",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "daemon_version": "0.1.0",
                "arch": "x86_64",
                "gpu_vendor": "nvidia",
                "gpus": [],
                "models": ["simulated-qwen-local"],
                "loaded_models": ["simulated-qwen-local"],
                "total_count": 1,
                "truncated": False,
                "vram": {"total_mb": 6144, "used_mb": 1024, "free_mb": 5120},
                "error": None,
            }

        try:
            url, http_res = await self._fetch("/api/node/identity", use_api_key=False)
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.temu_borg.identity", outcome="rejected", details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": False,
                "untrusted_data": True,
                "gpus": [],
                "models": [],
                "loaded_models": [],
                "total_count": 0,
                "truncated": False,
                "error": err,
            }
        if http_res.status != "healthy" or http_res.payload is None:
            err = redact_text(http_res.error or f"HTTP failure: {http_res.status}")
            self._audit.record(
                "adapter.temu_borg.identity", outcome=http_res.status, details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": http_res.status,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": http_res.latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "gpus": [],
                "models": [],
                "loaded_models": [],
                "total_count": 0,
                "truncated": False,
                "error": err,
            }

        p = http_res.payload
        models, raw_total, truncated = _bounded_str_list(p.get("models"))
        loaded_models, _, _ = _bounded_str_list(p.get("loaded_models"))
        gpus = _bounded_gpus(p.get("gpus"))
        vram_raw = p.get("vram") if isinstance(p.get("vram"), dict) else {}

        self._audit.record(
            "adapter.temu_borg.identity",
            outcome="healthy",
            details={"models": len(models), "gpus": len(gpus), "truncated": truncated},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": url,
            "observed_at": observed_at,
            "latency_ms": http_res.latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "daemon_version": redact_text(str(p.get("daemon_version", "")))[:32],
            "arch": redact_text(str(p.get("arch", "")))[:32],
            "gpu_vendor": redact_text(str(p.get("gpu_vendor", "")))[:32],
            "tailscale_ip": (
                redact_text(str(p["tailscale_ip"]))[:64] if p.get("tailscale_ip") else None
            ),
            "gpus": gpus,
            "models": models,
            "loaded_models": loaded_models,
            "total_count": raw_total,
            "truncated": truncated,
            "vram": dict(redact_value(vram_raw)),
            "error": None,
        }

    async def get_models(self) -> dict[str, Any]:
        """Fetch /v1/models (requires Temu Borg Bearer API key when auth is enabled)."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.temu_borg.models", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:temu-borg",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "models": [{"id": "simulated-qwen-local", "owned_by": "simulated"}],
                "count": 1,
                "truncated": False,
                "error": None,
            }

        key, key_src = get_temu_borg_api_key()
        try:
            url, http_res = await self._fetch(self._spec.models_path, use_api_key=True)
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.temu_borg.models", outcome="rejected", details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": False,
                "untrusted_data": True,
                "key_configured": bool(key),
                "models": [],
                "count": 0,
                "truncated": False,
                "error": err,
            }
        if http_res.status != "healthy" or http_res.payload is None:
            err = redact_text(http_res.error or f"Temu Borg returned {http_res.status}")
            self._audit.record(
                "adapter.temu_borg.models",
                outcome=http_res.status,
                details={"key_configured": bool(key), "key_source": key_src, "error": err},
            )
            return {
                "service_id": self.service_id,
                "status": http_res.status,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": http_res.latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "key_configured": bool(key),
                "models": [],
                "count": 0,
                "truncated": False,
                "error": err,
            }

        data = http_res.payload.get("data")
        items = data if isinstance(data, list) else []
        truncated = len(items) > MAX_TEMU_MODELS
        bounded = [dict(redact_value(m)) for m in items[:MAX_TEMU_MODELS] if isinstance(m, dict)]
        self._audit.record(
            "adapter.temu_borg.models",
            outcome="healthy",
            details={"count": len(bounded), "truncated": truncated},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": url,
            "observed_at": observed_at,
            "latency_ms": http_res.latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "key_configured": bool(key),
            "models": bounded,
            "count": len(bounded),
            "truncated": truncated,
            "error": None,
        }

    async def get_orchestrator_status(self) -> dict[str, Any]:
        """Fetch /orchestrator/status read-only (requires API key when auth is enabled)."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.temu_borg.orchestrator", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:temu-borg",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "orchestrator": {"active_tasks": 0, "agents": 0},
                "error": None,
            }

        key, key_src = get_temu_borg_api_key()
        try:
            url, http_res = await self._fetch("/orchestrator/status", use_api_key=True)
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.temu_borg.orchestrator", outcome="rejected", details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": "rejected",
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": False,
                "untrusted_data": True,
                "key_configured": bool(key),
                "orchestrator": {},
                "error": err,
            }
        if http_res.status != "healthy" or http_res.payload is None:
            err = redact_text(http_res.error or f"Temu Borg returned {http_res.status}")
            self._audit.record(
                "adapter.temu_borg.orchestrator",
                outcome=http_res.status,
                details={"key_configured": bool(key), "key_source": key_src, "error": err},
            )
            return {
                "service_id": self.service_id,
                "status": http_res.status,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": http_res.latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "key_configured": bool(key),
                "orchestrator": {},
                "error": err,
            }

        self._audit.record("adapter.temu_borg.orchestrator", outcome="healthy")
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": url,
            "observed_at": observed_at,
            "latency_ms": http_res.latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "key_configured": bool(key),
            "orchestrator": dict(redact_value(http_res.payload)),
            "error": None,
        }
