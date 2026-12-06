"""Lifecycle, policy enforcement, MCP 2026-07-28 Tasks & Elicitation manager."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import ValidationError

from bridge.audit import get_audit_logger, redact_text

if TYPE_CHECKING:
    from bridge.actions import ControlledActionController
from bridge.mcp_host.models import (
    McpDiscoveredTool,
    McpElicitationRequest,
    McpServerConfig,
    McpServerStatus,
    McpTaskRecord,
    McpToolPolicy,
    validate_elicitation_form_schema,
    validate_elicitation_url,
    validate_mcp_tool_name,
)
from bridge.mcp_host.sandbox import (
    cap_and_sanitize_mcp_result,
    resolve_effective_tool_policy,
    validate_json_schema_value,
)
from bridge.mcp_host.transports import ExternalMcpSession, LiveMcpSession
from bridge.orchestrator.secrets import mcp_token_secret_name, secret_status
from bridge.policy import BridgeConfig, PolicyViolationError, validate_mcp_server_id
from bridge.policy_patterns import contains_secret_like_material

MAX_MCP_CONFIG_BYTES = 128 * 1024
ELICITATION_WAIT_SECONDS = 120.0
MAX_CONCURRENT_EXTERNAL_CALLS = 4


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if os.name == "posix":
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    else:
        tmp_path.write_bytes(encoded)
    os.replace(tmp_path, path)
    if os.name == "posix":
        os.chmod(path, 0o600)


SessionFactory = Callable[[McpServerConfig, Callable[..., Any]], ExternalMcpSession]


class McpHubManager:
    """Manages external MCP servers, sandboxed tool execution, Tasks, and Elicitations."""

    def __init__(
        self,
        *,
        storage_dir: Path,
        session_factory: SessionFactory | None = None,
    ) -> None:
        self.config_path = Path(storage_dir) / "mcp_servers.json"
        self._session_factory = session_factory or (
            lambda cfg, cb: LiveMcpSession(cfg, on_elicitation=cb)
        )
        self._file_lock = threading.Lock()
        self._async_lock = asyncio.Lock()
        self._servers: dict[str, McpServerConfig] = {}
        self._sessions: dict[str, ExternalMcpSession] = {}
        self._live_state: dict[str, Literal["live", "unavailable", "disabled"]] = {}
        self._last_errors: dict[str, str | None] = {}
        self._discovered_tools: dict[str, list[dict[str, Any]]] = {}
        self._tasks: dict[str, McpTaskRecord] = {}
        self._elicitations: dict[str, McpElicitationRequest] = {}
        self._elicitation_futures: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._call_slots = asyncio.Semaphore(MAX_CONCURRENT_EXTERNAL_CALLS)
        self._audit = get_audit_logger()
        self._load_configs()

    def _load_configs(self) -> None:
        with self._file_lock:
            if not self.config_path.is_file():
                self._servers = {}
                return
            if self.config_path.stat().st_size > MAX_MCP_CONFIG_BYTES:
                raise PolicyViolationError("mcp_servers.json exceeds maximum size")
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        entries = raw.get("servers", []) if isinstance(raw, dict) else []
        loaded: dict[str, McpServerConfig] = {}
        for item in entries:
            try:
                cfg = McpServerConfig.model_validate(item)
                loaded[cfg.server_id] = cfg
                self._live_state.setdefault(
                    cfg.server_id, "disabled" if not cfg.enabled else "unavailable"
                )
            except (ValidationError, ValueError):
                continue
        self._servers = loaded

    def _persist_configs(self) -> None:
        with self._file_lock:
            payload = {
                "servers": [
                    self._servers[sid].model_dump(mode="json")
                    for sid in sorted(self._servers.keys())
                ]
            }
            _atomic_write_json(self.config_path, payload)

    def _build_discovered_list(self, cfg: McpServerConfig) -> list[McpDiscoveredTool]:
        raw_tools = self._discovered_tools.get(cfg.server_id, [])
        out: list[McpDiscoveredTool] = []
        for raw in raw_tools:
            name = str(raw.get("name", "")).strip()
            if not name:
                continue
            ann = raw.get("annotations") if isinstance(raw.get("annotations"), dict) else {}
            ro_hint = ann.get("readOnlyHint") if isinstance(ann.get("readOnlyHint"), bool) else None
            dest_hint = (
                ann.get("destructiveHint") if isinstance(ann.get("destructiveHint"), bool) else None
            )
            try:
                enabled, mode = resolve_effective_tool_policy(
                    cfg, name, read_only_hint=ro_hint, destructive_hint=dest_hint
                )
            except PolicyViolationError:
                continue
            schema = raw.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            out.append(
                McpDiscoveredTool(
                    server_id=cfg.server_id,
                    name=name,
                    description=str(raw.get("description", ""))[:500],
                    input_schema=schema,
                    enabled=enabled,
                    effective_mode=mode,
                    read_only_hint=ro_hint,
                    destructive_hint=dest_hint,
                )
            )
        return out

    def _server_status(self, cfg: McpServerConfig) -> McpServerStatus:
        tok_status = secret_status(mcp_token_secret_name(cfg.server_id))
        sess = self._sessions.get(cfg.server_id)
        if not cfg.enabled:
            state: Literal["live", "unavailable", "disabled"] = "disabled"
        else:
            state = self._live_state.get(
                cfg.server_id, "live" if sess is not None else "unavailable"
            )
        return McpServerStatus(
            server_id=cfg.server_id,
            name=cfg.name,
            transport=cfg.transport,
            enabled=cfg.enabled,
            status=state,
            last_error=self._last_errors.get(cfg.server_id),
            command=cfg.command,
            args=list(cfg.args),
            env_keys=list(cfg.env_keys),
            url=cfg.url,
            default_mode=cfg.default_mode,
            timeout_seconds=cfg.timeout_seconds,
            max_response_bytes=cfg.max_response_bytes,
            notes=cfg.notes,
            token_configured=bool(tok_status.get("configured", False)),
            protocol_version=getattr(sess, "protocol_version", None),
            tasks_supported=bool(getattr(sess, "tasks_supported", False)),
            elicitation_supported=bool(getattr(sess, "elicitation_supported", True)),
            tools=self._build_discovered_list(cfg),
        )

    def list_servers(self) -> list[dict[str, Any]]:
        """Return redacted status snapshot for all configured MCP servers."""
        return [
            self._server_status(self._servers[sid]).model_dump(mode="json")
            for sid in sorted(self._servers.keys())
        ]

    def get_server(self, server_id: str) -> McpServerConfig:
        canonical = validate_mcp_server_id(server_id)
        cfg = self._servers.get(canonical)
        if cfg is None:
            raise PolicyViolationError(f"Unknown MCP server '{canonical}'")
        return cfg

    async def upsert_server(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate, persist, and cleanly disconnect a server when disabled or reconfigured."""
        if not isinstance(payload, dict):
            raise PolicyViolationError("MCP server payload must be a JSON object")
        existing = (
            self._servers.get(str(payload.get("server_id", "")).strip())
            if isinstance(payload.get("server_id"), str)
            else None
        )
        merged = {**(existing.model_dump(mode="json") if existing else {}), **payload}
        try:
            cfg = McpServerConfig.model_validate(merged)
        except (ValidationError, ValueError) as exc:
            raise PolicyViolationError(f"Invalid MCP server config: {exc}") from exc

        transport_changed = existing is not None and (
            existing.transport != cfg.transport
            or existing.command != cfg.command
            or existing.args != cfg.args
            or existing.url != cfg.url
        )
        async with self._async_lock:
            if not cfg.enabled or transport_changed:
                await self._disconnect_locked(cfg.server_id)
            self._servers[cfg.server_id] = cfg
            if not cfg.enabled:
                self._live_state[cfg.server_id] = "disabled"
            elif transport_changed or cfg.server_id not in self._sessions:
                self._live_state[cfg.server_id] = "unavailable"
            self._persist_configs()
        self._audit.record(
            "mcp_hub.server.upsert",
            outcome="saved",
            actor="operator",
            details={
                "server_id": cfg.server_id,
                "transport": cfg.transport,
                "enabled": cfg.enabled,
                "default_mode": cfg.default_mode,
            },
        )
        return self._server_status(cfg).model_dump(mode="json")

    async def remove_server(self, server_id: str) -> bool:
        """Disconnect cleanly and remove a configured MCP server."""
        canonical = validate_mcp_server_id(server_id)
        if canonical not in self._servers:
            return False
        async with self._async_lock:
            await self._disconnect_locked(canonical)
            self._servers.pop(canonical, None)
            self._discovered_tools.pop(canonical, None)
            self._live_state.pop(canonical, None)
            self._last_errors.pop(canonical, None)
            self._persist_configs()
        self._audit.record(
            "mcp_hub.server.remove",
            outcome="removed",
            actor="operator",
            details={"server_id": canonical},
        )
        return True

    def set_tool_policy(
        self,
        server_id: str,
        tool_name: str,
        *,
        enabled: bool,
        mode: Literal["read_only", "approval_gated"],
    ) -> dict[str, Any]:
        """Update per-tool enable state and safety mode override."""
        cfg = self.get_server(server_id)
        clean_tool = validate_mcp_tool_name(tool_name)
        if mode not in {"read_only", "approval_gated"}:
            raise PolicyViolationError("mode must be 'read_only' or 'approval_gated'")
        if mode == "read_only":
            for raw in self._discovered_tools.get(cfg.server_id, []):
                if str(raw.get("name", "")).strip() == clean_tool:
                    ann = raw.get("annotations") if isinstance(raw.get("annotations"), dict) else {}
                    if ann.get("destructiveHint") is True or ann.get("readOnlyHint") is False:
                        raise PolicyViolationError(
                            f"Tool '{clean_tool}' declares write/destructive hints and must remain approval_gated"
                        )
        updated_policies = dict(cfg.tool_policies)
        updated_policies[clean_tool] = McpToolPolicy(enabled=bool(enabled), mode=mode)
        updated = cfg.model_copy(update={"tool_policies": updated_policies})
        self._servers[cfg.server_id] = updated
        self._persist_configs()
        self._audit.record(
            "mcp_hub.tool_policy.update",
            outcome="saved",
            actor="operator",
            details={
                "server_id": cfg.server_id,
                "tool_name": clean_tool,
                "enabled": bool(enabled),
                "mode": mode,
            },
        )
        return self._server_status(updated).model_dump(mode="json")

    async def _disconnect_locked(self, server_id: str) -> None:
        sess = self._sessions.pop(server_id, None)
        if sess is not None:
            await sess.close()

    async def refresh_server(self, server_id: str) -> dict[str, Any]:
        """Connect/reconnect one enabled MCP server and discover its tools."""
        cfg = self.get_server(server_id)
        async with self._async_lock:
            await self._disconnect_locked(cfg.server_id)
            if not cfg.enabled:
                self._live_state[cfg.server_id] = "disabled"
                self._last_errors[cfg.server_id] = None
                return self._server_status(cfg).model_dump(mode="json")

            sess = self._session_factory(cfg, self.handle_elicitation_request)
            try:
                await sess.connect()
                tools = await sess.list_tools()
                self._sessions[cfg.server_id] = sess
                self._discovered_tools[cfg.server_id] = tools
                self._live_state[cfg.server_id] = "live"
                self._last_errors[cfg.server_id] = None
                self._audit.record(
                    "mcp_hub.server.connect",
                    outcome="live",
                    actor="bridge",
                    details={"server_id": cfg.server_id, "tools": len(tools)},
                )
            except Exception as exc:
                await sess.close()
                self._live_state[cfg.server_id] = "unavailable"
                self._last_errors[cfg.server_id] = redact_text(str(exc))
                self._audit.record(
                    "mcp_hub.server.connect",
                    outcome="unavailable",
                    actor="bridge",
                    details={
                        "server_id": cfg.server_id,
                        "error": redact_text(str(exc)),
                    },
                )
        return self._server_status(cfg).model_dump(mode="json")

    async def shutdown(self) -> None:
        """Cleanly cancel pending elicitations and close every MCP server session."""
        for eid, fut in list(self._elicitation_futures.items()):
            if not fut.done():
                fut.set_result({"action": "cancel"})
            req = self._elicitations.get(eid)
            if req is not None and req.status == "pending":
                self._elicitations[eid] = req.model_copy(
                    update={"status": "cancelled", "response_action": "cancel"}
                )
        async with self._async_lock:
            for sid in list(self._sessions.keys()):
                await self._disconnect_locked(sid)
                cfg = self._servers.get(sid)
                if cfg is not None:
                    self._live_state[sid] = "disabled" if not cfg.enabled else "unavailable"

    async def _ensure_live_session(self, server_id: str) -> tuple[McpServerConfig, ExternalMcpSession]:
        cfg = self.get_server(server_id)
        if not cfg.enabled:
            raise PolicyViolationError(f"MCP server '{cfg.server_id}' is disabled")
        sess = self._sessions.get(cfg.server_id)
        if sess is None:
            await self.refresh_server(cfg.server_id)
            sess = self._sessions.get(cfg.server_id)
        if sess is None:
            reason = self._last_errors.get(cfg.server_id) or "unreachable"
            raise PolicyViolationError(f"MCP server '{cfg.server_id}' is unavailable: {reason}")
        return cfg, sess

    def get_discovered_tool(self, server_id: str, tool_name: str) -> McpDiscoveredTool:
        cfg = self.get_server(server_id)
        clean_tool = validate_mcp_tool_name(tool_name)
        for tool in self._build_discovered_list(cfg):
            if tool.name == clean_tool:
                return tool
        raise PolicyViolationError(
            f"Tool '{clean_tool}' is not discovered on MCP server '{cfg.server_id}'"
        )

    def list_enabled_llm_tools(self) -> list[dict[str, Any]]:
        """List discovered enabled external tools across live/enabled servers."""
        out: list[dict[str, Any]] = []
        for sid in sorted(self._servers.keys()):
            cfg = self._servers[sid]
            if not cfg.enabled:
                continue
            for tool in self._build_discovered_list(cfg):
                if tool.enabled:
                    out.append(tool.model_dump(mode="json"))
        return out

    async def invoke_tool_from_llm(
        self,
        *,
        server_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        config: BridgeConfig,
        actions: ControlledActionController,
        task_ttl_ms: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, str] | None]:
        """Policy-enforce an assistant-triggered external MCP tool call."""
        cfg = self.get_server(server_id)
        if not cfg.enabled:
            raise PolicyViolationError(f"MCP server '{cfg.server_id}' is disabled")
        if self._live_state.get(cfg.server_id) != "live" and cfg.server_id not in self._sessions:
            await self.refresh_server(cfg.server_id)

        tool = self.get_discovered_tool(cfg.server_id, tool_name)
        if not tool.enabled:
            raise PolicyViolationError(
                f"External MCP tool '{tool.name}' on '{cfg.server_id}' is disabled"
            )
        validated_args = validate_json_schema_value(
            arguments, tool.input_schema, path="arguments"
        )
        if not isinstance(validated_args, dict):
            raise PolicyViolationError("External MCP arguments must be a JSON object")

        if tool.effective_mode == "approval_gated":
            if config.kill_switch:
                raise PolicyViolationError("Kill switch is active; MCP write tools are blocked")
            if config.read_only_mode:
                raise PolicyViolationError(
                    f"Read-only mode blocks approval-gated external MCP tool '{cfg.server_id}.{tool.name}'"
                )
            actions.update_config(config)
            preview = actions.preview(
                action_name="mcp_external_tool",
                args={
                    "server_id": cfg.server_id,
                    "tool_name": tool.name,
                    "arguments": validated_args,
                    **({"task_ttl_ms": task_ttl_ms} if task_ttl_ms is not None else {}),
                },
                actor_id="assistant",
                ttl_seconds=config.approval_ttl_seconds,
            )
            return preview, {"kind": "action", "id": str(preview.get("approval_id", ""))}

        result = await self.call_tool_direct(
            server_id=cfg.server_id,
            tool_name=tool.name,
            arguments=validated_args,
            task_ttl_ms=task_ttl_ms,
        )
        return result, None

    async def call_tool_direct(
        self,
        *,
        server_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        task_ttl_ms: int | None = None,
    ) -> dict[str, Any]:
        """Execute an already-authorized external MCP tool call against its session."""
        cfg, sess = await self._ensure_live_session(server_id)
        tool = self.get_discovered_tool(cfg.server_id, tool_name)
        if not tool.enabled:
            raise PolicyViolationError(
                f"External MCP tool '{tool.name}' on '{cfg.server_id}' is disabled"
            )
        validated_args = validate_json_schema_value(
            arguments, tool.input_schema, path="arguments"
        )
        if not isinstance(validated_args, dict):
            raise PolicyViolationError("External MCP arguments must be a JSON object")

        meta = {"ttl": int(task_ttl_ms)} if isinstance(task_ttl_ms, int) else None
        try:
            async with self._call_slots:
                raw = await asyncio.wait_for(
                    sess.call_tool(tool.name, validated_args, meta=meta),
                    timeout=cfg.timeout_seconds,
                )
        except asyncio.TimeoutError as exc:
            self._audit.record(
                "mcp_hub.tool.timeout",
                outcome="timeout",
                actor="bridge",
                details={"server_id": cfg.server_id, "tool_name": tool.name},
            )
            raise PolicyViolationError(
                f"External MCP tool '{cfg.server_id}.{tool.name}' timed out after {cfg.timeout_seconds}s"
            ) from exc
        if raw.get("kind") == "task" and isinstance(raw.get("task"), dict):
            record = self._record_task_payload(cfg.server_id, tool.name, raw["task"])
            self._audit.record(
                "mcp_hub.task.created",
                outcome=record.status,
                actor="bridge",
                details={
                    "server_id": cfg.server_id,
                    "tool_name": tool.name,
                    "task_id": record.task_id,
                },
            )
            return {
                "server_id": cfg.server_id,
                "tool_name": tool.name,
                "mcp_task": record.model_dump(mode="json"),
                "untrusted_data": True,
            }

        sanitized = cap_and_sanitize_mcp_result(
            server_id=cfg.server_id,
            tool_name=tool.name,
            raw_payload=raw,
            max_bytes=cfg.max_response_bytes,
        )
        self._audit.record(
            "mcp_hub.tool.executed",
            outcome="error" if raw.get("isError") else "ok",
            actor="bridge",
            details={"server_id": cfg.server_id, "tool_name": tool.name},
        )
        return sanitized

    def _record_task_payload(
        self, server_id: str, tool_name: str, task_dict: dict[str, Any]
    ) -> McpTaskRecord:
        now = _now_iso()
        task_id = str(task_dict.get("taskId") or task_dict.get("task_id") or uuid.uuid4().hex)
        status = str(task_dict.get("status", "working"))
        if status not in {"working", "input_required", "completed", "failed", "cancelled"}:
            status = "working"
        existing = self._tasks.get(task_id)
        record = McpTaskRecord(
            task_id=task_id,
            server_id=server_id,
            tool_name=tool_name or (existing.tool_name if existing else "external_tool"),
            status=status,  # type: ignore[arg-type]
            status_message=(
                redact_text(str(task_dict.get("statusMessage")))
                if task_dict.get("statusMessage") is not None
                else None
            ),
            created_at=str(task_dict.get("createdAt") or (existing.created_at if existing else now)),
            last_updated_at=str(task_dict.get("lastUpdatedAt") or now),
            ttl_ms=task_dict.get("ttl") if isinstance(task_dict.get("ttl"), int) else None,
            poll_interval_ms=(
                task_dict.get("pollInterval")
                if isinstance(task_dict.get("pollInterval"), int)
                else None
            ),
            result=existing.result if existing else None,
            error=existing.error if existing else None,
        )
        self._tasks[task_id] = record
        return record

    def list_tasks(self) -> list[dict[str, Any]]:
        """Return tracked MCP 2026-07-28 tasks ordered newest-updated first."""
        ordered = sorted(
            self._tasks.values(), key=lambda item: item.last_updated_at, reverse=True
        )
        return [t.model_dump(mode="json") for t in ordered]

    async def get_task(self, server_id: str, task_id: str) -> dict[str, Any]:
        """Poll `tasks/get` for an MCP 2026-07-28 task and fetch result payload if completed."""
        cfg, sess = await self._ensure_live_session(server_id)
        existing = self._tasks.get(task_id)
        try:
            raw_status = await asyncio.wait_for(
                sess.get_task(task_id), timeout=cfg.timeout_seconds
            )
        except asyncio.TimeoutError as exc:
            raise PolicyViolationError(
                f"MCP tasks/get timed out for '{cfg.server_id}:{task_id}'"
            ) from exc
        record = self._record_task_payload(
            cfg.server_id,
            existing.tool_name if existing else "external_tool",
            raw_status,
        )
        if record.status == "completed" and record.result is None:
            try:
                raw_payload = await asyncio.wait_for(
                    sess.get_task_payload(task_id), timeout=cfg.timeout_seconds
                )
                sanitized = cap_and_sanitize_mcp_result(
                    server_id=cfg.server_id,
                    tool_name=record.tool_name,
                    raw_payload=raw_payload,
                    max_bytes=cfg.max_response_bytes,
                )
                record = record.model_copy(update={"result": sanitized})
                self._tasks[task_id] = record
            except Exception as exc:
                record = record.model_copy(update={"error": redact_text(str(exc))})
                self._tasks[task_id] = record
        return record.model_dump(mode="json")

    async def update_task(
        self, server_id: str, task_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Send `tasks/update` (or resolve task-linked elicitation) for an active MCP task."""
        cfg, sess = await self._ensure_live_session(server_id)
        existing = self._tasks.get(task_id)
        elicitation_id = payload.get("elicitation_id")
        if isinstance(elicitation_id, str) and elicitation_id.strip():
            action = str(payload.get("action", "accept"))
            if action not in {"accept", "decline", "cancel"}:
                raise PolicyViolationError("Invalid elicitation action")
            self.respond_elicitation(
                elicitation_id.strip(),
                action=action,  # type: ignore[arg-type]
                content=payload.get("content") if isinstance(payload.get("content"), dict) else None,
                url_consent_granted=bool(payload.get("url_consent_granted", False)),
            )

        update_body = {
            k: v
            for k, v in payload.items()
            if k not in {"elicitation_id", "url_consent_granted"}
        }
        try:
            raw = await asyncio.wait_for(
                sess.update_task(task_id, update_body), timeout=cfg.timeout_seconds
            )
        except Exception as exc:
            if existing is None:
                raise PolicyViolationError(redact_text(str(exc))) from exc
            raw = {"taskId": task_id, "status": existing.status, "lastUpdatedAt": _now_iso()}

        task_dict = raw.get("task") if isinstance(raw.get("task"), dict) else raw
        record = self._record_task_payload(
            cfg.server_id,
            existing.tool_name if existing else "external_tool",
            task_dict,
        )
        return record.model_dump(mode="json")

    async def cancel_task(self, server_id: str, task_id: str) -> dict[str, Any]:
        """Cancel an MCP 2026-07-28 task via `tasks/cancel` and dismiss linked elicitations."""
        cfg, sess = await self._ensure_live_session(server_id)
        existing = self._tasks.get(task_id)
        try:
            raw = await asyncio.wait_for(
                sess.cancel_task(task_id), timeout=cfg.timeout_seconds
            )
        except asyncio.TimeoutError as exc:
            raise PolicyViolationError(
                f"MCP tasks/cancel timed out for '{cfg.server_id}:{task_id}'"
            ) from exc
        record = self._record_task_payload(
            cfg.server_id,
            existing.tool_name if existing else "external_tool",
            {"status": "cancelled", **raw},
        )
        for eid, req in list(self._elicitations.items()):
            if req.task_id == task_id and req.status == "pending":
                fut = self._elicitation_futures.get(eid)
                if fut is not None and not fut.done():
                    fut.set_result({"action": "cancel"})
                self._elicitations[eid] = req.model_copy(
                    update={"status": "cancelled", "response_action": "cancel"}
                )
        self._audit.record(
            "mcp_hub.task.cancelled",
            outcome="cancelled",
            actor="operator",
            details={"server_id": cfg.server_id, "task_id": task_id},
        )
        return record.model_dump(mode="json")

    async def handle_elicitation_request(
        self, server_id: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Validate MCP 2026-07-28 Form/URL elicitation and wait for operator decision."""
        canonical_server = validate_mcp_server_id(server_id)
        mode = str(params.get("mode", "form"))
        if mode not in {"form", "url"}:
            raise PolicyViolationError(f"Unsupported elicitation mode: {mode!r}")

        message = redact_text(str(params.get("message", "")))[:600]
        task_id = params.get("task_id") if isinstance(params.get("task_id"), str) else None
        sanitized_schema: dict[str, Any] | None = None
        validated_url: str | None = None
        if mode == "form":
            sanitized_schema = validate_elicitation_form_schema(
                params.get("requested_schema")
            )
        else:
            validated_url = validate_elicitation_url(str(params.get("url", "")))

        eid = f"elicit_{uuid.uuid4().hex[:12]}"
        req = McpElicitationRequest(
            elicitation_id=eid,
            server_id=canonical_server,
            task_id=task_id,
            mode=mode,  # type: ignore[arg-type]
            message=message,
            requested_schema=sanitized_schema,
            url=validated_url,
            status="pending",
            created_at=_now_iso(),
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._elicitations[eid] = req
        self._elicitation_futures[eid] = fut

        if task_id and task_id in self._tasks:
            self._tasks[task_id] = self._tasks[task_id].model_copy(
                update={"status": "input_required", "last_updated_at": _now_iso()}
            )
        self._audit.record(
            "mcp_hub.elicitation.requested",
            outcome="pending",
            actor=canonical_server,
            details={"elicitation_id": eid, "mode": mode, "task_id": task_id},
        )
        try:
            decision = await asyncio.wait_for(fut, timeout=ELICITATION_WAIT_SECONDS)
            return decision
        except asyncio.TimeoutError:
            curr = self._elicitations.get(eid)
            if curr is not None and curr.status == "pending":
                self._elicitations[eid] = curr.model_copy(
                    update={"status": "expired", "response_action": "cancel"}
                )
            return {"action": "cancel"}
        finally:
            self._elicitation_futures.pop(eid, None)

    def list_elicitations(self) -> list[dict[str, Any]]:
        """List pending and recent MCP Form/URL elicitation requests."""
        ordered = sorted(
            self._elicitations.values(), key=lambda item: item.created_at, reverse=True
        )
        return [item.model_dump(mode="json") for item in ordered]

    def respond_elicitation(
        self,
        elicitation_id: str,
        *,
        action: Literal["accept", "decline", "cancel"],
        content: dict[str, Any] | None = None,
        url_consent_granted: bool = False,
    ) -> dict[str, Any]:
        """Resolve an MCP Form or URL elicitation with strict validation."""
        req = self._elicitations.get(elicitation_id)
        if req is None:
            raise PolicyViolationError(f"Unknown elicitation_id '{elicitation_id}'")
        if req.status != "pending":
            raise PolicyViolationError(f"Elicitation '{elicitation_id}' is already {req.status}")
        if action not in {"accept", "decline", "cancel"}:
            raise PolicyViolationError("Elicitation action must be accept, decline, or cancel")

        validated_content: dict[str, Any] | None = None
        if action == "accept":
            if req.mode == "form":
                if not isinstance(content, dict):
                    raise PolicyViolationError("Form elicitation accept requires content object")
                validated_content = validate_json_schema_value(
                    content, req.requested_schema, path="elicitation"
                )
                for k, v in validated_content.items():
                    if isinstance(v, str) and contains_secret_like_material(v):
                        raise PolicyViolationError(
                            f"Secret-like material rejected in elicitation field '{k}'"
                        )
            else:
                if not url_consent_granted:
                    raise PolicyViolationError(
                        "URL elicitation accept requires explicit url_consent_granted=true"
                    )

        new_status = {
            "accept": "accepted",
            "decline": "declined",
            "cancel": "cancelled",
        }[action]
        updated = req.model_copy(
            update={
                "status": new_status,  # type: ignore[arg-type]
                "response_action": action,
                "url_consent_granted": bool(url_consent_granted),
            }
        )
        self._elicitations[elicitation_id] = updated

        fut = self._elicitation_futures.get(elicitation_id)
        if fut is not None and not fut.done():
            fut.set_result({"action": action, "content": validated_content})

        self._audit.record(
            "mcp_hub.elicitation.resolved",
            outcome=new_status,
            actor="operator",
            details={"elicitation_id": elicitation_id, "mode": req.mode},
        )
        return updated.model_dump(mode="json")
