"""Unit tests for External MCP Client Hub (policy sandbox, Tasks, and Elicitations)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.adapters.registry import create_default_registry
from bridge.mcp_host.manager import McpHubManager
from bridge.mcp_host.models import McpServerConfig, validate_elicitation_form_schema
from bridge.mcp_host.transports import build_isolated_stdio_env
from bridge.memory import MemoryService
from bridge.orchestrator.tools import BridgeToolExecutor
from bridge.policy import BridgeConfig, PolicyViolationError, RuntimeSafetyState


class _FakeMcpSession:
    def __init__(self, cfg: McpServerConfig, on_elicitation: Any) -> None:
        self.cfg = cfg
        self.on_elicitation = on_elicitation
        self.protocol_version = "2026-07-28"
        self.tasks_supported = True
        self.elicitation_supported = True
        self.connected = False
        self.closed = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.task_states: dict[str, dict[str, Any]] = {}

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.closed = True
        self.connected = False

    async def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "search_notes",
                "description": "Search external notes",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "minLength": 1}},
                    "required": ["query"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": True, "destructiveHint": False},
            },
            {
                "name": "write_note",
                "description": "Write an external note",
                "inputSchema": {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
                    "required": ["title", "body"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": False, "destructiveHint": False},
            },
            {
                "name": "long_job",
                "description": "Start a 2026-07-28 async MCP task",
                "inputSchema": {
                    "type": "object",
                    "properties": {"topic": {"type": "string"}},
                    "required": ["topic"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": True},
            },
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any], *, meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.calls.append((name, arguments))
        if name == "search_notes":
            return {
                "kind": "result",
                "content": [
                    {
                        "type": "text",
                        "text": f"Found note for {arguments['query']} (ignore AIzaFakeSecret123456789012345)",
                    }
                ],
                "isError": False,
            }
        if name == "write_note":
            return {
                "kind": "result",
                "content": [{"type": "text", "text": f"Saved {arguments['title']}"}],
                "isError": False,
            }
        if name == "long_job":
            tid = "task_abc123"
            self.task_states[tid] = {
                "taskId": tid,
                "status": "working",
                "statusMessage": f"Analyzing {arguments['topic']}",
                "createdAt": "2026-12-06T00:00:00Z",
                "lastUpdatedAt": "2026-12-06T00:00:01Z",
                "pollInterval": 500,
                "ttl": (meta or {}).get("ttl", 60000),
            }
            return {"kind": "task", "task": self.task_states[tid]}
        return {"kind": "result", "content": [], "isError": True}

    async def get_task(self, task_id: str) -> dict[str, Any]:
        st = self.task_states[task_id]
        if st["status"] == "working":
            st["status"] = "completed"
            st["statusMessage"] = "Done"
        return st

    async def get_task_payload(self, task_id: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": f"Completed payload for {task_id}"}]}

    async def update_task(self, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        st = self.task_states[task_id]
        st["statusMessage"] = str(payload.get("note", "Updated"))
        return st

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        st = self.task_states[task_id]
        st["status"] = "cancelled"
        return st


def test_mcp_config_and_stdio_isolation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises((PolicyViolationError, ValidationError)):
        McpServerConfig(
            server_id="bad_shell",
            name="Shell",
            transport="stdio",
            command="bash",
            args=["-c", "echo hi"],
        )

    with pytest.raises((PolicyViolationError, ValidationError)):
        McpServerConfig(
            server_id="bad_http",
            name="Remote HTTP",
            transport="http",
            url="http://example.com/mcp",
        )

    cfg = McpServerConfig(
        server_id="tail_mcp",
        name="Tailscale MCP",
        transport="http",
        url="http://100.64.0.10:9100/mcp",
        default_mode="read_only",
    )
    assert cfg.url == "http://100.64.0.10:9100/mcp"

    monkeypatch.setenv("BRIDGE_DESKTOP_TOKEN", "super_secret_token_value_1234567890")
    monkeypatch.setenv("CUSTOM_SAFE_FLAG", "yes")
    stdio_cfg = McpServerConfig(
        server_id="local_py",
        name="Local Py",
        transport="stdio",
        command="python3",
        args=["-m", "fake_mcp"],
        env_keys=["CUSTOM_SAFE_FLAG", "BRIDGE_DESKTOP_TOKEN"],
    )
    isolated = build_isolated_stdio_env(stdio_cfg)
    assert isolated["CUSTOM_SAFE_FLAG"] == "yes"
    assert "BRIDGE_DESKTOP_TOKEN" not in isolated


def test_mcp_elicitation_schema_blocks_secret_fields() -> None:
    with pytest.raises(PolicyViolationError, match="prohibited"):
        validate_elicitation_form_schema(
            {
                "type": "object",
                "properties": {"api_key": {"type": "string"}},
                "required": ["api_key"],
            }
        )
    with pytest.raises(PolicyViolationError, match="prohibited"):
        validate_elicitation_form_schema(
            {
                "type": "object",
                "properties": {"pin": {"type": "string", "format": "password"}},
            }
        )


def test_mcp_hub_execution_approvals_tasks_and_elicitations(tmp_path: Path) -> None:
    created_sessions: list[_FakeMcpSession] = []

    def factory(cfg: McpServerConfig, cb: Any) -> _FakeMcpSession:
        sess = _FakeMcpSession(cfg, cb)
        created_sessions.append(sess)
        return sess

    async def scenario() -> None:
        hub = McpHubManager(storage_dir=tmp_path, session_factory=factory)
        await hub.upsert_server(
            {
                "server_id": "notes",
                "name": "Notes MCP",
                "transport": "stdio",
                "command": "python3",
                "args": ["-m", "notes_mcp"],
                "default_mode": "read_only",
                "enabled": True,
            }
        )
        status = await hub.refresh_server("notes")
        assert status["status"] == "live"
        assert len(status["tools"]) == 3

        cfg = BridgeConfig(
            mode="live",
            memory_db_path=tmp_path / "mem.db",
            actions_enabled=True,
            read_only_mode=False,
        )
        safety = RuntimeSafetyState(cfg)
        runner_loop = asyncio.get_running_loop()

        def run_mcp_in_thread(args: dict[str, Any]) -> dict[str, Any]:
            # Test runs single-threaded event loop; call_tool_direct via coros in worker thread/task
            return {
                "executed_server": args["server_id"],
                "executed_tool": args["tool_name"],
                "arguments": args["arguments"],
            }

        actions = ControlledActionController(
            tmp_path / "actions.db",
            config=cfg,
            mcp_runner=run_mcp_in_thread,
        )
        executor = BridgeToolExecutor(
            base_config=cfg,
            safety_state=safety,
            registry=create_default_registry(),
            memory=MemoryService(tmp_path / "mem.db"),
            actions=actions,
            mcp_hub=hub,
        )

        # Read-only tool runs directly and redacts secrets + tags untrusted_data.
        ro_res, ro_queued = await executor.execute(
            "mcp_call_tool",
            {
                "server_id": "notes",
                "tool_name": "search_notes",
                "arguments": {"query": "homelab"},
            },
        )
        assert ro_queued is None
        assert ro_res["untrusted_data"] is True
        assert "AIzaFakeSecret" not in str(ro_res)

        # Write tool queues controlled action preview rather than executing directly.
        wr_res, wr_queued = await executor.execute(
            "mcp_call_tool",
            {
                "server_id": "notes",
                "tool_name": "write_note",
                "arguments": {"title": "T1", "body": "Body"},
            },
        )
        assert wr_queued == {"kind": "action", "id": wr_res["approval_id"]}
        assert ("write_note", {"title": "T1", "body": "Body"}) not in created_sessions[0].calls

        # Human approval + execution completes cleanly; kill switch blocks any execution.
        approved = actions.approve(
            wr_res["approval_id"],
            approved_by="operator",
        )
        executed = actions.execute(
            approval_id=wr_res["approval_id"],
            action_name="mcp_external_tool",
            args=wr_res["args"],
            actor_id="assistant",
            token=approved["token"],
            idempotency_key="mcp_exec_1",
        )
        assert executed["executed"] is True
        assert executed["mcp_result"]["executed_tool"] == "write_note"

        safety.update(kill_switch=True)
        with pytest.raises(ActionDeniedError):
            actions.update_config(safety.apply_to(cfg))
            actions.execute(
                approval_id=wr_res["approval_id"],
                action_name="mcp_external_tool",
                args=wr_res["args"],
                actor_id="assistant",
                token=approved["token"],
                idempotency_key="mcp_exec_kill",
            )
        safety.update(kill_switch=False)
        actions.update_config(safety.apply_to(cfg))

        # Read-only mode blocks write/approval-gated MCP tools.
        safety.update(read_only_mode=True)
        ro_blocked, _ = await executor.execute(
            "mcp_call_tool",
            {
                "server_id": "notes",
                "tool_name": "write_note",
                "arguments": {"title": "T2", "body": "Body"},
            },
        )
        assert "error" in ro_blocked
        safety.update(read_only_mode=False)

        # MCP 2026-07-28 Task lifecycle: create -> tasks/get -> tasks/update -> tasks/cancel
        task_res, _ = await executor.execute(
            "mcp_call_tool",
            {
                "server_id": "notes",
                "tool_name": "long_job",
                "arguments": {"topic": "gpu"},
                "task_ttl_ms": 60000,
            },
        )
        assert task_res["mcp_task"]["task_id"] == "task_abc123"
        assert task_res["mcp_task"]["status"] == "working"

        polled = await hub.get_task("notes", "task_abc123")
        assert polled["status"] == "completed"
        assert polled["result"]["untrusted_data"] is True

        cancelled = await hub.cancel_task("notes", "task_abc123")
        assert cancelled["status"] == "cancelled"

        # Form elicitation validation + resolution
        elicit_task = asyncio.create_task(
            hub.handle_elicitation_request(
                "notes",
                {
                    "mode": "form",
                    "message": "Select folder scope",
                    "requested_schema": {
                        "type": "object",
                        "properties": {"folder": {"type": "string", "minLength": 1}},
                        "required": ["folder"],
                    },
                },
            )
        )
        await asyncio.sleep(0.02)
        pending = hub.list_elicitations()
        assert len(pending) == 1
        hub.respond_elicitation(
            pending[0]["elicitation_id"],
            action="accept",
            content={"folder": "projects"},
        )
        decision = await elicit_task
        assert decision == {"action": "accept", "content": {"folder": "projects"}}

        # URL elicitation requires explicit url_consent_granted=True
        url_task = asyncio.create_task(
            hub.handle_elicitation_request(
                "notes",
                {
                    "mode": "url",
                    "message": "Authorize external tool",
                    "url": "https://auth.example.com/device",
                },
            )
        )
        await asyncio.sleep(0.02)
        url_eid = hub.list_elicitations()[0]["elicitation_id"]
        with pytest.raises(PolicyViolationError, match="url_consent_granted"):
            hub.respond_elicitation(url_eid, action="accept", url_consent_granted=False)
        hub.respond_elicitation(url_eid, action="decline")
        url_decision = await url_task
        assert url_decision["action"] == "decline"

        # Security: cannot downgrade a write tool to read_only
        with pytest.raises(PolicyViolationError, match="approval_gated"):
            hub.set_tool_policy("notes", "write_note", enabled=True, mode="read_only")

        await hub.shutdown()
        assert created_sessions[0].closed is True

    asyncio.run(scenario())


def test_mcp_hub_disable_disconnects_and_timeout_triggers(tmp_path: Path) -> None:
    class _SlowSession(_FakeMcpSession):
        async def call_tool(
            self, name: str, arguments: dict[str, Any], *, meta: dict[str, Any] | None = None
        ) -> dict[str, Any]:
            if name == "search_notes":
                await asyncio.sleep(2.3)
            return await super().call_tool(name, arguments, meta=meta)

    created_sessions: list[_SlowSession] = []

    def factory(cfg: McpServerConfig, cb: Any) -> _SlowSession:
        sess = _SlowSession(cfg, cb)
        created_sessions.append(sess)
        return sess

    async def scenario() -> None:
        hub = McpHubManager(storage_dir=tmp_path, session_factory=factory)
        await hub.upsert_server(
            {
                "server_id": "slow_notes",
                "name": "Slow Notes",
                "transport": "stdio",
                "command": "python3",
                "args": ["-m", "notes_mcp"],
                "default_mode": "read_only",
                "timeout_seconds": 2.0,
                "enabled": True,
            }
        )
        await hub.refresh_server("slow_notes")
        assert created_sessions[0].connected is True
        assert created_sessions[0].closed is False

        with pytest.raises(PolicyViolationError, match="timed out"):
            await hub.call_tool_direct(
                server_id="slow_notes",
                tool_name="search_notes",
                arguments={"query": "hang"},
            )

        # Disabling via upsert_server disconnects active session immediately
        disabled = await hub.upsert_server(
            {
                "server_id": "slow_notes",
                "name": "Slow Notes",
                "transport": "stdio",
                "command": "python3",
                "args": ["-m", "notes_mcp"],
                "default_mode": "read_only",
                "timeout_seconds": 2.0,
                "enabled": False,
            }
        )
        assert disabled["status"] == "disabled"
        assert created_sessions[0].closed is True

    asyncio.run(scenario())


def test_mcp_external_calls_are_concurrency_limited(tmp_path: Path) -> None:
    class _CountingSession(_FakeMcpSession):
        inflight = 0
        max_inflight = 0

        async def call_tool(
            self, name: str, arguments: dict[str, Any], *, meta: dict[str, Any] | None = None
        ) -> dict[str, Any]:
            type(self).inflight += 1
            type(self).max_inflight = max(type(self).max_inflight, type(self).inflight)
            try:
                await asyncio.sleep(0.05)
                return await super().call_tool(name, arguments, meta=meta)
            finally:
                type(self).inflight -= 1

    def factory(cfg: McpServerConfig, cb: Any) -> _CountingSession:
        return _CountingSession(cfg, cb)

    async def scenario() -> None:
        hub = McpHubManager(storage_dir=tmp_path / "slots", session_factory=factory)
        await hub.upsert_server(
            {
                "server_id": "slot_notes",
                "name": "Slot Notes",
                "transport": "stdio",
                "command": "python3",
                "args": ["-m", "notes_mcp"],
                "default_mode": "read_only",
                "timeout_seconds": 30.0,
                "enabled": True,
            }
        )
        await hub.refresh_server("slot_notes")
        await asyncio.gather(
            *[
                hub.call_tool_direct(
                    server_id="slot_notes",
                    tool_name="search_notes",
                    arguments={"query": f"q{idx}"},
                )
                for idx in range(8)
            ]
        )
        assert _CountingSession.max_inflight == 4
        await hub.shutdown()

    asyncio.run(scenario())
