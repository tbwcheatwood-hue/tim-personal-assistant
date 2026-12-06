"""Unit & fault tests for Temu Borg read-only adapter and server/orchestrator wiring."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import httpx
import pytest

from bridge import server
from bridge.adapters.registry import AdapterRegistry, create_default_registry
from bridge.adapters.temu_borg import MAX_TEMU_MODELS, TemuBorgAdapter
from bridge.orchestrator.secrets import clear_runtime_secret, set_runtime_secret
from bridge.policy import BridgeConfig, PolicyViolationError, validate_temu_borg_url


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_validate_temu_borg_url_boundaries() -> None:
    assert validate_temu_borg_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert validate_temu_borg_url("http://localhost:8080") == "http://localhost:8080"
    assert validate_temu_borg_url("http://100.92.78.28:8080") == "http://100.92.78.28:8080"
    assert validate_temu_borg_url("https://borg.tailnet.ts.net:8443") == (
        "https://borg.tailnet.ts.net:8443"
    )

    for bad in (
        "https://8.8.8.8:8080",
        "http://169.254.169.254:8080",
        "http://user:pass@127.0.0.1:8080",
        "http://127.0.0.1:8080/v1",
        "http://127.0.0.1:8080#frag",
        "ftp://127.0.0.1:8080",
    ):
        with pytest.raises(PolicyViolationError):
            validate_temu_borg_url(bad)


@pytest.mark.asyncio
async def test_temu_borg_simulated_mode() -> None:
    cfg = BridgeConfig(mode="simulated")
    adapter = TemuBorgAdapter(cfg)

    health = await adapter.check_health()
    assert health["status"] == "healthy"
    assert health["simulated"] is True
    assert health["untrusted_data"] is True
    assert health["source"] == "simulated:temu-borg"

    ident = await adapter.get_node_identity()
    assert ident["status"] == "healthy"
    assert ident["simulated"] is True
    assert ident["untrusted_data"] is True

    models = await adapter.get_models()
    assert models["status"] == "healthy"
    assert models["simulated"] is True

    orch = await adapter.get_orchestrator_status()
    assert orch["status"] == "healthy"
    assert orch["simulated"] is True


@pytest.mark.asyncio
async def test_temu_borg_live_parsing_auth_and_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TEMU_BORG_API_KEY", raising=False)
    monkeypatch.setattr("bridge.orchestrator.secrets.keyring.get_password", lambda *_a, **_k: None)
    clear_runtime_secret("temu_borg_api_key")

    many_models = [f"model-{i}" for i in range(MAX_TEMU_MODELS + 15)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "service": "lm-swarm-gateway",
                    "state": "online",
                    "hostname": "lab-node",
                    "os": "linux",
                    "node_id": "node-abc",
                    "tailscale_ip": "100.92.78.28",
                    "inference_backend": {"status": "online", "url": "http://127.0.0.1:1234"},
                    "loaded_models": ["qwen3.5-9b", "Bearer sk-SecretTokenValue1234567890"],
                    "thermal": {"cpu_temperature_c": 45.5, "gpus": [{"index": 0, "temp": 33}]},
                    "vram": {"total_mb": 6144, "used_mb": 2048, "free_mb": 4096},
                    "mcp_tools": [{"name": "read_file"}, {"name": "list_dir"}],
                },
            )
        if request.url.path == "/api/node/identity":
            return httpx.Response(
                200,
                json={
                    "daemon_version": "0.1.0",
                    "arch": "x86_64",
                    "gpu_vendor": "nvidia",
                    "gpus": [{"index": 0}],
                    "models": many_models,
                    "loaded_models": ["qwen3.5-9b"],
                    "vram": {"total_mb": 6144},
                },
            )
        if request.url.path in {"/v1/models", "/orchestrator/status"}:
            auth = request.headers.get("authorization", "")
            if auth != "Bearer borg-valid-key":
                return httpx.Response(401, json={"error": "invalid API key"})
            if request.url.path == "/v1/models":
                return httpx.Response(
                    200, json={"data": [{"id": "qwen3.5-9b", "owned_by": "local"}]}
                )
            return httpx.Response(200, json={"active_tasks": 1, "agents": 2})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cfg = BridgeConfig(mode="live", temu_borg_base_url="http://127.0.0.1:8080")
    adapter = TemuBorgAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False
        ),
    )

    h = await adapter.check_health()
    assert h["status"] == "healthy"
    assert h["service"] == "lm-swarm-gateway"
    assert h["mcp_tool_count"] == 2
    assert h["untrusted_data"] is True
    assert "SecretTokenValue1234567890" not in json.dumps(h)
    assert "[REDACTED]" in json.dumps(h)

    ident = await adapter.get_node_identity()
    assert ident["status"] == "healthy"
    assert len(ident["models"]) == MAX_TEMU_MODELS
    assert ident["total_count"] == MAX_TEMU_MODELS + 15
    assert ident["truncated"] is True

    # Without API key -> honest unauthorized
    unauth_models = await adapter.get_models()
    assert unauth_models["status"] == "unauthorized"
    assert unauth_models["key_configured"] is False
    unauth_orch = await adapter.get_orchestrator_status()
    assert unauth_orch["status"] == "unauthorized"

    # With API key -> authenticated 200
    set_runtime_secret("temu_borg_api_key", "borg-valid-key")
    try:
        auth_models = await adapter.get_models()
        assert auth_models["status"] == "healthy"
        assert auth_models["count"] == 1
        assert auth_models["models"][0]["id"] == "qwen3.5-9b"

        auth_orch = await adapter.get_orchestrator_status()
        assert auth_orch["status"] == "healthy"
        assert auth_orch["orchestrator"]["active_tasks"] == 1
    finally:
        clear_runtime_secret("temu_borg_api_key")


@pytest.mark.asyncio
async def test_temu_borg_faults_and_removable_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dead_port = _unused_port()
    dead_cfg = BridgeConfig(
        mode="live",
        temu_borg_base_url=f"http://127.0.0.1:{dead_port}",
        timeout_seconds=0.5,
    )
    dead_res = await TemuBorgAdapter(dead_cfg).check_health()
    assert dead_res["status"] == "unreachable"
    assert dead_res["simulated"] is False

    # Timeout
    def _timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    t_adapter = TemuBorgAdapter(
        dead_cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_timeout_handler),
            follow_redirects=False,
            trust_env=False,
        ),
    )
    assert (await t_adapter.check_health())["status"] == "unreachable"

    # Redirect, malformed JSON, oversized body
    for resp in (
        httpx.Response(302, headers={"Location": "http://127.0.0.1:9999/"}),
        httpx.Response(200, text="not-json-at-all"),
        httpx.Response(200, content=b'{"x":"' + b"a" * 2048 + b'"}'),
    ):
        fault_cfg = BridgeConfig(mode="live", max_bytes=512)
        f_adapter = TemuBorgAdapter(
            fault_cfg,
            client_factory=lambda r=resp: httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req, resp_obj=r: resp_obj),
                follow_redirects=False,
                trust_env=False,
            ),
        )
        res = await f_adapter.check_health()
        assert res["status"] == "malformed"

    # Disabled / removed adapter returns rejected cleanly on MCP server
    monkeypatch.setenv("BRIDGE_MODE", "simulated")
    monkeypatch.setenv("BRIDGE_MEMORY_DB", str(tmp_path / "mem.db"))
    monkeypatch.setattr(server, "_REGISTRY", AdapterRegistry())
    rej = await server.temu_borg_status()
    assert rej["status"] == "rejected"
    assert rej["untrusted_data"] is True

    reg = create_default_registry(disabled={"temu-borg"})
    assert reg.has("temu-borg") is False
