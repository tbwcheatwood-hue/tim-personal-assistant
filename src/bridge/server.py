"""Hardened local stdio MCP server for tim-mcp-bridge."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from bridge.adapters.registry import AdapterRegistry, create_default_registry
from bridge.audit import get_audit_logger, redact_text
from bridge.memory import MemoryService
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BridgeConfig,
    PolicyViolationError,
    validate_service_id,
)
from bridge.version import get_version

# Ensure all Python logging goes strictly to stderr, never stdout.
logging.basicConfig(
    level=logging.WARNING,
    stream=sys.stderr,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

mcp = MCPServer("tim-mcp-bridge", version=get_version(), log_level="WARNING")
_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_REGISTRY = create_default_registry()
_CORE_TOOLS = [
    "bridge_capabilities",
    "service_status",
    "memory_search",
    "memory_get",
    "memory_propose",
]


def get_adapter_registry() -> AdapterRegistry:
    """Return the active adapter registry (re-evaluating if adapters were disabled via env)."""
    return _REGISTRY


def _load_config() -> BridgeConfig:
    audit_raw = os.environ.get("BRIDGE_AUDIT_LOG")
    if audit_raw:
        get_audit_logger().set_log_path(Path(audit_raw).expanduser())
    config = BridgeConfig.from_env()
    get_audit_logger().set_log_path(config.audit_log_path)
    return config


def _load_memory() -> MemoryService:
    config = _load_config()
    return MemoryService(config.memory_db_path)


def _rejected_models_payload(error_msg: str, *, simulated: bool = False) -> dict[str, Any]:
    return {
        "service_id": "lm-studio",
        "status": "rejected",
        "source": "policy",
        "observed_at": None,
        "latency_ms": 0.0,
        "simulated": simulated,
        "untrusted_data": True,
        "loaded_models": [],
        "available_models": [],
        "loaded_count": 0,
        "total_count": 0,
        "raw_total_count": 0,
        "truncated": False,
        "error": redact_text(error_msg),
    }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def bridge_capabilities() -> dict[str, Any]:
    """Return bridge version, supported tools, allowlisted services, and live/simulated flags."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record(
            "mcp.bridge_capabilities",
            outcome="invalid_config",
            details={"error": err},
        )
        return {
            "version": get_version(),
            "transport": "stdio",
            "status": "invalid_config",
            "error": err,
        }
    registry = get_adapter_registry()
    supported_tools = list(_CORE_TOOLS) + registry.tool_names()
    audit.record(
        "mcp.bridge_capabilities",
        outcome="ok",
        details={"mode": config.mode, "adapters": registry.service_ids()},
    )
    return {
        "version": get_version(),
        "transport": "stdio",
        "mode": config.mode,
        "live": config.mode == "live",
        "simulated": config.mode == "simulated",
        "read_only_mode": config.read_only_mode,
        "actions_enabled": config.actions_enabled,
        "kill_switch_active": config.kill_switch,
        "allowlisted_services": registry.service_ids(),
        "adapters": registry.list_metadata(),
        "supported_tools": supported_tools,
    }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def service_status(service_id: str) -> dict[str, Any]:
    """Check read-only health of one explicitly allowlisted local service."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.service_status", outcome="invalid_config", details={"error": err})
        return {
            "service_id": redact_text(str(service_id)[:64]),
            "status": "rejected",
            "source": "policy",
            "observed_at": None,
            "simulated": False,
            "error": err,
        }
    try:
        validated_id = validate_service_id(service_id)
    except PolicyViolationError as exc:
        err = redact_text(str(exc))
        audit.record(
            "mcp.service_status",
            outcome="rejected_invalid_id",
            details={"error": err},
        )
        return {
            "service_id": redact_text(str(service_id)[:64]),
            "status": "rejected",
            "source": "policy",
            "observed_at": None,
            "simulated": config.mode == "simulated",
            "error": err,
        }

    registry = get_adapter_registry()
    if validated_id not in ALLOWLISTED_SERVICES or not registry.has(validated_id):
        audit.record(
            "mcp.service_status",
            outcome="rejected_unknown_service",
            details={"service_id": validated_id},
        )
        return {
            "service_id": validated_id,
            "status": "rejected",
            "source": "policy",
            "observed_at": None,
            "simulated": config.mode == "simulated",
            "error": f"Service {validated_id!r} is not in the server allowlist",
        }

    adapter = registry.create_adapter(validated_id, config)
    return await adapter.check_health()


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def lm_studio_models() -> dict[str, Any]:
    """Return read-only LM Studio available and loaded model inventory."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.lm_studio_models", outcome="invalid_config", details={"error": err})
        return _rejected_models_payload(err)

    registry = get_adapter_registry()
    if not registry.has("lm-studio"):
        err = "LM Studio adapter is not registered"
        audit.record("mcp.lm_studio_models", outcome="rejected_unavailable", details={"error": err})
        return _rejected_models_payload(err, simulated=config.mode == "simulated")

    adapter = registry.create_adapter("lm-studio", config)
    return await adapter.get_model_inventory()


