"""Unit tests for Smart Model Router and SQLite Usage/Cost Telemetry."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from bridge.actions import ControlledActionController
from bridge.adapters.registry import AdapterEntry, AdapterRegistry
from bridge.memory import MemoryService
from bridge.orchestrator.router import OrchestratorRouter
from bridge.orchestrator.secrets import set_runtime_secret
from bridge.policy import BridgeConfig, RuntimeSafetyState
from bridge.settings_store import UserSettings
from bridge.telemetry_usage import UsageTelemetryStore, compute_estimated_cost


class _HealthyTemuAdapter:
    service_id = "temu-borg"

    def __init__(self, _config: BridgeConfig) -> None:
        pass

    async def check_health(self) -> dict[str, Any]:
        return {"status": "healthy", "loaded_models": ["local-borg-7b"]}

    async def get_models(self) -> dict[str, Any]:
        return {"status": "healthy", "models": [{"id": "local-borg-7b", "loaded": True}]}


class _OfflineLmAdapter:
    service_id = "lm-studio"

    def __init__(self, _config: BridgeConfig) -> None:
        pass

    async def check_health(self) -> dict[str, Any]:
        return {"status": "unavailable", "error": "offline"}

    async def get_model_inventory(self) -> dict[str, Any]:
        return {"status": "unavailable", "loaded_models": [], "available_models": []}


class _FakeGemini:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        self.calls.append(str(kwargs.get("model", "")))
        yield {"type": "text_delta", "text": "Cloud answer"}
        yield {
            "type": "done",
            "interaction_id": "int_123",
            "usage": {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500},
        }


class _FailingLocalStreamer:
    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "error", "error": "Temu Borg connection refused"}


class _WorkingLocalStreamer:
    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "text_delta", "text": "Local reply from node"}
        yield {"type": "done", "messages": []}


def test_usage_telemetry_store_and_cost_math(tmp_path: Path) -> None:
    store = UsageTelemetryStore(tmp_path / "telemetry_usage.db")
    local_cost = compute_estimated_cost(
        provider="temu-borg",
        prompt_tokens=10000,
        completion_tokens=2000,
    )
    assert local_cost == 0.0

    cloud_cost = compute_estimated_cost(
        provider="gemini",
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        gemini_input_cost_per_1m=0.5,
        gemini_output_cost_per_1m=1.5,
    )
    assert cloud_cost == 2.0

    store.record_turn(
        session_id="s1",
        provider="temu-borg",
        model="local-borg-7b",
        routing_mode="auto_smart",
        routing_reason="auto_smart_short_local",
        prompt_tokens=120,
        completion_tokens=80,
        total_tokens=200,
        usage_estimated=True,
        tokens_per_sec=42.5,
        first_token_latency_ms=110.0,
        total_latency_ms=800.0,
        estimated_cost_usd=0.0,
        status="ok",
    )
    store.record_turn(
        session_id="s1",
        provider="gemini",
        model="gemini-2.5-flash",
        routing_mode="auto_smart",
        routing_reason="auto_smart_cloud_fallback",
        prompt_tokens=1000,
        completion_tokens=500,
        total_tokens=1500,
        usage_estimated=False,
        tokens_per_sec=75.0,
        first_token_latency_ms=240.0,
        total_latency_ms=1200.0,
        estimated_cost_usd=0.000875,
        status="fallback",
    )
    summary = store.summary()
    assert summary["total_turns"] == 2
    assert summary["total_tokens"] == 1700
    assert summary["estimated_gemini_spend_usd"] == 0.000875
    assert len(summary["by_provider"]) == 2
    assert len(summary["latency_trend"]) == 2


def test_smart_router_auto_fallback_and_local_strict(tmp_path: Path) -> None:
    set_runtime_secret("gemini_api_key", "AIzaFakeRouterKey1234567890")
    cfg = BridgeConfig(mode="live", memory_db_path=tmp_path / "mem.db")
    safety = RuntimeSafetyState(cfg)

    reg = AdapterRegistry()
    reg.register(
        AdapterEntry(
            service_id="temu-borg",
            factory=_HealthyTemuAdapter,
            tool_names=(),
            metadata={"service_id": "temu-borg", "read_only": True},
        )
    )
    reg.register(
        AdapterEntry(
            service_id="lm-studio",
            factory=_OfflineLmAdapter,
            tool_names=(),
            metadata={"service_id": "lm-studio", "read_only": True},
        )
    )

    usage_store = UsageTelemetryStore(tmp_path / "usage.db")
    fake_gemini = _FakeGemini()

    async def scenario() -> None:
        settings = UserSettings(
            routing_mode="auto_smart",
            routing_fallback_chain=["temu-borg", "lm-studio", "gemini"],
            gemini_input_cost_per_1m=1.0,
            gemini_output_cost_per_1m=2.0,
        )
        router = OrchestratorRouter(
            base_config=cfg,
            safety_state=safety,
            registry=reg,
            memory=MemoryService(tmp_path / "mem.db"),
            actions=ControlledActionController(tmp_path / "actions.db", config=cfg),
            telemetry_usage=usage_store,
            settings_getter=lambda: settings,
            gemini_provider=fake_gemini,  # type: ignore[arg-type]
            lm_studio_provider=_WorkingLocalStreamer(),  # type: ignore[arg-type]
            temu_borg_provider=_FailingLocalStreamer(),  # type: ignore[arg-type]
        )

        # 1. Auto-smart picks local node for short query, then falls back cleanly to Gemini when temu-borg errors
        events: list[dict[str, Any]] = []
        async for ev in router.stream_chat(
            provider="gemini",
            model="gemini-2.5-flash",
            message="What is the GPU status?",
            routing_mode="auto_smart",
        ):
            events.append(ev)

        done_ev = next(e for e in events if e.get("type") == "done")
        assert done_ev["provider"] == "gemini"
        assert done_ev["routing_mode"] == "auto_smart"
        assert done_ev["routing_reason"] == "auto_smart_cloud_fallback"
        assert done_ev["usage"]["total_tokens"] == 1500
        assert any(e.get("type") == "warning" and "falling back" in e["warning"] for e in events)

        # 2. Local-Only Strict Mode blocks Gemini completely when local nodes cannot stream
        gemini_calls_before = len(fake_gemini.calls)
        strict_events: list[dict[str, Any]] = []
        async for ev in router.stream_chat(
            provider="gemini",
            model="gemini-2.5-flash",
            message="Summarize privately",
            routing_mode="local_only_strict",
        ):
            strict_events.append(ev)
        assert len(fake_gemini.calls) == gemini_calls_before
        assert any(e.get("type") == "error" for e in strict_events)

        # 3. Auto-smart selects Gemini immediately for heavy PDF/image attachment
        img_rec = SimpleNamespace(category="image", size_bytes=512)
        route = await router.resolve_route(
            requested_provider="temu-borg",
            requested_model="local-borg-7b",
            message="Inspect screenshot",
            attachments=[img_rec],
            routing_mode="auto_smart",
        )
        assert route["candidates"][0]["provider"] == "gemini"
        assert route["candidates"][0]["reason"] == "auto_smart_complex_multimodal"

        # 4. Invalid vault_namespace emits explicit warning rather than failing silently
        bad_ns_events: list[dict[str, Any]] = []
        async for ev in router.stream_chat(
            provider="gemini",
            model="gemini-2.5-flash",
            message="Check status",
            routing_mode="auto_smart",
            vault_namespace="../../etc",
        ):
            bad_ns_events.append(ev)
        assert any(e.get("type") == "warning" and "namespace" in e["warning"].lower() for e in bad_ns_events)
        assert any(e.get("type") == "done" for e in bad_ns_events)

    try:
        asyncio.run(scenario())
    finally:
        set_runtime_secret("gemini_api_key", None)
