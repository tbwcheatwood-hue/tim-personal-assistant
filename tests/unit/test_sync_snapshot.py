"""Unit tests for Argon2id + AES-256-GCM encrypted snapshots and Tailscale Peer Sync."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from bridge.conversations import ConversationStore
from bridge.memory import MemoryService
from bridge.orchestrator.secrets import set_runtime_secret
from bridge.policy import (
    PolicyViolationError,
    validate_tailscale_bind_host,
    validate_tailscale_peer_url,
)
from bridge.settings_store import SettingsStore, UserSettings
from bridge.sync.peer_sync import PeerSyncManager, build_peer_auth_headers
from bridge.sync.snapshot import (
    SNAPSHOT_MAGIC,
    export_encrypted_snapshot,
    restore_encrypted_snapshot,
)


def _seed_sample_state(data_dir: Path, settings_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    settings_dir.mkdir(parents=True, exist_ok=True)

    mem = MemoryService(data_dir / "memory.db")
    mem.propose(
        namespace="homelab",
        operation="create",
        key="gpu_node",
        value="rtx-4090-box",
        source="operator",
        reason="initial",
    )

    conv = ConversationStore(data_dir / "conversations.db")
    conv.create_thread(thread_id="t_snap", title="Snapshot Thread")
    conv.append_message(
        thread_id="t_snap",
        message_id="m_snap_1",
        role="user",
        content="Remember this backup",
    )

    store = SettingsStore(settings_dir / "settings.json")
    store.save({"routing_mode": "auto_smart", "peer_sync_node_name": "workstation-1"})

    # Plant secret files that MUST NEVER be included in any snapshot
    (settings_dir / "secrets.json").write_text(
        json.dumps({"gemini_api_key": "AIzaSecretMustNeverExport987654321"}),
        encoding="utf-8",
    )
    (settings_dir / ".env").write_text("GEMINI_API_KEY=AIzaEnvSecretNeverExport\n", encoding="utf-8")


def test_encrypted_snapshot_roundtrip_excludes_secrets(tmp_path: Path) -> None:
    src_data = tmp_path / "src_data"
    src_settings = tmp_path / "src_settings"
    _seed_sample_state(src_data, src_settings)

    out_archive = tmp_path / "backup.timsnap"
    export_res = export_encrypted_snapshot(
        data_dir=src_data,
        settings_dir=src_settings,
        output_path=out_archive,
        passphrase="correct horse battery staple",
    )
    assert out_archive.is_file()
    raw = out_archive.read_bytes()
    assert raw.startswith(SNAPSHOT_MAGIC)
    assert b"AIzaSecretMustNeverExport" not in raw
    assert b"secrets.json" not in raw
    assert export_res["secrets_excluded"] is True
    assert export_res["file_count"] >= 3

    # Wrong passphrase fails decryption
    dst_data = tmp_path / "dst_data"
    dst_settings = tmp_path / "dst_settings"
    with pytest.raises(PolicyViolationError, match="Invalid passphrase"):
        restore_encrypted_snapshot(
            archive_path=out_archive,
            passphrase="wrong passphrase",
            data_dir=dst_data,
            settings_dir=dst_settings,
        )

    # Corrupt byte triggers AES-GCM tag rejection
    tampered = bytearray(raw)
    tampered[-10] ^= 0xFF
    bad_archive = tmp_path / "tampered.timsnap"
    bad_archive.write_bytes(bytes(tampered))
    with pytest.raises(PolicyViolationError):
        restore_encrypted_snapshot(
            archive_path=bad_archive,
            passphrase="correct horse battery staple",
            data_dir=dst_data,
            settings_dir=dst_settings,
        )

    # Valid passphrase restores data + settings while keeping secrets excluded
    res = restore_encrypted_snapshot(
        archive_path=out_archive,
        passphrase="correct horse battery staple",
        data_dir=dst_data,
        settings_dir=dst_settings,
    )
    assert res["restored"] is True
    assert not (dst_settings / "secrets.json").exists()
    assert not (dst_settings / ".env").exists()

    restored_conv = ConversationStore(dst_data / "conversations.db")
    assert restored_conv.get_thread("t_snap")["title"] == "Snapshot Thread"
    restored_settings = SettingsStore(dst_settings / "settings.json").load()
    assert restored_settings.routing_mode == "auto_smart"


def test_encrypted_snapshot_atomic_rollback_on_failure(tmp_path: Path) -> None:
    src_data = tmp_path / "src_data"
    src_settings = tmp_path / "src_settings"
    _seed_sample_state(src_data, src_settings)
    archive = tmp_path / "good.timsnap"
    export_encrypted_snapshot(
        data_dir=src_data,
        settings_dir=src_settings,
        output_path=archive,
        passphrase="strong_passphrase_1",
    )

    live_data = tmp_path / "live_data"
    live_settings = tmp_path / "live_settings"
    live_data.mkdir()
    live_settings.mkdir()
    SettingsStore(live_settings / "settings.json").save({"peer_sync_node_name": "ORIGINAL_NODE"})
    live_mem = live_data / "memory.db"
    conn = sqlite3.connect(str(live_mem))
    conn.execute("CREATE TABLE sentinel (val TEXT)")
    conn.execute("INSERT INTO sentinel VALUES ('ORIGINAL_DB')")
    conn.commit()
    conn.close()

    call_count = 0

    def flaky_swap(_staged: Path, dst: Path) -> None:
        nonlocal call_count
        call_count += 1
        if call_count >= 2:
            raise OSError("Simulated disk write failure mid-restore")

    with pytest.raises(PolicyViolationError, match="rolled back"):
        restore_encrypted_snapshot(
            archive_path=archive,
            passphrase="strong_passphrase_1",
            data_dir=live_data,
            settings_dir=live_settings,
            swap_hook=flaky_swap,
        )

    # Confirm original DB and settings survived intact
    assert SettingsStore(live_settings / "settings.json").load().peer_sync_node_name == "ORIGINAL_NODE"
    verify_conn = sqlite3.connect(str(live_mem))
    row = verify_conn.execute("SELECT val FROM sentinel").fetchone()
    verify_conn.close()
    assert row == ("ORIGINAL_DB",)


def test_tailscale_peer_sync_network_policy_and_roundtrip(tmp_path: Path) -> None:
    with pytest.raises(PolicyViolationError):
        validate_tailscale_bind_host("0.0.0.0")
    with pytest.raises(PolicyViolationError):
        validate_tailscale_bind_host("8.8.8.8")
    with pytest.raises(PolicyViolationError):
        validate_tailscale_peer_url("https://evil.example.com:8770")

    assert validate_tailscale_bind_host("100.64.12.5") == "100.64.12.5"
    assert validate_tailscale_peer_url("http://100.100.10.2:8770") == "http://100.100.10.2:8770"

    node_a_data = tmp_path / "a_data"
    node_a_cfg = tmp_path / "a_cfg"
    _seed_sample_state(node_a_data, node_a_cfg)

    node_b_data = tmp_path / "b_data"
    node_b_cfg = tmp_path / "b_cfg"
    node_b_data.mkdir()
    node_b_cfg.mkdir()

    set_runtime_secret("peer_sync_token", "tailscale_preshared_secret_987654321")
    set_runtime_secret("peer_sync_passphrase", "peer_sync_pass_123")
    settings_a = UserSettings(
        peer_sync_enabled=True,
        peer_sync_bind_host="100.64.0.1",
        peer_sync_target_url="http://100.64.0.2:8770",
    )
    settings_b = UserSettings(
        peer_sync_enabled=True,
        peer_sync_bind_host="100.64.0.2",
        peer_sync_target_url="http://100.64.0.1:8770",
    )
    mgr_b = PeerSyncManager(
        data_dir=node_b_data,
        settings_dir=node_b_cfg,
        settings_getter=lambda: settings_b,
    )
    app_b = mgr_b.create_asgi_app()
    transport_b = httpx.ASGITransport(app=app_b)
    mgr_a = PeerSyncManager(
        data_dir=node_a_data,
        settings_dir=node_a_cfg,
        settings_getter=lambda: settings_a,
        http_client_factory=lambda: httpx.AsyncClient(
            transport=transport_b, base_url="http://100.64.0.2:8770"
        ),
    )

    try:
        # Unauthorized incoming token is rejected
        with TestClient(app_b) as client:
            r = client.post(
                "/api/sync/peer/receive",
                content=b"bad",
                headers={"X-Tim-Peer-Token": "wrong-token"},
            )
            assert r.status_code == 403

        res = asyncio.run(mgr_a.push_to_peer(passphrase="peer_sync_pass_123"))
        assert res["pushed"] is True
        assert ConversationStore(node_b_data / "conversations.db").get_thread("t_snap") is not None

        blocked = UserSettings(
            peer_sync_enabled=True,
            peer_sync_bind_host="100.64.0.1",
            peer_sync_target_url="http://100.64.0.2:8770",
            peer_sync_allowed_peers=["100.64.9.9"],
        )
        blocked_mgr = PeerSyncManager(
            data_dir=node_a_data,
            settings_dir=node_a_cfg,
            settings_getter=lambda: blocked,
        )
        with pytest.raises(PolicyViolationError, match="allowlist"):
            asyncio.run(blocked_mgr.push_to_peer(passphrase="peer_sync_pass_123"))

        token = "tailscale_preshared_secret_987654321"
        replay_body = b"not-a-snapshot"
        replay_headers = build_peer_auth_headers(
            token, "POST", "/api/sync/peer/receive", replay_body
        )
        with TestClient(app_b) as client:
            first = client.post(
                "/api/sync/peer/receive", content=replay_body, headers=replay_headers
            )
            assert first.status_code == 400
            second = client.post(
                "/api/sync/peer/receive", content=replay_body, headers=replay_headers
            )
            assert second.status_code == 400
            assert "nonce" in second.text.lower()

        local_db = node_b_data / "conversations.db"
        original = local_db.read_bytes()
        local_db.write_bytes(original + b" ")
        future = time.time() + 120
        os.utime(local_db, (future, future))
        with pytest.raises(PolicyViolationError, match="conflicts with newer local"):
            asyncio.run(mgr_a.push_to_peer(passphrase="peer_sync_pass_123"))
        assert local_db.read_bytes() == original + b" "

        # Non-private client IP on ASGI scope is rejected
        async def _send_with_public_ip() -> dict[str, Any]:
            captured: list[dict[str, Any]] = []
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/api/sync/peer/export-stream",
                "raw_path": b"/api/sync/peer/export-stream",
                "query_string": b"",
                "headers": [
                    (b"x-tim-peer-token", b"tailscale_preshared_secret_987654321"),
                    (b"content-type", b"application/json"),
                ],
                "client": ("8.8.8.8", 12345),
                "server": ("100.64.0.2", 8770),
            }
            sent_body = False

            async def receive() -> dict[str, Any]:
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": b"{}", "more_body": False}
                return {"type": "http.disconnect"}

            async def send(msg: dict[str, Any]) -> None:
                captured.append(msg)

            await app_b(scope, receive, send)
            return captured[0]

        pub_resp = asyncio.run(_send_with_public_ip())
        assert pub_resp["status"] == 403

        # Oversized _export_stream payload (> 4096 bytes) is rejected with 413
        with TestClient(app_b) as client:
            big_body = b'{"passphrase":"' + b"x" * 5000 + b'"}'
            big_resp = client.post(
                "/api/sync/peer/export-stream",
                content=big_body,
                headers={"X-Tim-Peer-Token": "tailscale_preshared_secret_987654321"},
            )
            assert big_resp.status_code == 413
    finally:
        set_runtime_secret("peer_sync_token", None)
        set_runtime_secret("peer_sync_passphrase", None)


def test_snapshot_rejects_traversal_and_secret_material(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    cfg_dir = tmp_path / "cfg"
    _seed_sample_state(data_dir, cfg_dir)

    with pytest.raises(PolicyViolationError, match="traversal"):
        export_encrypted_snapshot(
            data_dir=data_dir,
            settings_dir=cfg_dir,
            output_path=tmp_path / "sub" / ".." / "out.timsnap",
            passphrase="strong_passphrase_1",
        )

    # Secret-like material in a config file blocks snapshot export
    (cfg_dir / "settings.json").write_text(
        '{"notes": "AIzaSyFakeLeakedKey12345678901234567"}',
        encoding="utf-8",
    )
    with pytest.raises(PolicyViolationError, match="secret-like material"):
        export_encrypted_snapshot(
            data_dir=data_dir,
            settings_dir=cfg_dir,
            output_path=tmp_path / "blocked.timsnap",
            passphrase="strong_passphrase_1",
        )
