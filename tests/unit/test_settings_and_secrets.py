"""Unit tests for validated non-secret SettingsStore, runtime secrets, and Desktop API routes."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.orchestrator.secrets import (
    clear_runtime_secret,
    get_gemini_api_key,
    get_temu_borg_api_key,
    set_runtime_secret,
)
from bridge.policy import BridgeConfig, PolicyViolationError
from bridge.settings_store import (
    SettingsStore,
    UserSettings,
    save_allowlist_services_and_nodes,
)


def _make_settings_client(
    tmp_path: Path,
) -> tuple[TestClient, DesktopBridgeContext, dict[str, str]]:
    cfg = BridgeConfig(
        mode="simulated",
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    token = "s" * 64
    store = SettingsStore(tmp_path / "cfg" / "settings.json")
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token, settings_store=store)
    app = create_desktop_app(ctx)
    client = TestClient(app, base_url="http://127.0.0.1:8766")
    return client, ctx, {"Authorization": f"Bearer {token}"}


def test_settings_store_0600_validation_and_secret_rejection(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "sub" / "settings.json")
    assert store.load() == UserSettings()

    saved = store.save(
        {
            "default_provider": "lm-studio",
            "temu_borg_base_url": "http://100.92.78.28:8080/",
            "approval_ttl_seconds": 180,
            "disabled_adapters": ["voice"],
            "require_tts_preview": False,
        }
    )
    assert saved.default_provider == "lm-studio"
    temu_default = store.save({"default_provider": "temu-borg"})
    assert temu_default.default_provider == "temu-borg"
    store.save({"default_provider": "lm-studio"})
    assert saved.temu_borg_base_url == "http://100.92.78.28:8080"
    assert saved.approval_ttl_seconds == 180
    assert saved.disabled_adapters == ["voice"]
    assert saved.require_tts_preview is False

    if os.name == "posix":
        mode = stat.S_IMODE(store.path.stat().st_mode)
        assert mode == 0o600

    with pytest.raises(PolicyViolationError):
        store.save({"temu_borg_base_url": "https://8.8.8.8:8080"})
    with pytest.raises(PolicyViolationError):
        store.save({"lm_studio_base_url": "http://127.0.0.1:1234/v1"})
    with pytest.raises(PolicyViolationError):
        store.save({"stt_hotkey": "Bearer sk-SecretTokenValue1234567890"})

    overlaid = store.apply_to_config(BridgeConfig(mode="simulated"))
    assert overlaid.temu_borg_base_url == "http://100.92.78.28:8080"
    assert overlaid.approval_ttl_seconds == 180


def test_runtime_secret_override_and_redacted_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("TEMU_BORG_API_KEY", raising=False)
    monkeypatch.setattr("bridge.orchestrator.secrets.keyring.get_password", lambda *a, **k: None)

    with pytest.raises(ValueError, match="Unsupported runtime secret"):
        set_runtime_secret("arbitrary_secret", "abc")

    client, ctx, headers = _make_settings_client(tmp_path)
    sample_val = "AIza" + "FakeSecretKey9876543210abcdef"  # noqa: S105
    try:
        r_set = client.post(
            "/api/settings/runtime-secret",
            headers=headers,
            json={"name": "gemini_api_key", "value": sample_val},
        )
        assert r_set.status_code == 200
        body = r_set.json()
        assert body["configured"] is True
        assert body["source"] == "runtime_keyring"
        assert sample_val not in json.dumps(body)

        key, src = get_gemini_api_key()
        assert key == sample_val and src == "runtime_keyring"

        r_test = client.post("/api/settings/test-gemini", headers=headers, json={})
        assert r_test.status_code == 200
        assert r_test.json()["ok"] is True
        assert r_test.json()["status"] == "simulated"

        r_clear = client.post(
            "/api/settings/runtime-secret",
            headers=headers,
            json={"name": "gemini_api_key", "value": None},
        )
        assert r_clear.status_code == 200
        assert r_clear.json()["configured"] is False

        if ctx.base_config.audit_log_path and ctx.base_config.audit_log_path.is_file():
            audit_text = ctx.base_config.audit_log_path.read_text(encoding="utf-8")
            assert sample_val not in audit_text
    finally:
        clear_runtime_secret("gemini_api_key")
        clear_runtime_secret("temu_borg_api_key")

    # Also verify temu_borg_api_key runtime helper
    set_runtime_secret("temu_borg_api_key", "borg-secret-xyz")
    try:
        tkey, tsrc = get_temu_borg_api_key()
        assert tkey == "borg-secret-xyz" and tsrc == "runtime_keyring"
    finally:
        clear_runtime_secret("temu_borg_api_key")


def test_desktop_api_settings_allowlist_and_voice_devices(tmp_path: Path) -> None:
    client, ctx, headers = _make_settings_client(tmp_path)

    # Pre-seed an allowlist with a SHA-pinned maintenance script
    allow_path = ctx.resolved_allowlist_path()
    allow_path.parent.mkdir(parents=True, exist_ok=True)
    allow_path.write_text(
        json.dumps(
            {
                "services": {},
                "nodes": {},
                "maintenance_scripts": {
                    "pinned": {
                        "path": "/usr/local/bin/check.sh",
                        "sha256": "a" * 64,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # UI cannot modify maintenance_scripts
    bad_save = client.post(
        "/api/settings/allowlist",
        headers=headers,
        json={"services": {}, "nodes": {}, "maintenance_scripts": {"evil": {}}},
    )
    assert bad_save.status_code == 400

    ok_save = client.post(
        "/api/settings/allowlist",
        headers=headers,
        json={
            "services": {
                "temu": {
                    "kind": "http_loopback",
                    "health_url": "http://127.0.0.1:8080/health",
                    "allow_restart": False,
                }
            },
            "nodes": {
                "nas": {"kind": "http_health", "health_url": "http://192.168.1.20:8080/health"}
            },
        },
    )
    assert ok_save.status_code == 200
    assert ok_save.json()["maintenance_scripts_count"] == 1
    persisted = json.loads(allow_path.read_text(encoding="utf-8"))
    assert "pinned" in persisted["maintenance_scripts"]

    # Disable homelab adapter dynamically via /api/settings
    assert ctx.registry.has("homelab") is True
    upd = client.post(
        "/api/settings",
        headers=headers,
        json={"disabled_adapters": ["homelab"], "theme": "dark-slate"},
    )
    assert upd.status_code == 200
    assert upd.json()["settings"]["theme"] == "dark-slate"
    assert ctx.registry.has("homelab") is False

    # Re-enable
    upd2 = client.post("/api/settings", headers=headers, json={"disabled_adapters": []})
    assert upd2.status_code == 200
    assert ctx.registry.has("homelab") is True

    # Voice devices endpoint
    with patch(
        "bridge.desktop_api.list_input_devices",
        return_value=[{"id": "0", "name": "USB Mic", "channels": 1, "is_default": True}],
    ):
        devs = client.get("/api/voice/devices", headers=headers)
        assert devs.status_code == 200
        assert devs.json()["devices"][0]["name"] == "USB Mic"

    # Direct helper rejects invalid URL in allowlist
    with pytest.raises(PolicyViolationError):
        save_allowlist_services_and_nodes(
            allow_path,
            {"nodes": {"bad": {"kind": "http_health", "health_url": "https://8.8.8.8/h"}}},
        )
