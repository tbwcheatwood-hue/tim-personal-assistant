"""Unit tests for approval-gated homelab restart and maintenance script actions."""

from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path

import pytest

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.policy import BridgeConfig, PolicyViolationError


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_homelab_restart_service_approval_and_denials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "homelab.json"
    cfg_path.write_text(
        json.dumps(
            {
                "services": {
                    "locked-svc": {
                        "kind": "systemd",
                        "unit_name": "locked.service",
                        "systemd_scope": "user",
                        "allow_restart": False,
                    },
                    "restartable-svc": {
                        "kind": "systemd",
                        "unit_name": "demo.service",
                        "systemd_scope": "user",
                        "allow_restart": True,
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    executed_calls: list[list[str]] = []

    def fake_runner(argv: list[str], timeout: float) -> tuple[int, str, str]:
        executed_calls.append(argv)
        return 0, "restarted ok", ""

    monkeypatch.setattr("bridge.actions.shutil.which", lambda name: f"/usr/bin/{name}")

    # Default config denies execution
    ro_cfg = BridgeConfig(mode="live", homelab_config_path=cfg_path)
    ro_ctrl = ControlledActionController(
        tmp_path / "actions.db", config=ro_cfg, command_runner=fake_runner
    )
    with pytest.raises(PolicyViolationError, match="not approved for restart"):
        ro_ctrl.preview(
            action_name="homelab_restart_service",
            args={"service_name": "locked-svc"},
            actor_id="tim",
        )

    prev = ro_ctrl.preview(
        action_name="homelab_restart_service",
        args={"service_name": "restartable-svc"},
        actor_id="tim",
    )
    assert prev["args"]["unit_name"] == "demo.service"
    apr = ro_ctrl.approve(prev["approval_id"], approved_by="operator")
    with pytest.raises(ActionDeniedError, match="read-only mode"):
        ro_ctrl.execute(
            approval_id=prev["approval_id"],
            token=apr["token"],
            action_name="homelab_restart_service",
            args=prev["args"],
            actor_id="tim",
            idempotency_key="idem-ro-1",
        )
    assert executed_calls == []

    # Unlocked config executes once with exact fixed argv
    rw_cfg = BridgeConfig(
        mode="live",
        read_only_mode=False,
        actions_enabled=True,
        kill_switch=False,
        homelab_config_path=cfg_path,
    )
    rw_ctrl = ControlledActionController(
        tmp_path / "actions.db",
        config=rw_cfg,
        hmac_secret=ro_ctrl._secret,
        command_runner=fake_runner,
    )
    res = rw_ctrl.execute(
        approval_id=prev["approval_id"],
        token=apr["token"],
        action_name="homelab_restart_service",
        args=prev["args"],
        actor_id="tim",
        idempotency_key="idem-restart-1",
    )
    assert res["executed"] is True
    assert res["exit_code"] == 0
    assert executed_calls == [["/usr/bin/systemctl", "--user", "restart", "--", "demo.service"]]


def test_homelab_maintenance_script_sha256_toctou_and_execution(tmp_path: Path) -> None:
    script = tmp_path / "check_disk.py"
    script.write_text(
        "#!/usr/bin/env python3\nimport sys\nprint('disk_ok', sys.argv[1:])\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    digest = _sha256(script)

    cfg_path = tmp_path / "homelab.json"
    cfg_path.write_text(
        json.dumps(
            {
                "maintenance_scripts": {
                    "disk-check": {
                        "path": str(script),
                        "sha256": digest,
                        "description": "Harmless disk check",
                        "timeout_seconds": 5.0,
                        "args": ["--summary"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    cfg = BridgeConfig(
        mode="live",
        read_only_mode=False,
        actions_enabled=True,
        kill_switch=False,
        homelab_config_path=cfg_path,
    )
    ctrl = ControlledActionController(tmp_path / "actions.db", config=cfg)

    prev = ctrl.preview(
        action_name="homelab_run_maintenance_script",
        args={"script_id": "disk-check"},
        actor_id="tim",
    )
    apr = ctrl.approve(prev["approval_id"], approved_by="operator")

    # Tamper with script after approval -> SHA-256 TOCTOU check must deny execution
    script.write_text("#!/usr/bin/env python3\nprint('TAMPERED')\n", encoding="utf-8")
    with pytest.raises(ActionDeniedError, match="SHA-256 mismatch"):
        ctrl.execute(
            approval_id=prev["approval_id"],
            token=apr["token"],
            action_name="homelab_run_maintenance_script",
            args=prev["args"],
            actor_id="tim",
            idempotency_key="idem-tamper-script",
        )
    assert ctrl.execution_count() == 0

    # Restore original bytes -> execution succeeds cleanly
    script.write_text(
        "#!/usr/bin/env python3\nimport sys\nprint('disk_ok', sys.argv[1:])\n",
        encoding="utf-8",
    )
    res = ctrl.execute(
        approval_id=prev["approval_id"],
        token=apr["token"],
        action_name="homelab_run_maintenance_script",
        args=prev["args"],
        actor_id="tim",
        idempotency_key="idem-ok-script",
    )
    assert res["executed"] is True
    assert res["exit_code"] == 0
    assert "disk_ok ['--summary']" in res["stdout"]
