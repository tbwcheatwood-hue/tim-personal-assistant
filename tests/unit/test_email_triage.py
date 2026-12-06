"""Unit tests for Email Triage Adapter (disabled by default, read-only + Drafts-only actions)."""

from __future__ import annotations

import asyncio
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.actions.email import EMAIL_ACTIONS
from bridge.adapters.email_triage import EmailTriageAdapter
from bridge.orchestrator.secrets import set_runtime_secret
from bridge.policy import BridgeConfig, PolicyViolationError
from bridge.settings_store import UserSettings


class _FakeImapClient:
    def __init__(self, _host: str, _port: int, _use_ssl: bool) -> None:
        self.appends: list[tuple[str, str, bytes]] = []
        self.fetch_specs: list[str] = []
        self.logged_in = False

    def login(self, user: str, pwd: str) -> tuple[str, list[bytes]]:
        self.logged_in = True
        return ("OK", [b"logged in"])

    def select(self, mailbox: str, readonly: bool = True) -> tuple[str, list[bytes]]:
        return ("OK", [b"1"])

    def search(self, _charset: str | None, _criteria: str) -> tuple[str, list[bytes]]:
        return ("OK", [b"1"])

    def fetch(self, _uid: bytes, spec: str) -> tuple[str, list[Any]]:
        self.fetch_specs.append(spec)
        msg = EmailMessage()
        msg["Subject"] = "URGENT: Server disk check"
        msg["From"] = "Alerts <alerts@example.com>"
        msg["Message-ID"] = "<msg-1@example.com>"
        msg["Date"] = "Sun, 6 Dec 2026 09:00:00 +0000"
        msg.set_content(
            "<html><body><p>Disk usage 92%. Key AIzaFakeEmailSecret12345678901234</p></body></html>",
            subtype="html",
        )
        return ("OK", [(b"1 (BODY[] {200})", msg.as_bytes())])

    def append(
        self, mailbox: str, flags: str, _date_time: Any, message: bytes
    ) -> tuple[str, list[bytes]]:
        self.appends.append((mailbox, flags, message))
        return ("OK", [b"appended"])

    def logout(self) -> tuple[str, list[bytes]]:
        return ("BYE", [])


class _FakeGmailResp:
    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeGmailHttpClient:
    def __init__(
        self,
        recorded_posts: list[tuple[str, Any]],
        recorded_gets: list[tuple[str, Any]] | None = None,
    ) -> None:
        self.recorded_posts = recorded_posts
        self.recorded_gets = recorded_gets if recorded_gets is not None else []

    async def __aenter__(self) -> _FakeGmailHttpClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def get(self, url: str, params: Any = None, headers: Any = None) -> _FakeGmailResp:
        self.recorded_gets.append((url, params))
        if url.endswith("/profile"):
            return _FakeGmailResp({"emailAddress": "tim@example.com", "messagesTotal": 42})
        if url.endswith("/messages"):
            return _FakeGmailResp({"messages": [{"id": "m1"}]})
        if url.endswith("/messages/m1"):
            return _FakeGmailResp(
                {
                    "id": "m1",
                    "threadId": "t1",
                    "snippet": "Review budget asap",
                    "payload": {
                        "headers": [
                            {"name": "Subject", "value": "Urgent Budget"},
                            {"name": "From", "value": "boss@example.com"},
                        ]
                    },
                }
            )
        if url.endswith("/threads/t1"):
            return _FakeGmailResp(
                {
                    "id": "t1",
                    "messages": [
                        {
                            "id": "m1",
                            "snippet": "Review budget asap",
                            "payload": {
                                "headers": [
                                    {"name": "Subject", "value": "Urgent Budget"},
                                    {"name": "From", "value": "boss@example.com"},
                                ]
                            },
                        }
                    ],
                }
            )
        return _FakeGmailResp({}, status_code=404)

    async def post(self, url: str, json: Any = None, headers: Any = None) -> _FakeGmailResp:
        self.recorded_posts.append((url, json))
        return _FakeGmailResp({"id": "draft_99"}, status_code=201)


def test_email_triage_disabled_by_default_and_no_send_path(tmp_path: Path) -> None:
    assert EMAIL_ACTIONS == frozenset({"email_create_draft"})
    assert not hasattr(EmailTriageAdapter, "send_message")

    default_settings = UserSettings()
    assert default_settings.email_triage_enabled is False

    adapter = EmailTriageAdapter(
        BridgeConfig(mode="live", memory_db_path=tmp_path / "mem.db"),
        settings_getter=lambda: default_settings,
    )
    res = asyncio.run(adapter.triage_summary())
    assert res["status"] == "disabled"
    assert res["enabled"] is False
    assert res["untrusted_data"] is True


