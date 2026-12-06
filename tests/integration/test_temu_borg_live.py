"""Live integration test for Temu Borg read-only tools against http://127.0.0.1:8080."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from bridge import server
from bridge.adapters.registry import create_default_registry
from bridge.orchestrator.secrets import clear_runtime_secret


@pytest.mark.asyncio
async def test_temu_borg_live_gateway_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify read-only Temu Borg MCP tools against local http://127.0.0.1:8080 when running."""
    try:
        resp = httpx.get("http://127.0.0.1:8080/health", timeout=1.5, trust_env=False)
        resp.raise_for_status()
        direct = resp.json()
    except (httpx.HTTPError, OSError):
        pytest.skip("Temu Borg daemon not running on http://127.0.0.1:8080")

    monkeypatch.setenv("BRIDGE_MODE", "live")
    monkeypatch.setenv("BRIDGE_MEMORY_DB", str(tmp_path / "mem.db"))
    monkeypatch.setenv("BRIDGE_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TEMU_BORG_ENDPOINT", "http://127.0.0.1:8080")
    monkeypatch.delenv("TEMU_BORG_API_KEY", raising=False)
    clear_runtime_secret("temu_borg_api_key")
    monkeypatch.setattr(server, "_REGISTRY", create_default_registry())

    st = await server.temu_borg_status()
    assert st["status"] == "healthy"
    assert st["simulated"] is False
    assert st["untrusted_data"] is True
    assert st["service"] == direct["service"]
    assert st["hostname"] == direct["hostname"]

    ident = await server.temu_borg_node_identity()
    assert ident["status"] == "healthy"
    assert ident["untrusted_data"] is True
    assert isinstance(ident["models"], list)

    models = await server.temu_borg_models()
    assert models["untrusted_data"] is True
    assert models["status"] in {"healthy", "unauthorized"}
