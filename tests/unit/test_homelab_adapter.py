"""Unit and fault-injection tests for the read-only homelab adapter."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from bridge.adapters.homelab import HomelabAdapter, load_homelab_allowlist
from bridge.adapters.registry import create_default_registry
from bridge.dashboard import collect_dashboard_status
from bridge.policy import BridgeConfig, PolicyViolationError, validate_homelab_health_url


def _write_allowlist(tmp_path: Path, data: dict[str, object]) -> Path:
    cfg_path = tmp_path / "homelab_allowlist.json"
    cfg_path.write_text(json.dumps(data), encoding="utf-8")
    return cfg_path


def test_validate_homelab_health_url_boundaries() -> None:
    assert validate_homelab_health_url("http://127.0.0.1:8080/health") == (
        "http://127.0.0.1:8080/health"
    )
    assert validate_homelab_health_url("http://192.168.1.50:9090/status") == (
        "http://192.168.1.50:9090/status"
    )
    assert validate_homelab_health_url("http://100.80.12.5:8000/ping") == (
        "http://100.80.12.5:8000/ping"
    )
    assert validate_homelab_health_url("https://nas.tailnet.ts.net/health") == (
        "https://nas.tailnet.ts.net/health"
    )

    for bad in (
        "https://example.com/health",
        "http://8.8.8.8/health",
        "http://169.254.169.254/latest/meta-data",
        "http://0.0.0.0:8080/health",
        "ftp://192.168.1.10/status",
        "http://user:pass@192.168.1.10/status",
        "http://192.168.1.10/status?token=abc",
    ):
        with pytest.raises(PolicyViolationError):
            validate_homelab_health_url(bad)


def test_load_homelab_allowlist_defaults_empty_and_rejects_bad_schema(tmp_path: Path) -> None:
    empty = load_homelab_allowlist(None)
    assert empty.services == {}
    assert empty.nodes == {}
    assert empty.maintenance_scripts == {}

    with pytest.raises(PolicyViolationError, match="not found"):
        load_homelab_allowlist(tmp_path / "missing.json")

    bad_file = _write_allowlist(
        tmp_path,
        {
            "nodes": {
                "public-node": {"kind": "http_health", "health_url": "https://example.com/health"}
            }
        },
    )
    with pytest.raises(PolicyViolationError, match="Invalid homelab allowlist"):
        load_homelab_allowlist(bad_file)


@pytest.mark.asyncio
async def test_homelab_simulated_mode_and_unlisted_rejections(tmp_path: Path) -> None:
    allow_path = _write_allowlist(
        tmp_path,
        {
            "services": {
                "local-api": {
                    "kind": "http_loopback",
                    "health_url": "http://127.0.0.1:9999/health",
                }
            },
            "nodes": {"nas": {"kind": "tailscale", "tailscale_name": "my-nas"}},
        },
    )
    cfg = BridgeConfig(mode="simulated", homelab_config_path=allow_path)
    adapter = HomelabAdapter(cfg)

    health = await adapter.check_health()
    assert health["status"] == "healthy"
    assert health["simulated"] is True

    metrics = await adapter.get_host_metrics()
    assert metrics["simulated"] is True
    assert metrics["untrusted_data"] is True

    svc = await adapter.get_service_status("local-api")
    assert svc["status"] == "healthy"
    assert svc["simulated"] is True

    node = await adapter.get_node_status("nas")
    assert node["status"] == "healthy"
    assert node["simulated"] is True

    bad_svc = await adapter.get_service_status("unlisted-svc")
    assert bad_svc["status"] == "rejected"

    bad_node = await adapter.get_node_status("192.168.1.99")
    assert bad_node["status"] == "rejected"


@pytest.mark.asyncio
async def test_homelab_live_metrics_with_mocked_gpu_and_missing_gpu(tmp_path: Path) -> None:
    cfg = BridgeConfig(mode="live", audit_log_path=tmp_path / "audit.jsonl")
    adapter = HomelabAdapter(cfg)

    with (
        patch("bridge.adapters.homelab.psutil.cpu_percent", return_value=22.5),
        patch(
            "bridge.adapters.homelab.psutil.virtual_memory",
            return_value=SimpleNamespace(
                total=16_000_000_000, used=8_000_000_000, available=8_000_000_000, percent=50.0
            ),
        ),
        patch(
            "bridge.adapters.homelab.psutil.disk_usage",
            return_value=SimpleNamespace(
                total=100_000_000_000, used=40_000_000_000, free=60_000_000_000, percent=40.0
            ),
        ),
        patch("bridge.adapters.homelab.shutil.which", return_value="/usr/bin/nvidia-smi"),
        patch(
            "bridge.adapters.homelab._exec_bounded",
            return_value=(0, "NVIDIA GeForce RTX 3050, 15, 1024, 6144, 49\n", ""),
        ),
    ):
        res = await adapter.get_host_metrics()
        assert res["status"] == "healthy"
        assert res["simulated"] is False
        assert res["untrusted_data"] is True
        assert res["gpu_status"] == "available"
        assert res["gpus"][0]["name"] == "NVIDIA GeForce RTX 3050"
        assert res["gpus"][0]["memory_total_mib"] == 6144

    with patch("bridge.adapters.homelab.shutil.which", return_value=None):
        res_no_gpu = await adapter.get_host_metrics()
        assert res_no_gpu["status"] == "healthy"
        assert res_no_gpu["gpu_status"] == "unavailable"
        assert res_no_gpu["gpus"] == []


@pytest.mark.asyncio
async def test_homelab_service_and_node_live_faults_and_concurrency(tmp_path: Path) -> None:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/ok":
                body = b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/bad-json":
                body = b"not-json"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "http://example.com")
                self.end_headers()
            else:
                self.send_response(401)
                self.end_headers()

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        allow_path = _write_allowlist(
            tmp_path,
            {
                "services": {
                    "ok-svc": {
                        "kind": "http_loopback",
                        "health_url": f"http://127.0.0.1:{port}/ok",
                    },
                    "bad-svc": {
                        "kind": "http_loopback",
                        "health_url": f"http://127.0.0.1:{port}/bad-json",
                    },
                    "redir-svc": {
                        "kind": "http_loopback",
                        "health_url": f"http://127.0.0.1:{port}/redirect",
                    },
                    "user-unit": {
                        "kind": "systemd",
                        "unit_name": "pipewire.service",
                        "systemd_scope": "user",
                    },
                },
                "nodes": {
                    "lan-ok": {
                        "kind": "http_health",
                        "health_url": f"http://127.0.0.1:{port}/ok",
                    },
                    "nas": {"kind": "tailscale", "tailscale_name": "homelab-nas"},
                },
            },
        )
        cfg = BridgeConfig(
            mode="live",
            homelab_config_path=allow_path,
            audit_log_path=tmp_path / "audit.jsonl",
        )
        adapter = HomelabAdapter(cfg)

        results = await asyncio.gather(
            adapter.get_service_status("ok-svc"),
            adapter.get_service_status("bad-svc"),
            adapter.get_service_status("redir-svc"),
            adapter.get_node_status("lan-ok"),
        )
        assert results[0]["status"] == "healthy"
        assert results[1]["status"] == "malformed"
        assert results[2]["status"] == "malformed"
        assert results[3]["status"] == "healthy"
        assert results[3]["online"] is True

        # Tailscale JSON filters out non-allowlisted peers
        ts_payload = {
            "Self": {"HostName": "workstation", "DNSName": "workstation.ts.net.", "Online": True},
            "Peer": {
                "p1": {
                    "HostName": "homelab-nas",
                    "DNSName": "homelab-nas.tail123.ts.net.",
                    "OS": "linux",
                    "Online": True,
                    "TailscaleIPs": ["100.64.0.10"],
                },
                "p2": {
                    "HostName": "secret-other-host",
                    "DNSName": "secret-other.tail123.ts.net.",
                    "Online": True,
                    "TailscaleIPs": ["100.64.0.99"],
                },
            },
        }
        with (
            patch("bridge.adapters.homelab.shutil.which", return_value="/usr/bin/tailscale"),
            patch(
                "bridge.adapters.homelab._exec_bounded",
                return_value=(0, json.dumps(ts_payload), ""),
            ),
        ):
            nas = await adapter.get_node_status("nas")
        assert nas["status"] == "healthy"
        assert nas["peer"]["host_name"] == "homelab-nas"
        assert "secret-other-host" not in json.dumps(nas)

        with (
            patch("bridge.adapters.homelab.shutil.which", return_value="/usr/bin/systemctl"),
            patch("bridge.adapters.homelab._exec_bounded", return_value=(0, "active\n", "")),
        ):
            unit = await adapter.get_service_status("user-unit")
        assert unit["status"] == "healthy"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_homelab_adapter_independently_removable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIDGE_DISABLED_ADAPTERS", "homelab")
    reg = create_default_registry()
    assert not reg.has("homelab")
    assert reg.has("lm-studio")
    dash = await collect_dashboard_status(BridgeConfig(mode="simulated"), registry=reg)
    assert all(a["service_id"] != "homelab" for a in dash["adapters"])
    assert all(not p["tool"].startswith("homelab_") for p in dash["tool_permissions"])