async def _call_temu_borg_tool(tool_name: str, method_name: str) -> dict[str, Any]:
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record(f"mcp.{tool_name}", outcome="invalid_config", details={"error": err})
        return {
            "service_id": "temu-borg",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    registry = get_adapter_registry()
    if not registry.has("temu-borg"):
        err = "Temu Borg adapter is not registered"
        audit.record(f"mcp.{tool_name}", outcome="rejected_unavailable", details={"error": err})
        return {
            "service_id": "temu-borg",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    adapter = registry.create_adapter("temu-borg", config)
    try:
        res: dict[str, Any] = await getattr(adapter, method_name)()
        return res
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record(f"mcp.{tool_name}", outcome="rejected", details={"error": err})
        return {
            "service_id": "temu-borg",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def temu_borg_status() -> dict[str, Any]:
    """Return read-only health, loaded models, thermals, and VRAM from local Temu Borg daemon."""
    return await _call_temu_borg_tool("temu_borg_status", "check_health")


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def temu_borg_node_identity() -> dict[str, Any]:
    """Return read-only Temu Borg node identity, GPU inventory, and model list."""
    return await _call_temu_borg_tool("temu_borg_node_identity", "get_node_identity")


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def temu_borg_models() -> dict[str, Any]:
    """Return Temu Borg /v1/models inventory (requires Bearer key when daemon auth is active)."""
    return await _call_temu_borg_tool("temu_borg_models", "get_models")


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def temu_borg_orchestrator_status() -> dict[str, Any]:
    """Return Temu Borg /orchestrator/status (requires Bearer key when daemon auth is active)."""
    return await _call_temu_borg_tool("temu_borg_orchestrator_status", "get_orchestrator_status")


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def homelab_host_metrics() -> dict[str, Any]:
    """Return bounded read-only local host CPU, memory, disk, temperature, and GPU metrics."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.homelab_host_metrics", outcome="invalid_config", details={"error": err})
        return {"service_id": "homelab", "status": "rejected", "untrusted_data": True, "error": err}

    registry = get_adapter_registry()
    if not registry.has("homelab"):
        err = "Homelab adapter is not registered"
        audit.record(
            "mcp.homelab_host_metrics", outcome="rejected_unavailable", details={"error": err}
        )
        return {"service_id": "homelab", "status": "rejected", "untrusted_data": True, "error": err}

    adapter = registry.create_adapter("homelab", config)
    return await adapter.get_host_metrics()


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def homelab_service_status(service_name: str) -> dict[str, Any]:
    """Check read-only status of one operator-allowlisted local service."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record(
            "mcp.homelab_service_status", outcome="invalid_config", details={"error": err}
        )
        return {
            "service_id": "homelab",
            "service_name": redact_text(str(service_name)[:64]),
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }

    registry = get_adapter_registry()
    if not registry.has("homelab"):
        err = "Homelab adapter is not registered"
        audit.record(
            "mcp.homelab_service_status", outcome="rejected_unavailable", details={"error": err}
        )
        return {
            "service_id": "homelab",
            "service_name": redact_text(str(service_name)[:64]),
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }

    adapter = registry.create_adapter("homelab", config)
    return await adapter.get_service_status(service_name)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def homelab_node_status(node_id: str) -> dict[str, Any]:
    """Check read-only reachability of one operator-allowlisted homelab/Tailscale node."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.homelab_node_status", outcome="invalid_config", details={"error": err})
        return {
            "service_id": "homelab",
            "node_id": redact_text(str(node_id)[:64]),
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }

    registry = get_adapter_registry()
    if not registry.has("homelab"):
        err = "Homelab adapter is not registered"
        audit.record(
            "mcp.homelab_node_status", outcome="rejected_unavailable", details={"error": err}
        )
        return {
            "service_id": "homelab",
            "node_id": redact_text(str(node_id)[:64]),
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }

    adapter = registry.create_adapter("homelab", config)
    return await adapter.get_node_status(node_id)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def calendar_upcoming_events(days: int = 7, limit: int = 25) -> dict[str, Any]:
    """List read-only upcoming local and synced calendar events within the next N days."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record(
            "mcp.calendar_upcoming_events", outcome="invalid_config", details={"error": err}
        )
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "events": [],
            "count": 0,
            "error": err,
        }
    registry = get_adapter_registry()
    if not registry.has("calendar-tasks"):
        err = "Calendar & tasks adapter is not registered"
        audit.record(
            "mcp.calendar_upcoming_events", outcome="rejected_unavailable", details={"error": err}
        )
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "events": [],
            "count": 0,
            "error": err,
        }
    adapter = registry.create_adapter("calendar-tasks", config)
    try:
        return await adapter.list_upcoming_events(days=days, limit=limit)
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.calendar_upcoming_events", outcome="rejected", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "events": [],
            "count": 0,
            "error": err,
        }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def tasks_search(query: str = "", status: str = "open", limit: int = 25) -> dict[str, Any]:
    """Search local tasks by substring and status (returned as untrusted_data: true)."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.tasks_search", outcome="invalid_config", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "tasks": [],
            "count": 0,
            "error": err,
        }
    registry = get_adapter_registry()
    if not registry.has("calendar-tasks"):
        err = "Calendar & tasks adapter is not registered"
        audit.record("mcp.tasks_search", outcome="rejected_unavailable", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "tasks": [],
            "count": 0,
            "error": err,
        }
    adapter = registry.create_adapter("calendar-tasks", config)
    try:
        return await adapter.search_tasks(query=query, status=status, limit=limit)
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.tasks_search", outcome="rejected", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "tasks": [],
            "count": 0,
            "error": err,
        }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def daily_briefing(date: str | None = None) -> dict[str, Any]:
    """Generate a read-only daily briefing of events, due-today, overdue, and urgent tasks."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.daily_briefing", outcome="invalid_config", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    registry = get_adapter_registry()
    if not registry.has("calendar-tasks"):
        err = "Calendar & tasks adapter is not registered"
        audit.record("mcp.daily_briefing", outcome="rejected_unavailable", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    adapter = registry.create_adapter("calendar-tasks", config)
    try:
        return await adapter.daily_briefing(date=date)
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.daily_briefing", outcome="rejected", details={"error": err})
        return {
            "service_id": "calendar-tasks",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def voice_capabilities() -> dict[str, Any]:
    """Return local STT/TTS engine and audio backend capabilities without playing audio."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.voice_capabilities", outcome="invalid_config", details={"error": err})
        return {"service_id": "voice", "status": "rejected", "untrusted_data": True, "error": err}
    registry = get_adapter_registry()
    if not registry.has("voice"):
        err = "Voice adapter is not registered"
        audit.record(
            "mcp.voice_capabilities", outcome="rejected_unavailable", details={"error": err}
        )
        return {"service_id": "voice", "status": "rejected", "untrusted_data": True, "error": err}
    adapter = registry.create_adapter("voice", config)
    return await adapter.get_capabilities()


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def voice_tts_preview(text: str) -> dict[str, Any]:
    """Validate and stage a TTS text preview (Stage 05: never plays audio without consent)."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.voice_tts_preview", outcome="invalid_config", details={"error": err})
        return {"service_id": "voice", "status": "rejected", "error": err}
    registry = get_adapter_registry()
    if not registry.has("voice"):
        err = "Voice adapter is not registered"
        audit.record(
            "mcp.voice_tts_preview", outcome="rejected_unavailable", details={"error": err}
        )
        return {"service_id": "voice", "status": "rejected", "error": err}
    adapter = registry.create_adapter("voice", config)
    try:
        return await adapter.tts_preview(text)
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.voice_tts_preview", outcome="rejected", details={"error": err})
        return {"service_id": "voice", "status": "rejected", "error": err}


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def kayock_voice_status() -> dict[str, Any]:
    """Return read-only health, engine capabilities (Piper/Kokoro/RVC), and latency."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record("mcp.kayock_voice_status", outcome="invalid_config", details={"error": err})
        return {
            "service_id": "kayock-voice",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    registry = get_adapter_registry()
    if not registry.has("kayock-voice"):
        err = "Kayock Voice adapter is not registered"
        audit.record(
            "mcp.kayock_voice_status", outcome="rejected_unavailable", details={"error": err}
        )
        return {
            "service_id": "kayock-voice",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    adapter = registry.create_adapter("kayock-voice", config)
    return await adapter.check_health()


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
async def kayock_voice_list_voices() -> dict[str, Any]:
    """List categorized Piper, Special/RVC, Profile, and Kokoro voices installed on Kayock Voice."""
    audit = get_audit_logger()
    try:
        config = _load_config()
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        audit.record(
            "mcp.kayock_voice_list_voices",
            outcome="invalid_config",
            details={"error": err},
        )
        return {
            "service_id": "kayock-voice",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    registry = get_adapter_registry()
    if not registry.has("kayock-voice"):
        err = "Kayock Voice adapter is not registered"
        audit.record(
            "mcp.kayock_voice_list_voices", outcome="rejected_unavailable", details={"error": err}
        )
        return {
            "service_id": "kayock-voice",
            "status": "rejected",
            "untrusted_data": True,
            "error": err,
        }
    adapter = registry.create_adapter("kayock-voice", config)
    return await adapter.list_voices()


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def memory_search(namespace: str, query: str = "", limit: int = 10) -> dict[str, Any]:
    """Search approved shared memory records within one namespace (returned as untrusted data)."""
    try:
        memory = _load_memory()
        return memory.search(namespace=namespace, query=query, limit=limit)
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        get_audit_logger().record(
            "mcp.memory_search",
            outcome="rejected",
            details={"namespace": redact_text(str(namespace)[:64]), "error": err},
        )
        return {
            "error": err,
            "namespace": redact_text(str(namespace)[:64]),
            "count": 0,
            "records": [],
        }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def memory_get(namespace: str, record_id: str) -> dict[str, Any]:
    """Fetch one approved memory record by ID within one namespace (returned as untrusted data)."""
    try:
        memory = _load_memory()
        return memory.get(namespace=namespace, record_id=record_id)
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        get_audit_logger().record(
            "mcp.memory_get",
            outcome="rejected",
            details={"namespace": redact_text(str(namespace)[:64]), "error": err},
        )
        return {
            "found": False,
            "namespace": redact_text(str(namespace)[:64]),
            "record": None,
            "error": err,
        }


@mcp.tool()
def memory_propose(
    namespace: str,
    operation: str,
    key: str,
    value: str | None = None,
    record_id: str | None = None,
    source: str = "agent",
    reason: str = "",
) -> dict[str, Any]:
    """Queue a memory create/update/delete proposal for mandatory human operator approval."""
    try:
        memory = _load_memory()
        return memory.propose(
            namespace=namespace,
            operation=operation,
            key=key,
            value=value,
            record_id=record_id,
            source=source,
            reason=reason,
        )
    except (PolicyViolationError, ValueError) as exc:
        err = redact_text(str(exc))
        get_audit_logger().record(
            "mcp.memory_propose",
            outcome="rejected",
            details={"namespace": redact_text(str(namespace)[:64]), "error": err},
        )
        return {"accepted": False, "status": "rejected", "error": err}


def main() -> int:
    """Start the local stdio MCP server."""
    try:
        _load_config()
    except (PolicyViolationError, ValueError):
        pass
    get_audit_logger().record("mcp.server.start", outcome="ok", details={"version": get_version()})
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
