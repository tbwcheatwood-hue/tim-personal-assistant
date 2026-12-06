"""Unit tests for the authenticated loopback Desktop API."""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.policy import BridgeConfig


def _make_client(tmp_path: Path) -> tuple[TestClient, DesktopBridgeContext, dict[str, str]]:
    cfg = BridgeConfig(
        mode="simulated",
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    token = "a" * 64
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token)
    app = create_desktop_app(ctx)
    client = TestClient(app, base_url="http://127.0.0.1:8766")
    return client, ctx, {"Authorization": f"Bearer {token}"}


def test_desktop_api_rejects_missing_auth_and_bad_host(tmp_path: Path) -> None:
    client, _, headers = _make_client(tmp_path)
    assert client.get("/internal/health").status_code == 401
    assert (
        client.get("/internal/health", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )

    bad_host = client.get(
        "/internal/health",
        headers={**headers, "Host": "evil.example:8766"},
    )
    assert bad_host.status_code == 403

    ok = client.get("/internal/health", headers=headers)
    assert ok.status_code == 200
    assert ok.json()["ok"] is True
    assert ok.headers["X-Frame-Options"] == "DENY"
    assert ok.headers["X-Content-Type-Options"] == "nosniff"


def test_desktop_api_memory_proposal_diff_and_approve_reject(tmp_path: Path) -> None:
    client, ctx, headers = _make_client(tmp_path)

    p1 = ctx.memory.propose(
        namespace="proj",
        operation="create",
        key="editor",
        value="neovim",
        source="assistant",
        reason="initial",
    )
    listed = client.get("/api/memory/proposals?status=pending", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["proposals"][0]["current_value"] is None

    approved = client.post(
        f"/api/memory/proposals/{p1['proposal_id']}/approve",
        headers=headers,
        json={"decided_by": "tim", "decision_note": "ok"},
    )
    assert approved.status_code == 200
    rec_id = approved.json()["record_id"]

    p2 = ctx.memory.propose(
        namespace="proj",
        operation="update",
        key="editor",
        value="vscode",
        record_id=rec_id,
        source="assistant",
        reason="switch",
    )
    upd_list = client.get("/api/memory/proposals?status=pending", headers=headers)
    assert upd_list.json()["proposals"][0]["current_value"] == "neovim"
    assert upd_list.json()["proposals"][0]["value"] == "vscode"

    rejected = client.post(
        f"/api/memory/proposals/{p2['proposal_id']}/reject",
        headers=headers,
        json={"decided_by": "tim", "decision_note": "keep neovim"},
    )
    assert rejected.status_code == 200
    assert ctx.memory.get("proj", rec_id)["record"]["value"] == "neovim"


def test_desktop_api_safety_controls_and_action_lifecycle(tmp_path: Path) -> None:
    client, ctx, headers = _make_client(tmp_path)

    prev = ctx.actions.preview(
        action_name="bounded_text_preview",
        args={"text": "deploy note", "label": "note"},
        actor_id="assistant",
    )
    aid = prev["approval_id"]

    # Denied by default read-only mode (must NOT mint/consume approval)
    denied = client.post(
        f"/api/actions/{aid}/approve-execute",
        headers=headers,
        json={"approved_by": "tim"},
    )
    assert denied.status_code == 403
    assert ctx.actions.execution_count() == 0
    assert ctx.actions.get_approval(aid)["status"] == "pending"

    # Unlock read-only + enable actions via safety endpoint
    res_safety = client.post(
        "/api/safety",
        headers=headers,
        json={"read_only_mode": False, "actions_enabled": True, "actor": "tim"},
    )
    assert res_safety.status_code == 200
    assert res_safety.json()["actions_enabled"] is True

    # Engage kill switch -> still denied!
    client.post("/api/safety", headers=headers, json={"kill_switch": True, "actor": "tim"})
    killed = client.post(
        f"/api/actions/{aid}/approve-execute",
        headers=headers,
        json={"approved_by": "tim"},
    )
    assert killed.status_code == 403
    assert "Kill switch" in killed.json()["error"]
    assert ctx.actions.execution_count() == 0

    # Disengage kill switch -> approve-execute succeeds once, never exposes token
    client.post("/api/safety", headers=headers, json={"kill_switch": False, "actor": "tim"})
    ok_exec = client.post(
        f"/api/actions/{aid}/approve-execute",
        headers=headers,
        json={"approved_by": "tim"},
    )
    assert ok_exec.status_code == 200
    body = ok_exec.json()
    assert body["executed"] is True
    assert "token" not in body
    assert ctx.actions.execution_count() == 1

    # Second preview can be rejected cleanly
    prev2 = ctx.actions.preview(
        action_name="bounded_text_preview",
        args={"text": "reject me", "label": "note"},
        actor_id="assistant",
    )
    rej = client.post(
        f"/api/actions/{prev2['approval_id']}/reject",
        headers=headers,
        json={"actor_id": "tim"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"


def test_desktop_api_chat_stream_and_status(tmp_path: Path) -> None:
    client, _, headers = _make_client(tmp_path)

    status = client.get("/api/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["pending_memory_count"] == 0
    assert status.json()["pending_action_count"] == 0

    # Empty message rejected cleanly
    bad_chat = client.post(
        "/api/chat/stream",
        headers=headers,
        json={"provider": "gemini", "model": "gemini-4-hydrogen", "message": "   "},
    )
    assert bad_chat.status_code == 400

    # Unsupported provider streams SSE error cleanly
    sse_resp = client.post(
        "/api/chat/stream",
        headers=headers,
        json={"provider": "unknown", "model": "x", "message": "hello"},
    )
    assert sse_resp.status_code == 200
    assert "event: error" in sse_resp.text


def test_desktop_api_voice_consent_and_shared_tts_preview(tmp_path: Path) -> None:
    """Regression test for AUD-P4-02, AUD-P4-04, and AUD-P4-07."""
    client, ctx, headers = _make_client(tmp_path)

    # Enable sticky TTS consent, then send explicit consent_granted=False -> must reject 403
    settings_res = client.post(
        "/api/voice/settings", headers=headers, json={"tts_consent": True, "muted": False}
    )
    assert settings_res.status_code == 200
    assert settings_res.json()["tts_consent"] is True

    import asyncio

    tool_res, _ = asyncio.run(
        ctx.router._tool_executor.execute("voice_tts_preview", {"text": "Agent preview ready"})
    )
    preview_id = tool_res["preview_id"]

    denied_play = client.post(
        "/api/voice/tts/play",
        headers=headers,
        json={"preview_id": preview_id, "consent_granted": False},
    )
    assert denied_play.status_code == 403

    ok_play = client.post(
        "/api/voice/tts/play",
        headers=headers,
        json={"preview_id": preview_id},
    )
    assert ok_play.status_code == 200
    assert ok_play.json()["played"] is True

    # Approved voice_speak_text respects DesktopBridgeContext mute setting via shared TTSService
    client.post("/api/voice/settings", headers=headers, json={"muted": True})
    client.post(
        "/api/safety",
        headers=headers,
        json={"read_only_mode": False, "actions_enabled": True, "actor": "tim"},
    )
    prev = ctx.actions.preview(
        action_name="voice_speak_text",
        args={"text": "Muted check"},
        actor_id="assistant",
    )
    exec_res = client.post(
        f"/api/actions/{prev['approval_id']}/approve-execute",
        headers=headers,
        json={"approved_by": "tim"},
    )
    assert exec_res.status_code == 200
    assert exec_res.json()["speech"]["status"] == "muted"
    assert exec_res.json()["speech"]["played"] is False



def test_desktop_api_kill_switch_blocks_memory_approval(tmp_path: Path) -> None:
    client, ctx, headers = _make_client(tmp_path)
    prop = ctx.memory.propose(
        namespace="proj",
        operation="create",
        key="host",
        value="localhost",
        source="assistant",
        reason="test",
    )
    client.post("/api/safety", headers=headers, json={"kill_switch": True, "actor": "tim"})
    res = client.post(
        f"/api/memory/proposals/{prop['proposal_id']}/approve",
        headers=headers,
        json={"decided_by": "tim", "decision_note": "blocked"},
    )
    assert res.status_code == 403
    assert ctx.memory.search("proj", "host")["count"] == 0