def test_email_triage_imap_and_draft_approval_workflow(tmp_path: Path) -> None:
    set_runtime_secret("email_imap_password", "imap_app_pw_secret")
    imap_instances: list[_FakeImapClient] = []

    def imap_factory(host: str, port: int, ssl: bool) -> _FakeImapClient:
        cli = _FakeImapClient(host, port, ssl)
        imap_instances.append(cli)
        return cli

    settings = UserSettings(
        email_triage_enabled=True,
        email_triage_provider="imap",
        email_imap_host="imap.example.com",
        email_imap_port=993,
        email_imap_username="tim@example.com",
    )
    cfg = BridgeConfig(
        mode="live",
        memory_db_path=tmp_path / "mem.db",
        actions_enabled=True,
        read_only_mode=False,
    )
    adapter = EmailTriageAdapter(
        cfg,
        settings_getter=lambda: settings,
        imap_factory=imap_factory,
    )
    try:
        health = asyncio.run(adapter.check_health())
        assert health["status"] == "healthy"
        summary = asyncio.run(adapter.triage_summary(limit=5))
        assert summary["status"] == "healthy"
        assert summary["unread_count"] == 1
        assert summary["high_priority_count"] == 1
        assert summary["items"][0]["untrusted_data"] is True
        assert "AIzaFakeEmailSecret" not in summary["items"][0]["snippet"]
        assert "<html>" not in summary["items"][0]["snippet"]
        assert imap_instances[-1].fetch_specs
        assert "BODY.PEEK[]" not in imap_instances[-1].fetch_specs[0]
        assert "BODY.PEEK[TEXT]<0.8192>" in imap_instances[-1].fetch_specs[0]

        actions = ControlledActionController(
            tmp_path / "actions.db",
            config=cfg,
            email_draft_runner=lambda a: asyncio.run(adapter.create_draft(**a)),
        )
        # Unknown send argument must be rejected
        with pytest.raises(PolicyViolationError):
            actions.preview(
                action_name="email_create_draft",
                args={"to": "a@example.com", "subject": "Hi", "body": "Body", "send": True},
                actor_id="assistant",
            )

        prev = actions.preview(
            action_name="email_create_draft",
            args={
                "to": "alerts@example.com",
                "subject": "Re: Server disk check",
                "body": "Investigating disk usage now.",
            },
            actor_id="assistant",
        )
        approved = actions.approve(prev["approval_id"], approved_by="operator")
        res = actions.execute(
            approval_id=prev["approval_id"],
            action_name="email_create_draft",
            args=prev["args"],
            actor_id="assistant",
            token=approved["token"],
            idempotency_key="draft_1",
        )
        assert res["draft_only"] is True
        assert res["sent"] is False
        assert imap_instances[-1].appends[0][0] == "Drafts"

        # Read-only mode denies draft creation
        actions.update_config(
            BridgeConfig(mode="live", memory_db_path=tmp_path / "mem.db", actions_enabled=True, read_only_mode=True)
        )
        with pytest.raises(ActionDeniedError):
            actions.execute(
                approval_id=prev["approval_id"],
                action_name="email_create_draft",
                args=prev["args"],
                actor_id="assistant",
                token=approved["token"],
                idempotency_key="draft_ro",
            )
    finally:
        set_runtime_secret("email_imap_password", None)


def test_email_triage_gmail_draft_endpoint_only(tmp_path: Path) -> None:
    set_runtime_secret("email_gmail_oauth_token", "ya29.fake_gmail_token_xyz")
    posts: list[tuple[str, Any]] = []
    gets: list[tuple[str, Any]] = []
    settings = UserSettings(
        email_triage_enabled=True,
        email_triage_provider="gmail",
        email_gmail_address="tim@example.com",
    )
    adapter = EmailTriageAdapter(
        BridgeConfig(mode="live", memory_db_path=tmp_path / "mem.db"),
        settings_getter=lambda: settings,
        http_client_factory=lambda: _FakeGmailHttpClient(posts, gets),  # type: ignore[arg-type]
    )
    try:
        summary = asyncio.run(adapter.triage_summary())
        assert summary["unread_count"] == 1
        assert summary["items"][0]["subject"] == "Urgent Budget"

        thread = asyncio.run(adapter.get_thread("t1"))
        assert thread["status"] == "healthy"
        thread_gets = [p for u, p in gets if u.endswith("/threads/t1")]
        assert thread_gets and thread_gets[0].get("format") == "metadata"

        draft = asyncio.run(
            adapter.create_draft(
                to="boss@example.com",
                subject="Re: Urgent Budget",
                body="Draft reply for review.",
            )
        )
        assert draft["draft_only"] is True
        assert draft["sent"] is False
        assert posts and posts[0][0].endswith("/drafts")
        assert "/send" not in posts[0][0]
    finally:
        set_runtime_secret("email_gmail_oauth_token", None)
