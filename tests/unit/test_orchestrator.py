"""Unit tests for Gemini API and LM Studio orchestrator providers and tool safety."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from bridge.actions import ControlledActionController
from bridge.adapters.registry import create_default_registry
from bridge.memory import MemoryService
from bridge.orchestrator.gemini_provider import GeminiProvider
from bridge.orchestrator.lm_studio_provider import LMStudioProvider
from bridge.orchestrator.router import OrchestratorRouter
from bridge.orchestrator.temu_borg_provider import TemuBorgProvider
from bridge.orchestrator.tools import ALLOWED_LLM_TOOLS, BridgeToolExecutor
from bridge.policy import BridgeConfig, RuntimeSafetyState
from bridge.version import get_version


def _make_executor(tmp_path: Path, *, mode: str = "simulated") -> tuple[
    BridgeToolExecutor, MemoryService, ControlledActionController, RuntimeSafetyState
]:
    cfg = BridgeConfig(
        mode=mode,
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    safety = RuntimeSafetyState(cfg)
    registry = create_default_registry()
    memory = MemoryService(cfg.memory_db_path)
    actions = ControlledActionController(tmp_path / "actions.db", config=cfg)
    executor = BridgeToolExecutor(
        base_config=cfg,
        safety_state=safety,
        registry=registry,
        memory=memory,
        actions=actions,
    )
    return executor, memory, actions, safety


@pytest.mark.asyncio
async def test_tool_executor_blocks_operator_tools_and_keeps_writes_pending(
    tmp_path: Path,
) -> None:
    executor, memory, actions, _ = _make_executor(tmp_path)
    assert "approve_proposal" not in ALLOWED_LLM_TOOLS
    assert "execute" not in ALLOWED_LLM_TOOLS
    assert "kill_switch" not in ALLOWED_LLM_TOOLS

    bad_res, bad_q = await executor.execute("approve_proposal", {"proposal_id": "prop_1"})
    assert "not allowlisted" in bad_res["error"]
    assert bad_q is None

    prop_res, prop_q = await executor.execute(
        "memory_propose",
        {
            "namespace": "proj",
            "operation": "create",
            "key": "stack",
            "value": "tauri-python",
            "reason": "test",
        },
    )
    assert prop_res["status"] == "pending"
    assert prop_q == {"kind": "memory", "id": prop_res["proposal_id"]}
    assert memory.search("proj", "tauri")["count"] == 0

    prev_res, prev_q = await executor.execute(
        "action_preview",
        {"action_name": "bounded_text_preview", "args": {"text": "hello", "label": "ui"}},
    )
    assert prev_res["status"] == "pending"
    assert prev_res["side_effects"] is False
    assert "token" not in prev_res
    assert prev_q == {"kind": "action", "id": prev_res["approval_id"]}
    assert actions.execution_count() == 0


@pytest.mark.asyncio
async def test_gemini_provider_missing_api_key_returns_clean_error(tmp_path: Path) -> None:
    executor, _, _, _ = _make_executor(tmp_path)
    provider = GeminiProvider(executor)
    with patch(
        "bridge.orchestrator.gemini_provider.get_gemini_api_key",
        return_value=(None, "none"),
    ):
        events = [
            ev
            async for ev in provider.stream_turn(
                model="gemini-4-hydrogen",
                message="Hello",
            )
        ]
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "GEMINI_API_KEY" in events[0]["error"]


@pytest.mark.asyncio
async def test_gemini_provider_streams_and_executes_tool_calls(tmp_path: Path) -> None:
    executor, _, _, _ = _make_executor(tmp_path)
    recorded_calls: list[dict[str, Any]] = []

    class FakeInteractions:
        def create(self, **kwargs: Any) -> list[Any]:
            recorded_calls.append(kwargs)
            if len(recorded_calls) == 1:
                return [
                    SimpleNamespace(
                        event_type="interaction.created",
                        interaction=SimpleNamespace(id="int_1"),
                    ),
                    SimpleNamespace(
                        event_type="step.start",
                        index=0,
                        step=SimpleNamespace(
                            type="function_call",
                            id="fc_1",
                            name="service_status",
                            arguments=None,
                        ),
                    ),
                    SimpleNamespace(
                        event_type="step.delta",
                        index=0,
                        delta=SimpleNamespace(
                            type="arguments_delta", arguments='{"service_id":'
                        ),
                    ),
                    SimpleNamespace(
                        event_type="step.delta",
                        index=0,
                        delta=SimpleNamespace(type="arguments_delta", arguments='"lm-studio"}'),
                    ),
                    SimpleNamespace(
                        event_type="interaction.completed",
                        interaction=SimpleNamespace(id="int_1", usage=None),
                    ),
                ]
            return [
                SimpleNamespace(
                    event_type="interaction.created",
                    interaction=SimpleNamespace(id="int_2"),
                ),
                SimpleNamespace(
                    event_type="step.delta",
                    index=0,
                    delta=SimpleNamespace(type="text", text="LM Studio is "),
                ),
                SimpleNamespace(
                    event_type="step.delta",
                    index=0,
                    delta=SimpleNamespace(type="text", text="healthy (simulated)."),
                ),
                SimpleNamespace(
                    event_type="interaction.completed",
                    interaction=SimpleNamespace(
                        id="int_2",
                        usage=SimpleNamespace(
                            total_tokens=42, total_input_tokens=30, total_output_tokens=12
                        ),
                    ),
                ),
            ]

    provider = GeminiProvider(
        executor,
        client_factory=lambda _key: SimpleNamespace(interactions=FakeInteractions()),
    )
    with patch(
        "bridge.orchestrator.gemini_provider.get_gemini_api_key",
        return_value=("AIzaTestFakeKey12345678901234567890", "env:GEMINI_API_KEY"),
    ):
        events = [
            ev
            async for ev in provider.stream_turn(
                model="gemini-4-hydrogen",
                message="Check lm-studio",
                system_instruction="Be concise",
            )
        ]

    assert len(recorded_calls) == 2
    # Interaction-scoped tools & system_instruction must be re-sent on continuation turn
    assert recorded_calls[1]["previous_interaction_id"] == "int_1"
    assert recorded_calls[1]["tools"] == recorded_calls[0]["tools"]
    assert recorded_calls[1]["system_instruction"] == "Be concise"
    assert recorded_calls[1]["input"][0]["type"] == "function_result"
    assert recorded_calls[1]["input"][0]["call_id"] == "fc_1"

    types = [ev["type"] for ev in events]
    assert types == ["tool_call", "tool_result", "text_delta", "text_delta", "done"]
    assert events[1]["result"]["status"] == "healthy"
    assert events[1]["result"]["simulated"] is True
    assert events[-1]["interaction_id"] == "int_2"
    assert events[-1]["usage"]["total_tokens"] == 42


@pytest.mark.asyncio
async def test_lm_studio_provider_streams_and_executes_tool_call(tmp_path: Path) -> None:
    executor, _, _, _ = _make_executor(tmp_path)
    turn_num = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal turn_num
        turn_num += 1
        assert request.url.path == "/v1/chat/completions"
        if turn_num == 1:
            sse = (
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
                '"function":{"name":"bridge_cap","arguments":""}}]}}]}\n\n'
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
                '"function":{"name":"abilities","arguments":"{}"}}]}}]}\n\n'
                "data: [DONE]\n\n"
            )
        else:
            ver = get_version()
            sse = (
                'data: {"choices":[{"delta":{"content":"Bridge version "}}]}\n\n'
                f'data: {{"choices":[{{"delta":{{"content":{ver!r}}}}}]}}\n\n'.replace("'", '"')
                + "data: [DONE]\n\n"
            )
        return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})

    transport = httpx.MockTransport(handler)
    provider = LMStudioProvider(
        executor,
        client_factory=lambda: httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False
        ),
    )
    events = [
        ev
        async for ev in provider.stream_turn(
            model="qwen3.5-9b",
            messages=[{"role": "user", "content": "What version?"}],
        )
    ]

    assert [e["type"] for e in events] == [
        "tool_call",
        "tool_result",
        "text_delta",
        "text_delta",
        "done",
    ]
    assert events[0]["name"] == "bridge_capabilities"
    assert events[1]["result"]["version"] == get_version()
    assert events[-1]["messages"][-1]["content"] == f"Bridge version {get_version()}"


@pytest.mark.asyncio
async def test_temu_borg_provider_sends_bearer_and_streams(tmp_path: Path) -> None:
    executor, _, _, _ = _make_executor(tmp_path)
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization", ""))
        assert request.url.path == "/v1/chat/completions"
        sse = (
            'data: {"choices":[{"delta":{"content":"swarm ready"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})

    transport = httpx.MockTransport(handler)
    provider = TemuBorgProvider(
        executor,
        client_factory=lambda: httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False
        ),
    )
    with patch(
        "bridge.orchestrator.temu_borg_provider.get_temu_borg_api_key",
        return_value=("gateway-test-key", "runtime_keyring"),
    ):
        events = [
            ev
            async for ev in provider.stream_turn(
                model="swarm-qwen",
                messages=[{"role": "user", "content": "ping"}],
            )
        ]

    assert seen_auth == ["Bearer gateway-test-key"]
    assert [e["type"] for e in events] == ["text_delta", "done"]
    assert events[-1]["provider"] == "temu-borg"
    assert events[-1]["model"] == "swarm-qwen"


@pytest.mark.asyncio
async def test_router_lists_temu_borg_models_and_streams(tmp_path: Path) -> None:
    executor, _, _, safety = _make_executor(tmp_path)
    router = OrchestratorRouter(
        base_config=executor.effective_config(),
        safety_state=safety,
        registry=create_default_registry(),
        memory=MemoryService(tmp_path / "mem.db"),
        actions=ControlledActionController(
            tmp_path / "actions.db",
            config=executor.effective_config(),
        ),
    )
    models = await router.list_models()
    assert models["temu_borg"]["status"] == "healthy"
    assert models["temu_borg"]["loaded_models"][0]["id"] == "simulated-qwen-local"

    async def _fake_turn(**_kwargs: Any) -> Any:
        yield {"type": "text_delta", "text": "hello from swarm"}
        yield {
            "type": "done",
            "provider": "temu-borg",
            "model": "simulated-qwen-local",
            "messages": [{"role": "assistant", "content": "hello from swarm"}],
        }

    router._temu_borg.stream_turn = _fake_turn  # type: ignore[method-assign]
    events = [
        ev
        async for ev in router.stream_chat(
            provider="temu-borg",
            model="simulated-qwen-local",
            message="Hi",
        )
    ]
    assert events[0]["type"] == "session"
    assert events[0]["provider"] == "temu-borg"
    assert events[-1]["type"] == "done"
    assert "messages" not in events[-1]


@pytest.mark.asyncio
async def test_router_redacts_secrets_and_lists_models(tmp_path: Path) -> None:
    executor, _, _, safety = _make_executor(tmp_path)
    router = OrchestratorRouter(
        base_config=executor.effective_config(),
        safety_state=safety,
        registry=create_default_registry(),
        memory=MemoryService(tmp_path / "mem.db"),
        actions=ControlledActionController(
            tmp_path / "actions.db",
            config=executor.effective_config(),
        ),
        gemini_provider=GeminiProvider(
            executor,
            client_factory=lambda _k: SimpleNamespace(
                interactions=SimpleNamespace(
                    create=lambda **_kw: (_ for _ in ()).throw(
                        RuntimeError("Bearer secret-token-1234567890")
                    )
                )
            ),
        ),
    )

    with patch(
        "bridge.orchestrator.router.gemini_key_status",
        return_value={"configured": False, "source": "none"},
    ):
        models = await router.list_models()
    assert models["gemini"]["configured"] is False
    assert models["lm_studio"]["status"] == "healthy"

    with patch(
        "bridge.orchestrator.gemini_provider.get_gemini_api_key",
        return_value=("AIzaFakeKey0000000000000000000000", "env:GEMINI_API_KEY"),
    ):
        events = [
            ev
            async for ev in router.stream_chat(
                provider="gemini",
                model="gemini-4-hydrogen",
                message="Hi",
            )
        ]
    err_ev = next(e for e in events if e["type"] == "error")
    assert "secret-token-1234567890" not in err_ev["error"]
    assert "[REDACTED]" in err_ev["error"]


@pytest.mark.asyncio
async def test_gemini_provider_closes_stream_and_client_on_early_abort(
    tmp_path: Path,
) -> None:
    """Regression test for AUD-P4-09: client and sync stream close on early consumer abort."""
    executor, _, _, _ = _make_executor(tmp_path)
    closed = {"stream": False, "client": False}

    class _FakeStream:
        def __iter__(self) -> _FakeStream:
            return self

        def __next__(self) -> object:
            return SimpleNamespace(
                event_type="step.delta",
                delta=SimpleNamespace(type="text", text="partial chunk"),
            )

        def close(self) -> None:
            closed["stream"] = True

    class _FakeClient:
        def __init__(self) -> None:
            self.interactions = SimpleNamespace(create=lambda **_kw: _FakeStream())

        def close(self) -> None:
            closed["client"] = True

    provider = GeminiProvider(executor, client_factory=lambda _k: _FakeClient())
    with patch(
        "bridge.orchestrator.gemini_provider.get_gemini_api_key",
        return_value=("AIzaFakeKey0000000000000000000000", "env:GEMINI_API_KEY"),
    ):
        agen = provider.stream_turn(model="gemini-4-hydrogen", message="Hello")
        first = await anext(agen)
        assert first["type"] == "text_delta"
        await agen.aclose()

    import asyncio

    await asyncio.sleep(0.05)
    assert closed["client"] is True
    assert closed["stream"] is True



@pytest.mark.asyncio
async def test_tool_schemas_forbid_extra_args_and_kill_switch_blocks_chat(tmp_path: Path) -> None:
    from bridge.orchestrator.tools import _TOOL_SPECS

    for spec in _TOOL_SPECS:
        assert spec["parameters"].get("additionalProperties") is False

    executor, mem, actions, safety = _make_executor(tmp_path)
    bad_res, _ = await executor.execute(
        "bridge_capabilities", {"unexpected_field": "injection"}
    )
    assert "Unsupported arguments" in bad_res["error"]

    safety.update(kill_switch=True, actor="tim")
    prop_res, _ = await executor.execute(
        "memory_propose",
        {"namespace": "proj", "operation": "create", "key": "k", "value": "v"},
    )
    assert "Kill switch" in prop_res["error"]

    act_res, _ = await executor.execute(
        "action_preview",
        {"action_name": "bounded_text_preview", "args": {"text": "hi"}},
    )
    assert "Kill switch" in act_res["error"]

    router = OrchestratorRouter(
        base_config=executor.effective_config(),
        safety_state=safety,
        registry=create_default_registry(),
        memory=mem,
        actions=actions,
    )
    events = [
        ev
        async for ev in router.stream_chat(
            provider="gemini", model="gemini-4-hydrogen", message="Hello"
        )
    ]
    assert events == [
        {"type": "error", "error": "Kill switch is active; assistant execution is halted"}
    ]
