"""Unit tests for approval-gated local calendar and task mutation actions."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.adapters.calendar_tasks import CalendarTasksStore
from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.policy import BridgeConfig


def test_calendar_task_and_event_actions_lifecycle_and_gates(tmp_path: Path) -> None:
    cal_db = tmp_path / "cal.db"
    ro_cfg = BridgeConfig(mode="live", calendar_db_path=cal_db)
    ro_ctrl = ControlledActionController(tmp_path / "actions.db", config=ro_cfg)

    # Preview task creation succeeds with zero side effects
    p_create = ro_ctrl.preview(
        action_name="calendar_task_create",
        args={"title": "Buy UPS battery", "priority": "high", "tags": ["homelab"]},
        actor_id="assistant",
    )
    assert p_create["side_effects"] is False
    assert CalendarTasksStore(cal_db).counts()["open_tasks"] == 0

    apr_create = ro_ctrl.approve(p_create["approval_id"], approved_by="tim")
    with pytest.raises(ActionDeniedError, match="read-only mode"):
        ro_ctrl.execute(
            approval_id=p_create["approval_id"],
            token=apr_create["token"],
            action_name="calendar_task_create",
            args=p_create["args"],
            actor_id="assistant",
            idempotency_key="idem-cal-ro",
        )
    assert CalendarTasksStore(cal_db).counts()["open_tasks"] == 0

    # Unlock actions -> execute task create, update, complete
    rw_cfg = BridgeConfig(
        mode="live",
        read_only_mode=False,
        actions_enabled=True,
        kill_switch=False,
        calendar_db_path=cal_db,
    )
    ctrl = ControlledActionController(
        tmp_path / "actions.db", config=rw_cfg, hmac_secret=ro_ctrl._secret
    )
    created = ctrl.execute(
        approval_id=p_create["approval_id"],
        token=apr_create["token"],
        action_name="calendar_task_create",
        args=p_create["args"],
        actor_id="assistant",
        idempotency_key="idem-cal-create",
    )
    task_id = created["task"]["task_id"]
    assert created["task"]["title"] == "Buy UPS battery"

    p_upd = ctrl.preview(
        action_name="calendar_task_update",
        args={"task_id": task_id, "notes": "1500VA model", "priority": "medium"},
        actor_id="assistant",
    )
    assert p_upd["args"]["current_title"] == "Buy UPS battery"
    a_upd = ctrl.approve(p_upd["approval_id"], approved_by="tim")
    updated = ctrl.execute(
        approval_id=p_upd["approval_id"],
        token=a_upd["token"],
        action_name="calendar_task_update",
        args=p_upd["args"],
        actor_id="assistant",
        idempotency_key="idem-cal-upd",
    )
    assert updated["task"]["notes"] == "1500VA model"

    p_comp = ctrl.preview(
        action_name="calendar_task_complete",
        args={"task_id": task_id},
        actor_id="assistant",
    )
    a_comp = ctrl.approve(p_comp["approval_id"], approved_by="tim")
    completed = ctrl.execute(
        approval_id=p_comp["approval_id"],
        token=a_comp["token"],
        action_name="calendar_task_complete",
        args=p_comp["args"],
        actor_id="assistant",
        idempotency_key="idem-cal-comp",
    )
    assert completed["task"]["status"] == "completed"

    # Event create, update, delete + idempotent replay after delete
    p_ec = ctrl.preview(
        action_name="calendar_event_create",
        args={
            "title": "Backup Test",
            "start_at": "2026-12-06T10:00:00Z",
            "end_at": "2026-12-06T11:00:00Z",
            "location": "Lab",
        },
        actor_id="assistant",
    )
    a_ec = ctrl.approve(p_ec["approval_id"], approved_by="tim")
    ec_res = ctrl.execute(
        approval_id=p_ec["approval_id"],
        token=a_ec["token"],
        action_name="calendar_event_create",
        args=p_ec["args"],
        actor_id="assistant",
        idempotency_key="idem-evt-create",
    )
    event_id = ec_res["event"]["event_id"]

    p_eu = ctrl.preview(
        action_name="calendar_event_update",
        args={"event_id": event_id, "location": "Server Closet"},
        actor_id="assistant",
    )
    a_eu = ctrl.approve(p_eu["approval_id"], approved_by="tim")
    eu_res = ctrl.execute(
        approval_id=p_eu["approval_id"],
        token=a_eu["token"],
        action_name="calendar_event_update",
        args=p_eu["args"],
        actor_id="assistant",
        idempotency_key="idem-evt-upd",
    )
    assert eu_res["event"]["location"] == "Server Closet"

    p_ed = ctrl.preview(
        action_name="calendar_event_delete",
        args={"event_id": event_id},
        actor_id="assistant",
    )
    assert p_ed["args"]["title"] == "Backup Test"
    a_ed = ctrl.approve(p_ed["approval_id"], approved_by="tim")
    ed_res = ctrl.execute(
        approval_id=p_ed["approval_id"],
        token=a_ed["token"],
        action_name="calendar_event_delete",
        args=p_ed["args"],
        actor_id="assistant",
        idempotency_key="idem-evt-del",
    )
    assert ed_res["deleted"]["event_id"] == event_id
    assert CalendarTasksStore(cal_db).get_event(event_id) is None

    # Idempotent replay after delete must return cached result cleanly
    replay = ctrl.execute(
        approval_id=p_ed["approval_id"],
        token=a_ed["token"],
        action_name="calendar_event_delete",
        args=p_ed["args"],
        actor_id="assistant",
        idempotency_key="idem-evt-del",
    )
    assert replay["idempotent_replay"] is True


def test_desktop_api_end_to_end_calendar_task_approval(tmp_path: Path) -> None:
    cfg = BridgeConfig(
        mode="live",
        memory_db_path=tmp_path / "mem.db",
        calendar_db_path=tmp_path / "cal.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    token = "b" * 64
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token)
    client = TestClient(create_desktop_app(ctx), base_url="http://127.0.0.1:8766")
    headers = {"Authorization": f"Bearer {token}"}

    prev = ctx.actions.preview(
        action_name="calendar_task_create",
        args={"title": "Desktop queued task", "priority": "high"},
        actor_id="assistant",
    )
    client.post(
        "/api/safety",
        headers=headers,
        json={"read_only_mode": False, "actions_enabled": True, "actor": "tim"},
    )
    exec_resp = client.post(
        f"/api/actions/{prev['approval_id']}/approve-execute",
        headers=headers,
        json={"approved_by": "tim"},
    )
    assert exec_resp.status_code == 200
    assert exec_resp.json()["task"]["title"] == "Desktop queued task"
    assert len(CalendarTasksStore(tmp_path / "cal.db").list_tasks(query="Desktop queued")) == 1
