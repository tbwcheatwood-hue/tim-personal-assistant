"""Approval-gated controlled action validator & executor for external MCP tools."""

from __future__ import annotations

from collections.abc import Callable
import re
from typing import Any

from bridge.policy import BridgeConfig, PolicyViolationError, validate_mcp_server_id

MCP_EXTERNAL_ACTIONS: frozenset[str] = frozenset({"mcp_external_tool"})
_MCP_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")


def validate_mcp_tool_name(tool_name: str) -> str:
    cleaned = str(tool_name or "").strip()
    if not _MCP_TOOL_NAME_RE.fullmatch(cleaned):
        raise PolicyViolationError(f"Invalid external MCP tool name: {tool_name!r}")
    return cleaned


def validate_mcp_external_action(
    action_name: str,
    args: dict[str, Any],
    *,
    denied_exc_cls: type[Exception] = PolicyViolationError,
) -> dict[str, Any]:
    """Validate preview/execution arguments for `mcp_external_tool`."""
    if action_name not in MCP_EXTERNAL_ACTIONS:
        raise denied_exc_cls(f"Unsupported external MCP action: {action_name!r}")
    allowed = {"server_id", "tool_name", "arguments", "task_ttl_ms"}
    unknown = set(args.keys()) - allowed
    if unknown:
        raise PolicyViolationError(
            f"Unsupported args for mcp_external_tool: {sorted(unknown)}"
        )
    server_id = validate_mcp_server_id(str(args.get("server_id", "")))
    tool_name = validate_mcp_tool_name(str(args.get("tool_name", "")))
    raw_arguments = args.get("arguments", {})
    if not isinstance(raw_arguments, dict):
        raise PolicyViolationError("mcp_external_tool arguments must be a JSON object")
    out: dict[str, Any] = {
        "server_id": server_id,
        "tool_name": tool_name,
        "arguments": raw_arguments,
    }
    if "task_ttl_ms" in args and args["task_ttl_ms"] is not None:
        ttl = args["task_ttl_ms"]
        if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 1000 or ttl > 3_600_000:
            raise PolicyViolationError("task_ttl_ms must be between 1000 and 3600000")
        out["task_ttl_ms"] = ttl
    return out


def execute_mcp_external_action(
    *,
    approval_id: str,
    action_name: str,
    validated_args: dict[str, Any],
    now_iso: str,
    idempotency_key: str,
    cfg: BridgeConfig,
    mcp_runner: Callable[[dict[str, Any]], dict[str, Any]] | None,
    denied_exc_cls: type[Exception] = PermissionError,
) -> dict[str, Any]:
    """Execute one human-approved external MCP tool call via runner callback."""
    if cfg.read_only_mode:
        raise denied_exc_cls("External MCP execution is blocked in read-only mode")
    if cfg.kill_switch:
        raise denied_exc_cls("Kill switch is active; external MCP execution is halted")
    if mcp_runner is None:
        raise denied_exc_cls("MCP Hub execution runner is unavailable")

    payload = mcp_runner(dict(validated_args))
    return {
        "executed": True,
        "approval_id": approval_id,
        "action_name": action_name,
        "server_id": validated_args["server_id"],
        "tool_name": validated_args["tool_name"],
        "executed_at": now_iso,
        "idempotency_key": idempotency_key,
        "idempotent_replay": False,
        "mcp_result": payload,
    }
