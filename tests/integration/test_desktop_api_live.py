"""Real subprocess integration tests for bridge.desktop_api + optional live Gemini check."""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from bridge.orchestrator.secrets import get_gemini_api_key
from bridge.version import get_version

REPO_ROOT = Path(__file__).resolve().parents[2]


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_live_desktop_api_subprocess_health_models_and_shutdown(tmp_path: Path) -> None:
    """Spawn bridge.desktop_api over stdin token handshake and verify live LM Studio models."""
    port = _pick_free_port()
    token = secrets.token_hex(32)
    env = dict(os.environ)
    env["BRIDGE_MODE"] = "live"
    env["BRIDGE_MEMORY_DB"] = str(tmp_path / "desktop_live.db")
    env["BRIDGE_AUDIT_LOG"] = str(tmp_path / "desktop_audit.jsonl")

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "bridge.desktop_api",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--token-stdin",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None
    proc.stdin.write(json.dumps({"token": token}) + "\n")
    proc.stdin.flush()
    proc.stdin.close()

    headers = {"Authorization": f"Bearer {token}"}
    base_url = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(40):
            if proc.poll() is not None:
                break
            try:
                r = httpx.get(f"{base_url}/internal/health", headers=headers, timeout=1.0)
                if r.status_code == 200 and r.json().get("ok") is True:
                    ready = True
                    break
            except httpx.RequestError:
                time.sleep(0.15)
        assert ready, f"desktop_api failed to start: rc={proc.poll()}"

        status_resp = httpx.get(f"{base_url}/api/status", headers=headers, timeout=3.0)
        assert status_resp.status_code == 200
        assert status_resp.json()["version"] == get_version()

        models_resp = httpx.get(f"{base_url}/api/models", headers=headers, timeout=3.0)
        assert models_resp.status_code == 200
        lm_status = models_resp.json()["lm_studio"]["status"]
        # Cross-check against direct LM Studio probe on 127.0.0.1:1234
        try:
            direct = httpx.get("http://127.0.0.1:1234/api/v0/models", timeout=2.0)
            if direct.status_code == 200:
                assert lm_status == "healthy"
        except httpx.RequestError:
            assert lm_status == "unreachable"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        # Ensure stdout remains clean (protocol/logging invariant)
        if proc.stdout is not None:
            assert proc.stdout.read() == ""


@pytest.mark.asyncio
async def test_live_gemini_api_tool_call_when_key_configured(tmp_path: Path) -> None:
    """Live Gemini API verification (explicitly skipped when GEMINI_API_KEY is unset)."""
    env_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not env_key:
        pytest.skip("GEMINI_API_KEY / GOOGLE_API_KEY not configured in session")
    key, _ = get_gemini_api_key()
    if not key:
        pytest.skip("GEMINI_API_KEY / GOOGLE_API_KEY not configured in session")

    from bridge.actions import ControlledActionController
    from bridge.adapters.registry import create_default_registry
    from bridge.memory import MemoryService
    from bridge.orchestrator.router import OrchestratorRouter
    from bridge.policy import BridgeConfig, RuntimeSafetyState

    cfg = BridgeConfig(
        mode="live",
        memory_db_path=tmp_path / "gemini_live.db",
        audit_log_path=tmp_path / "gemini_audit.jsonl",
    )
    router = OrchestratorRouter(
        base_config=cfg,
        safety_state=RuntimeSafetyState(cfg),
        registry=create_default_registry(),
        memory=MemoryService(cfg.memory_db_path),
        actions=ControlledActionController(tmp_path / "actions.db", config=cfg),
    )
    events = [
        ev
        async for ev in router.stream_chat(
            provider="gemini",
            model="gemini-4-hydrogen",
            message="Call bridge_capabilities and state only the version number.",
        )
    ]
    assert any(e["type"] == "tool_call" and e["name"] == "bridge_capabilities" for e in events)
    assert any(e["type"] == "done" for e in events)
