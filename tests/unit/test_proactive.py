"""Unit tests for Phase 3A view backends and Phase 5A/5B proactive monitor & briefing."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from bridge.adapters.calendar_tasks import CalendarTasksStore
from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.policy import BridgeConfig
from bridge.proactive import is_quiet_hours
from bridge.settings_store import SettingsStore, UserSettings


def _make_ctx(
    tmp_path: Path, *, mode: str = "live", disabled: list[str] | None = None
) -> tuple[TestClient, DesktopBridgeContext, dict[str, str]]:
    settings_path = tmp_path / "settings.json"
    store = SettingsStore(settings_path)
    if disabled:
        store.save({"disabled_adapters": disabled})
    cfg = BridgeConfig(
        mode=mode,
        memory_db_path=tmp_path / "memory.db",
        calendar_db_path=tmp_path / "calendar.db",
        audit_log_path=tmp_path / "audit.jsonl",
        homelab_config_path=tmp_path / "allowlist.json",
    )
    token = "p" * 40
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token, settings_store=store)
    app = create_desktop_app(ctx)
    headers = {"Host": "127.0.0.1:8766", "Authorization": f"Bearer {token}"}
    return TestClient(app), ctx, headers


def test_quiet_hours_and_settings_validation() -> None:
    s = UserSettings(
        alert_quiet_hours_enabled=True,
        alert_quiet_start="22:00",
        alert_quiet_end="07:00",
    )
    assert is_quiet_hours(datetime(2026, 12, 6, 23, 30), s) is True
    assert is_quiet_hours(datetime(2026, 12, 6, 6, 59), s) is True
    assert is_quiet_hours(datetime(2026, 12, 6, 12, 0), s) is False

    daytime = UserSettings(
        alert_quiet_hours_enabled=True,
        alert_quiet_start="13:00",
        alert_quiet_end="15:00",
    )
    assert is_quiet_hours(datetime(2026, 12, 6, 14, 0), daytime) is True
    assert is_quiet_hours(datetime(2026, 12, 6, 16, 0), daytime) is False

    with pytest.raises(ValueError):
        UserSettings(daily_briefing_time="25:99")


def test_view_overviews_and_approval_gated_proposals(tmp_path: Path) -> None:
    client, ctx, headers = _make_ctx(tmp_path, mode="simulated")

    # Seed approved memory fact
    prop = ctx.memory.propose(
        namespace="homelab",
        operation="create",
        key="gpu_node",
        value="rtx3050",
        source="operator",
    )
    ctx.memory.approve_proposal(prop["proposal_id"], decided_by="tim")

    # List memory records via API
    recs = client.get("/api/memory/records?namespace=homelab&q=rtx", headers=headers)
    assert recs.status_code == 200
    assert recs.json()["count"] == 1
    assert "homelab" in recs.json()["namespaces"]
    rid = recs.json()["records"][0]["id"]

    # Propose edit via UI endpoint (remains pending; does not mutate memory_records)
    edit_prop = client.post(
        "/api/memory/propose",
        headers=headers,
        json={
            "namespace": "homelab",
            "operation": "update",
            "record_id": rid,
            "key": "gpu_node",
            "value": "2x rtx3050",
            "reason": "Upgraded workstation",
        },
    )
    assert edit_prop.status_code == 200
    assert edit_prop.json()["status"] == "pending"
    assert ctx.memory.get("homelab", rid)["record"]["value"] == "rtx3050"

    # Calendar & homelab overviews (read-only)
    cal_ov = client.get("/api/calendar/overview?days=7&status=all&priority=all", headers=headers)
    assert cal_ov.status_code == 200
    assert cal_ov.json()["status"] == "healthy"

    hl_ov = client.get("/api/homelab/overview", headers=headers)
    assert hl_ov.status_code == 200
    assert hl_ov.json()["read_only"] is True
    assert hl_ov.json()["homelab"]["metrics"]["cpu"]["percent"] == 12.5

    # Action preview endpoint queues pending approval without executing
    act_prev = client.post(
        "/api/actions/preview",
        headers=headers,
        json={
            "action_name": "calendar_task_create",
            "args": {"title": "Verify backup", "priority": "high"},
        },
    )
    assert act_prev.status_code == 200
    assert act_prev.json()["status"] == "pending"
    assert act_prev.json()["side_effects"] is False
    assert ctx.actions.execution_count() == 0

    # Kill-switch blocks proposals & previews
    client.post("/api/safety", headers=headers, json={"kill_switch": True})
    assert (
        client.post(
            "/api/memory/propose",
            headers=headers,
            json={"namespace": "homelab", "operation": "create", "key": "k", "value": "v"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/actions/preview",
            headers=headers,
            json={"action_name": "bounded_text_preview", "args": {"text": "hi"}},
        ).status_code
        == 403
    )


@pytest.mark.asyncio
async def test_proactive_alerts_cooldown_quiet_hours_and_briefing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, ctx, headers = _make_ctx(tmp_path, mode="live")

    # Seed calendar event starting in 10 min & overdue task
    cal_store = CalendarTasksStore(ctx.effective_config().resolved_calendar_db_path())
    now = datetime.now(UTC).replace(microsecond=0)
    cal_store.create_event(
        title="Kernel Maintenance Window",
        start_at=(now + timedelta(minutes=10)).isoformat(),
        end_at=(now + timedelta(minutes=40)).isoformat(),
        location="Lab Rack",
    )
    cal_store.create_task(
        title="Rotate TLS Cert",
        priority="high",
        due_at=(now - timedelta(hours=1)).isoformat(),
    )

    # Seed allowlist with an unreachable node
    allow_path = ctx.resolved_allowlist_path()
    allow_path.write_text(
        json.dumps(
            {
                "services": {},
                "nodes": {
                    "nas-offline": {
                        "kind": "http_health",
                        "health_url": "http://192.168.1.254:19999/health",
                    }
                },
                "maintenance_scripts": {},
            }
        ),
        encoding="utf-8",
    )

    class _FakeHomelab:
        async def get_host_metrics(self) -> dict[str, Any]:
            return {
                "status": "healthy",
                "cpu": {"percent": 42.0},
                "memory": {"percent": 55.0},
                "disk": {"mount": "/", "percent": 94.0},
                "temperatures": [{"sensor": "k10temp:Tctl", "current_c": 91.5}],
                "gpus": [{"name": "RTX 3050", "temperature_c": 88.0}],
            }

        async def get_node_status(self, node_id: str) -> dict[str, Any]:
            return {"status": "unavailable", "node_id": node_id, "error": "Connection refused"}

    class _FakeBorg:
        async def check_health(self) -> dict[str, Any]:
            return {"status": "unavailable", "error": "Offline"}

    ctx.apply_settings(
        {
            "alerts_enabled": True,
            "alert_cooldown_minutes": 30,
            "daily_briefing_enabled": True,
            "daily_briefing_time": "00:00",
        }
    )

    orig_create = ctx.registry.create_adapter

    def _patched_create(service_id: str, cfg: BridgeConfig) -> Any:
        if service_id == "homelab":
            return _FakeHomelab()
        if service_id == "temu-borg":
            return _FakeBorg()
        return orig_create(service_id, cfg)

    monkeypatch.setattr(ctx.registry, "create_adapter", _patched_create)

    # First sweep triggers alerts + daily briefing
    res1 = await ctx.proactive.evaluate_alerts(ctx, now=now)
    assert res1["read_only"] is True
    keys = {a["key"] for a in res1["triggered"]}
    assert "homelab:cpu_temp" in keys
    assert "homelab:gpu_temp:0" in keys
    assert "homelab:disk_full" in keys
    assert "homelab:node:nas-offline" in keys
    assert any(k.startswith("calendar:event:") for k in keys)
    assert any(k.startswith("calendar:task:") for k in keys)
    assert res1["briefing_due"] is True

    # Immediate second sweep is deduplicated by cooldown and daily briefing already fired today
    res2 = await ctx.proactive.evaluate_alerts(ctx, now=now + timedelta(minutes=5))
    assert res2["triggered"] == []
    assert res2["briefing_due"] is False
    assert len(res2["active_alerts"]) >= 6

    # Briefings endpoint returns strictly read-only summary + speech text
    brief_resp = client.get("/api/briefing", headers=headers)
    assert brief_resp.status_code == 200
    brief_data = brief_resp.json()
    assert brief_data["read_only"] is True
    assert "Daily briefing" in brief_data["speech_text"]
    assert brief_data["summary"]["temu_borg_status"] == "unavailable"

    # Alerts API endpoint works cleanly
    alerts_resp = client.get("/api/alerts/check?force=1", headers=headers)
    assert alerts_resp.status_code == 200
    assert alerts_resp.json()["read_only"] is True
