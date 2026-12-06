"""Unit tests for SQLite + FTS5 ConversationStore and thread API routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from bridge.conversations import ConversationStore
from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.policy import BridgeConfig


def _make_client(tmp_path: Path) -> tuple[TestClient, DesktopBridgeContext, dict[str, str]]:
    cfg = BridgeConfig(
        mode="simulated",
        memory_db_path=tmp_path / "memory.db",
        calendar_db_path=tmp_path / "calendar.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    token = "c" * 40
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token)
    app = create_desktop_app(ctx)
    headers = {"Host": "127.0.0.1:8766", "Authorization": f"Bearer {token}"}
    return TestClient(app), ctx, headers


def test_conversation_store_migrations_fts5_attachments_and_export(tmp_path: Path) -> None:
    db_path = tmp_path / "conversations.db"
    store = ConversationStore(db_path)
    assert store.schema_version() == 1

    # Create thread and auto-title on first user message
    t1 = store.create_thread(provider="gemini", model="gemini-4-hydrogen")
    assert t1["title"] == "New Chat"

    store.append_message(
        thread_id=t1["thread_id"],
        message_id="msg_u1",
        role="user",
        content="Check homelab GPU temperature and inspect report.md",
        provider="gemini",
        model="gemini-4-hydrogen",
        attachments=[
            {
                "id": "att_1",
                "filename": "report.md",
                "mime_type": "text/markdown",
                "category": "text",
                "size_bytes": 128,
                "sha256": "a" * 64,
                "status": "ready",
                "truncated": False,
                "estimated_tokens": 32,
            }
        ],
    )
    store.append_message(
        thread_id=t1["thread_id"],
        message_id="msg_a1",
        role="assistant",
        content="All temperatures look nominal. sk-FakeSecretToken123456789012 redacted.",
        provider="gemini",
        model="gemini-4-hydrogen",
        tools=[
            {
                "call_id": "c1",
                "name": "homelab_metrics",
                "arguments": {"node": "workstation"},
                "result": {"gpu_temp_c": 51, "note": "rtx3050_nominal"},
            }
        ],
    )

    loaded = store.get_thread(t1["thread_id"])
    assert loaded is not None
    assert loaded["title"].startswith("Check homelab GPU temperature")
    assert loaded["message_count"] == 2
    assert loaded["messages"][0]["attachments"][0]["filename"] == "report.md"
    assert "FakeSecretToken123456789012" not in loaded["messages"][1]["content"]
    assert "[REDACTED_KEY]" in loaded["messages"][1]["content"]

    # FTS5 search across title, message content, attachment filename, and tool output
    assert len(store.search_threads("homelab")) == 1
    assert len(store.search_threads("rtx3050_nominal")) == 1
    assert len(store.search_threads("report.md")) == 1

    # FTS5 special-character query must not raise OperationalError
    punctuation_res = store.search_threads('foo:bar (test) "unclosed NOT OR')
    assert isinstance(punctuation_res, list)

    # Pinning and ordering
    t2 = store.create_thread(title="Pinned Ops Thread", provider="lm-studio", model="qwen")
    store.pin_thread(t2["thread_id"], True)
    ordered = store.list_threads()
    assert ordered[0]["thread_id"] == t2["thread_id"]
    assert ordered[0]["pinned"] is True

    # Rename updates FTS5 title search
    store.rename_thread(t2["thread_id"], "Kubernetes Cluster Runbook")
    assert store.search_threads("Kubernetes")[0]["thread_id"] == t2["thread_id"]

    # Export Markdown & JSON
    md_exp = store.export_thread(t1["thread_id"], fmt="markdown")
    assert md_exp["format"] == "markdown"
    assert "report.md" in md_exp["content"]
    assert "homelab_metrics" in md_exp["content"]
    json_exp = store.export_thread(t1["thread_id"], fmt="json")
    assert json_exp["format"] == "json"
    assert t1["thread_id"] in json_exp["content"]

    # Delete cascades messages, attachments, and FTS5 rows
    assert store.delete_thread(t1["thread_id"]) is True
    assert store.get_thread(t1["thread_id"]) is None
    assert store.search_threads("rtx3050_nominal") == []


def test_desktop_api_thread_crud_search_and_chat_stream_persistence(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, ctx, headers = _make_client(tmp_path)

    # Create thread via API
    cr = client.post(
        "/api/threads",
        headers=headers,
        json={"title": "Initial Thread", "provider": "gemini", "model": "gemini-4-hydrogen"},
    )
    assert cr.status_code == 201
    tid = cr.json()["thread_id"]

    # Patch title & pinned
    up = client.patch(
        f"/api/threads/{tid}",
        headers=headers,
        json={"title": "Renamed Thread", "pinned": True},
    )
    assert up.status_code == 200
    assert up.json()["title"] == "Renamed Thread"
    assert up.json()["pinned"] is True

    # Stream chat into thread and verify persistence
    async def _fake_stream(
        *,
        provider: str,
        model: str,
        message: str,
        session_id: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "session", "session_id": session_id or tid}
        yield {"type": "tool_call", "call_id": "tc_1", "name": "calendar_list", "arguments": {}}
        yield {
            "type": "tool_result",
            "call_id": "tc_1",
            "name": "calendar_list",
            "result": {"summary": "standup_alpha"},
            "untrusted_data": True,
        }
        yield {"type": "text_delta", "text": "You have standup alpha."}
        yield {"type": "done", "provider": provider, "model": model, "session_id": session_id or tid}

    monkeypatch.setattr(ctx.router, "stream_chat", _fake_stream)
    chat_resp = client.post(
        "/api/chat/stream",
        headers=headers,
        json={
            "request_id": "req_thread_1",
            "provider": "gemini",
            "model": "gemini-4-hydrogen",
            "message": "What is on my schedule?",
            "session_id": tid,
        },
    )
    assert chat_resp.status_code == 200

    fetched = client.get(f"/api/threads/{tid}", headers=headers)
    assert fetched.status_code == 200
    data = fetched.json()
    assert data["message_count"] == 2
    assert data["messages"][0]["content"] == "What is on my schedule?"
    assert data["messages"][1]["content"] == "You have standup alpha."
    assert data["messages"][1]["tools"][0]["name"] == "calendar_list"

    # Search via API
    search = client.get("/api/threads?q=standup_alpha", headers=headers)
    assert search.status_code == 200
    assert search.json()["count"] == 1
    assert search.json()["threads"][0]["thread_id"] == tid

    # Export via API
    exp = client.get(f"/api/threads/{tid}/export?format=markdown", headers=headers)
    assert exp.status_code == 200
    assert "You have standup alpha." in exp.json()["content"]

    # Delete via API
    dl = client.delete(f"/api/threads/{tid}", headers=headers)
    assert dl.status_code == 200
    assert dl.json()["deleted"] is True
    assert client.get(f"/api/threads/{tid}", headers=headers).status_code == 404
