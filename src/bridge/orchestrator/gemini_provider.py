"""Gemini API streaming provider using the official google-genai Interactions API."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
from google import genai

from bridge.audit import get_audit_logger, redact_text
from bridge.orchestrator.secrets import get_gemini_api_key
from bridge.orchestrator.tools import GEMINI_TOOL_DECLARATIONS, BridgeToolExecutor

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
GEMINI_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-3.5-flash-lite",
)
MAX_TOOL_ROUNDS = 6
_LOG = logging.getLogger(__name__)


def _default_client_factory(api_key: str) -> Any:
    return genai.Client(api_key=api_key)


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
            return {"_raw": parsed}
        except json.JSONDecodeError:
            return {"_malformed_json": redact_text(text[:512])}
    return {}


class GeminiProvider:
    """Streams Gemini Interactions API turns and resolves allowlisted tool calls."""

    def __init__(
        self,
        tool_executor: BridgeToolExecutor,
        *,
        client_factory: Callable[[str], Any] | None = None,
        max_tool_rounds: int = MAX_TOOL_ROUNDS,
    ) -> None:
        self._tools = tool_executor
        self._client_factory = client_factory
        self._max_tool_rounds = max(1, min(max_tool_rounds, 12))
        self._audit = get_audit_logger()

    async def _iter_sync_interaction(
        self, client: Any, create_kwargs: dict[str, Any]
    ) -> AsyncIterator[Any]:
        """Run a synchronous google-genai Interactions stream and close it on abort."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        stop_event = threading.Event()
        stream_holder: list[Any] = [None]

        def _worker() -> None:
            stream: Any = None
            try:
                stream = client.interactions.create(**create_kwargs)
                stream_holder[0] = stream
                for event in stream:
                    if stop_event.is_set():
                        break
                    loop.call_soon_threadsafe(queue.put_nowait, ("item", event))
            except Exception as exc:  # pragma: no cover - surfaced to consumer
                if not stop_event.is_set():
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
            finally:
                close_stream = getattr(stream, "close", None)
                if callable(close_stream):
                    try:
                        close_stream()
                    except Exception as exc:
                        _LOG.debug("Error closing Gemini stream: %s", exc)
                loop.call_soon_threadsafe(queue.put_nowait, ("done", None))

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        try:
            while True:
                kind, payload = await queue.get()
                if kind == "item":
                    yield payload
                elif kind == "error":
                    raise payload
                else:
                    break
        finally:
            stop_event.set()
            active_stream = stream_holder[0]
            close_stream = getattr(active_stream, "close", None)
            if callable(close_stream):
                try:
                    close_stream()
                except Exception as exc:
                    _LOG.debug("Error closing aborted Gemini stream: %s", exc)

    async def stream_turn(
        self,
        *,
        model: str,
        message: str,
        previous_interaction_id: str | None = None,
        system_instruction: str = "",
        input_override: Any = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream one user turn (plus bounded tool-calling rounds) via Interactions API."""
        selected_model = model.strip() or DEFAULT_GEMINI_MODEL
        if selected_model not in GEMINI_MODELS:
            yield {
                "type": "error",
                "error": f"Unsupported Gemini model: {redact_text(selected_model)}",
            }
            return

        api_key, key_source = get_gemini_api_key()
        if not api_key and self._client_factory is None:
            self._audit.record(
                "orchestrator.gemini",
                outcome="missing_api_key",
                actor="operator",
                details={"model": selected_model},
            )
            yield {
                "type": "error",
                "error": (
                    "GEMINI_API_KEY is not configured. Set GEMINI_API_KEY in the "
                    "environment or store it in the OS keyring under 'tim-mcp-bridge'."
                ),
            }
            return

        factory = self._client_factory or _default_client_factory
        try:
            client = factory(api_key or "injected-test-client")
        except Exception as exc:
            err = redact_text(f"Failed to initialize Gemini client: {exc}")
            self._audit.record(
                "orchestrator.gemini",
                outcome="client_init_error",
                details={"error": err},
            )
            yield {"type": "error", "error": err}
            return

        current_input: Any = input_override if input_override is not None else message
        current_prev_id = previous_interaction_id
        last_interaction_id = previous_interaction_id
        usage_summary: dict[str, Any] | None = None

        self._audit.record(
            "orchestrator.gemini.turn",
            outcome="started",
            actor="operator",
            details={"model": selected_model, "key_source": key_source},
        )

        try:
            for _round in range(self._max_tool_rounds):
                pending_calls: dict[int, dict[str, Any]] = {}
                call_order: list[int] = []
                round_interaction_id: str | None = None

                create_kwargs: dict[str, Any] = {
                    "model": selected_model,
                    "input": current_input,
                    "tools": GEMINI_TOOL_DECLARATIONS,
                    "stream": True,
                }
                if self._client_factory is None:
                    create_kwargs["timeout"] = httpx.Timeout(
                        connect=10.0, read=120.0, write=30.0, pool=10.0
                    )
                if system_instruction:
                    create_kwargs["system_instruction"] = system_instruction
                if current_prev_id:
                    create_kwargs["previous_interaction_id"] = current_prev_id

                try:
                    async for event in self._iter_sync_interaction(client, create_kwargs):
                        ev_type = getattr(event, "event_type", None)
                        if ev_type == "interaction.created":
                            interaction_obj = getattr(event, "interaction", None)
                            round_interaction_id = getattr(interaction_obj, "id", None)
                            if round_interaction_id:
                                last_interaction_id = round_interaction_id
                        elif ev_type == "step.start":
                            step = getattr(event, "step", None)
                            idx = getattr(event, "index", 0)
                            if getattr(step, "type", None) == "function_call":
                                raw_args = getattr(step, "arguments", None)
                                buf = ""
                                direct_args: dict[str, Any] | None = None
                                if isinstance(raw_args, dict):
                                    direct_args = raw_args
                                elif isinstance(raw_args, str):
                                    buf = raw_args
                                pending_calls[idx] = {
                                    "id": getattr(step, "id", f"call_{idx}"),
                                    "name": getattr(step, "name", ""),
                                    "args_buf": buf,
                                    "direct_args": direct_args,
                                }
                                call_order.append(idx)
                        elif ev_type == "step.delta":
                            delta = getattr(event, "delta", None)
                            d_type = getattr(delta, "type", None)
                            if d_type == "text":
                                chunk = getattr(delta, "text", "")
                                if chunk:
                                    yield {"type": "text_delta", "text": chunk}
                            elif d_type == "arguments_delta":
                                idx = getattr(event, "index", 0)
                                if idx in pending_calls:
                                    pending_calls[idx]["args_buf"] += getattr(
                                        delta, "arguments", ""
                                    )
                        elif ev_type == "interaction.completed":
                            interaction_obj = getattr(event, "interaction", None)
                            if interaction_obj is not None:
                                iid = getattr(interaction_obj, "id", None)
                                if iid:
                                    round_interaction_id = iid
                                    last_interaction_id = iid
                                usage_obj = getattr(interaction_obj, "usage", None)
                                if usage_obj is not None:
                                    usage_summary = {
                                        "total_tokens": getattr(usage_obj, "total_tokens", None),
                                        "input_tokens": getattr(
                                            usage_obj, "total_input_tokens", None
                                        ),
                                        "output_tokens": getattr(
                                            usage_obj, "total_output_tokens", None
                                        ),
                                    }
                        elif ev_type == "error":
                            err_obj = getattr(event, "error", None)
                            err_msg = redact_text(str(err_obj or "Gemini stream error"))
                            self._audit.record(
                                "orchestrator.gemini.turn",
                                outcome="error",
                                details={"model": selected_model, "error": err_msg},
                            )
                            yield {"type": "error", "error": err_msg}
                            return
                except Exception as exc:
                    err = redact_text(f"Gemini request failed: {type(exc).__name__}: {exc}")
                    self._audit.record(
                        "orchestrator.gemini.turn",
                        outcome="error",
                        details={"model": selected_model, "error": err},
                    )
                    yield {"type": "error", "error": err}
                    return

                if not call_order:
                    self._audit.record(
                        "orchestrator.gemini.turn",
                        outcome="completed",
                        actor="operator",
                        details={"model": selected_model},
                    )
                    yield {
                        "type": "done",
                        "provider": "gemini",
                        "model": selected_model,
                        "interaction_id": last_interaction_id,
                        "usage": usage_summary,
                    }
                    return

                if not round_interaction_id:
                    yield {
                        "type": "error",
                        "error": "Gemini function call missing interaction ID for continuation",
                    }
                    return

                function_results: list[dict[str, Any]] = []
                for idx in call_order:
                    call = pending_calls[idx]
                    call_id = str(call["id"])
                    fn_name = str(call["name"])
                    parsed_args = (
                        call["direct_args"]
                        if call["direct_args"] is not None
                        else _parse_arguments(call["args_buf"])
                    )
                    yield {
                        "type": "tool_call",
                        "call_id": call_id,
                        "name": fn_name,
                        "arguments": parsed_args,
                    }
                    result_dict, queued_meta = await self._tools.execute(fn_name, parsed_args)
                    yield {
                        "type": "tool_result",
                        "call_id": call_id,
                        "name": fn_name,
                        "result": result_dict,
                        "untrusted_data": True,
                    }
                    if queued_meta is not None:
                        yield {"type": "approval_queued", **queued_meta}

                    function_results.append(
                        {
                            "type": "function_result",
                            "name": fn_name,
                            "call_id": call_id,
                            "result": {
                                "content": [
                                    {
                                        "type": "text",
                                        "text": json.dumps(result_dict, ensure_ascii=False),
                                    }
                                ]
                            },
                        }
                    )

                current_prev_id = round_interaction_id
                current_input = function_results

            yield {
                "type": "error",
                "error": f"Exceeded maximum tool-call rounds ({self._max_tool_rounds})",
            }
        except Exception as exc:
            err = redact_text(f"Gemini turn failed: {type(exc).__name__}: {exc}")
            self._audit.record(
                "orchestrator.gemini.turn",
                outcome="error",
                details={"model": selected_model, "error": err},
            )
            yield {"type": "error", "error": err}
        finally:
            close_client = getattr(client, "close", None)
            if callable(close_client):
                try:
                    close_client()
                except Exception as exc:
                    _LOG.debug("Error closing Gemini client: %s", exc)
