"""Unit tests for offline SQLite CalendarTasksStore, CalendarTasksAdapter, and read-only sync."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from bridge.adapters.calendar_tasks import (
    CalendarTasksAdapter,
    CalendarTasksStore,
    parse_ical_events,
    sync_readonly,
)
from bridge.adapters.registry import create_default_registry
from bridge.dashboard import collect_dashboard_status
from bridge.policy import BridgeConfig, PolicyViolationError, validate_calendar_sync_url


def test_store_crud_like_escaping_secret_rejection_and_backup_restore(tmp_path: Path) -> None:
    db_path = tmp_path / "cal #1.db"
    store = CalendarTasksStore(db_path)
    assert store.schema_version() == 1

    with pytest.raises(PolicyViolationError, match="Secret-like"):
        store.create_task(title="Store sk-SecretTokenValue1234567890")

    t1 = store.create_task(
        title="100% verify backups",
        notes="Check sqlite WAL",
        priority="high",
        due_at="2026-12-05T18:00:00Z",
        tags=["ops", "backup"],
    )
    store.create_task(title="Unrelated task", priority="low")

    pct_hits = store.list_tasks(query="100%")
    assert len(pct_hits) == 1
    assert pct_hits[0]["task_id"] == t1["task_id"]
    assert pct_hits[0]["untrusted_data"] is True

    e1 = store.create_event(
        title="Lab Maintenance",
        start_at="2026-12-05T14:00:00Z",
        end_at="2026-12-05T15:00:00Z",
        location="Server Rack",
    )
    assert e1["source"] == "local"

    briefing = store.daily_briefing("2026-12-05")
    assert briefing["summary"]["event_count"] == 1
    assert briefing["summary"]["due_today_count"] == 1
    assert len(briefing["high_priority_tasks"]) == 1
    assert briefing["untrusted_data"] is True

    # Backup and restore validation
    bak_path = tmp_path / "cal.bak"
    store.backup_database(bak_path)

    bad_db = tmp_path / "bad.db"
    sqlite3.connect(str(bad_db)).close()
    with pytest.raises(PolicyViolationError, match="missing required"):
        store.restore_database(bad_db)

    store.complete_task(t1["task_id"])
    assert len(store.list_tasks(status="open")) == 1
    store.restore_database(bak_path)
    assert len(store.list_tasks(status="open")) == 2


@pytest.mark.asyncio
async def test_calendar_adapter_simulated_offline_concurrency_and_removability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sim_cfg = BridgeConfig(mode="simulated", calendar_db_path=tmp_path / "sim.db")
    sim_adapter = CalendarTasksAdapter(sim_cfg)
    assert (await sim_adapter.check_health())["simulated"] is True
    assert (await sim_adapter.list_upcoming_events())["simulated"] is True
    assert (await sim_adapter.search_tasks())["simulated"] is True
    assert (await sim_adapter.daily_briefing())["simulated"] is True

    live_db = tmp_path / "live.db"
    store = CalendarTasksStore(live_db)
    store.create_task(title="Review Phase 3", priority="high", due_at="2026-12-05T22:00:00Z")
    store.create_event(
        title="Team Sync",
        start_at="2026-12-05T20:00:00Z",
        end_at="2026-12-05T21:00:00Z",
    )
    live_cfg = BridgeConfig(
        mode="live",
        calendar_db_path=live_db,
        audit_log_path=tmp_path / "audit.jsonl",
    )
    live_adapter = CalendarTasksAdapter(live_cfg)
    h, t, b = await asyncio.gather(
        live_adapter.check_health(),
        live_adapter.search_tasks(query="Phase 3"),
        live_adapter.daily_briefing(date="2026-12-05"),
    )
    assert h["status"] == "healthy"
    assert h["open_tasks"] == 1
    assert t["count"] == 1
    assert b["summary"]["event_count"] == 1

    monkeypatch.setenv("BRIDGE_DISABLED_ADAPTERS", "calendar-tasks")
    reg = create_default_registry()
    assert not reg.has("calendar-tasks")
    dash = await collect_dashboard_status(BridgeConfig(mode="simulated"), registry=reg)
    assert all(a["service_id"] != "calendar-tasks" for a in dash["adapters"])


@pytest.mark.asyncio
async def test_optional_readonly_sync_disabled_google_and_caldav_ics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = CalendarTasksStore(tmp_path / "sync.db")

    # Disabled by default -> zero network calls
    disabled_cfg = BridgeConfig(mode="live", calendar_db_path=tmp_path / "sync.db")
    assert (await sync_readonly(disabled_cfg, store))["status"] == "disabled"

    with pytest.raises(PolicyViolationError):
        validate_calendar_sync_url("http://example.com/cal.ics")
    assert validate_calendar_sync_url("http://127.0.0.1:9000/cal.ics").startswith("http://")

    # Mocked Google Calendar JSON sync (200, 401, 302, malformed JSON)
    monkeypatch.setenv("GOOGLE_CALENDAR_ACCESS_TOKEN", "fake-google-token")
    google_cfg = BridgeConfig(
        mode="live",
        calendar_db_path=tmp_path / "sync.db",
        calendar_sync_enabled=True,
        calendar_sync_provider="google",
        calendar_sync_url="http://127.0.0.1:9000/events",
    )

    def gcal_ok(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "g1",
                        "summary": "Doctor Visit",
                        "location": "Clinic",
                        "start": {"dateTime": "2026-12-06T15:00:00Z"},
                        "end": {"dateTime": "2026-12-06T16:00:00Z"},
                    }
                ]
            },
        )

    res_ok = await sync_readonly(
        google_cfg,
        store,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(gcal_ok), follow_redirects=False, trust_env=False
        ),
    )
    assert res_ok == {"status": "healthy", "provider": "google", "synced_count": 1, "error": None}
    events = store.list_events(include_synced=True)
    assert len(events) == 1
    assert events[0]["source"] == "synced:google"
    assert events[0]["read_only"] is True

    res_unauth = await sync_readonly(
        google_cfg,
        store,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(401)),
            follow_redirects=False,
            trust_env=False,
        ),
    )
    assert res_unauth["status"] == "unauthorized"

    res_redir = await sync_readonly(
        google_cfg,
        store,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(302, headers={"Location": "https://evil.example"})
            ),
            follow_redirects=False,
            trust_env=False,
        ),
    )
    assert res_redir["status"] == "malformed"

    # CalDAV / ICS parser + sync
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:ics-1\r\n"
        "SUMMARY:Homelab Backup\r\n"
        " Window\r\n"
        "LOCATION:Rack\r\n"
        "DTSTART:20261207T020000Z\r\n"
        "DTEND:20261207T030000Z\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    parsed = parse_ical_events(ics)
    assert len(parsed) == 1
    assert parsed[0]["title"] == "Homelab BackupWindow"

    caldav_cfg = BridgeConfig(
        mode="live",
        calendar_db_path=tmp_path / "sync.db",
        calendar_sync_enabled=True,
        calendar_sync_provider="caldav",
        calendar_sync_url="http://127.0.0.1:9000/cal.ics",
    )
    res_caldav = await sync_readonly(
        caldav_cfg,
        store,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=ics)),
            follow_redirects=False,
            trust_env=False,
        ),
    )
    assert res_caldav["status"] == "healthy"
    assert res_caldav["synced_count"] == 1
    assert json.loads(json.dumps(store.list_events()))[1]["read_only"] is True


def test_update_task_preserves_and_clears_due_at(tmp_path: Path) -> None:
    """Regression test for AUD-P4-10: omitted due_at preserves value; due_at=None clears it."""
    store = CalendarTasksStore(tmp_path / "cal.db")
    created = store.create_task(
        title="Preserve due date",
        due_at="2026-12-10T10:00:00Z",
    )
    assert created["due_at"] is not None

    kept = store.update_task(created["task_id"], title="Renamed task")
    assert kept["title"] == "Renamed task"
    assert kept["due_at"] == created["due_at"]

    cleared = store.update_task(created["task_id"], due_at=None)
    assert cleared["due_at"] is None
