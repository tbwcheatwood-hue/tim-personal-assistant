"""Real MCP stdio integration tests for offline SQLite Calendar & Tasks adapter."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from bridge.actions import ControlledActionController
from bridge.policy import BridgeConfig

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.asyncio
async def test_live_mcp_stdio_calendar_tasks_and_restart_persistence(tmp_path: Path) -> None:
    """Create approved task & event, then verify daily_briefing & tasks_search over MCP stdio."""
    cal_db = tmp_path / "live_cal.db"
    cfg = BridgeConfig(
        mode="live",
        read_only_mode=False,
        actions_enabled=True,
        kill_switch=False,
        calendar_db_path=cal_db,
        audit_log_path=tmp_path / "audit.jsonl",
    )
    ctrl = ControlledActionController(tmp_path / "actions.db", config=cfg)

    p_task = ctrl.preview(
        action_name="calendar_task_create",
        args={
            "title": "Qualify Phase 3 release",
            "priority": "high",
            "due_at": "2026-12-06T18:00:00Z",
        },
        actor_id="tim",
    )
    a_task = ctrl.approve(p_task["approval_id"], approved_by="tim")
    ctrl.execute(
        approval_id=p_task["approval_id"],
        token=a_task["token"],
        action_name="calendar_task_create",
        args=p_task["args"],
        actor_id="tim",
        idempotency_key="live-cal-task-1",
    )

    p_evt = ctrl.preview(
        action_name="calendar_event_create",
        args={
            "title": "Phase 3 Review",
            "start_at": "2026-12-06T14:00:00Z",
            "end_at": "2026-12-06T15:00:00Z",
        },
        actor_id="tim",
    )
    a_evt = ctrl.approve(p_evt["approval_id"], approved_by="tim")
    ctrl.execute(
        approval_id=p_evt["approval_id"],
        token=a_evt["token"],
        action_name="calendar_event_create",
        args=p_evt["args"],
        actor_id="tim",
        idempotency_key="live-cal-evt-1",
    )

    env = dict(os.environ)
    env["BRIDGE_MODE"] = "live"
    env["BRIDGE_MEMORY_DB"] = str(tmp_path / "mem.db")
    env["BRIDGE_CALENDAR_DB"] = str(cal_db)
    env["BRIDGE_AUDIT_LOG"] = str(tmp_path / "stdio_audit.jsonl")

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "bridge.server"],
        cwd=str(REPO_ROOT),
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tasks_res = json.loads(
                (
                    await session.call_tool(
                        "tasks_search", {"query": "Qualify Phase 3", "status": "open"}
                    )
                )
                .content[0]
                .text
            )
            assert tasks_res["count"] == 1
            assert tasks_res["untrusted_data"] is True

            brief_res = json.loads(
                (await session.call_tool("daily_briefing", {"date": "2026-12-06"}))
                .content[0]
                .text
            )
            assert brief_res["summary"]["event_count"] == 1
            assert brief_res["summary"]["due_today_count"] == 1
            assert brief_res["events"][0]["title"] == "Phase 3 Review"
