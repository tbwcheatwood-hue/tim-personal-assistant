"""Real live host telemetry integration tests for HomelabAdapter & MCP stdio."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from bridge.adapters.homelab import HomelabAdapter
from bridge.policy import BridgeConfig

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.asyncio
async def test_live_homelab_host_metrics_real_hardware(tmp_path: Path) -> None:
    """Verify real local CPU, RAM, disk, and GPU telemetry without mocks."""
    cfg = BridgeConfig(
        mode="live",
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    adapter = HomelabAdapter(cfg)
    metrics = await adapter.get_host_metrics()
    assert metrics["status"] == "healthy"
    assert metrics["simulated"] is False
    assert metrics["untrusted_data"] is True
    assert metrics["memory"]["total_bytes"] > 0
    assert metrics["disk"]["total_bytes"] > 0
    assert metrics["cpu"]["logical_cores"] >= 1
    if shutil.which("nvidia-smi"):
        assert metrics["gpu_status"] == "available"
        assert len(metrics["gpus"]) >= 1


@pytest.mark.asyncio
async def test_live_mcp_stdio_homelab_metrics_and_allowlist_rejection(tmp_path: Path) -> None:
    """Verify homelab_host_metrics and homelab_service_status over real MCP stdio."""
    env = dict(os.environ)
    env["BRIDGE_MODE"] = "live"
    env["BRIDGE_MEMORY_DB"] = str(tmp_path / "stdio_homelab.db")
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
            metrics = json.loads(
                (await session.call_tool("homelab_host_metrics", {})).content[0].text
            )
            assert metrics["status"] == "healthy"
            assert metrics["simulated"] is False
            assert metrics["memory"]["total_bytes"] > 0

            rejected = json.loads(
                (
                    await session.call_tool(
                        "homelab_service_status", {"service_name": "arbitrary-service"}
                    )
                )
                .content[0]
                .text
            )
            assert rejected["status"] == "rejected"
