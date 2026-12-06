"""Bounded OpenAI-compatible SSE chat streaming shared by local providers."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from bridge.audit import get_audit_logger, redact_text
from bridge.orchestrator.tools import OPENAI_TOOL_DECLARATIONS, BridgeToolExecutor

MAX_TOOL_ROUNDS = 6
MAX_STREAM_BYTES = 2 * 1024 * 1024


def parse_tool_args(raw: str) -> dict[str, Any]:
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


async def stream_openai_chat(
    *,
    tool_executor: BridgeToolExecutor,
    client_factory: Callable[[], httpx.AsyncClient] | None,
    model: str,
    messages: list[dict[str, Any]],
    endpoint: str,
    headers: dict[str, str] | None,
    provider_id: str,
    label: str,
    audit_event: str,
    max_tool_rounds: int = MAX_TOOL_ROUNDS,
    max_stream_bytes: int = MAX_STREAM_BYTES,
) -> AsyncIterator[dict[str, Any]]:
    """Stream one assistant turn, including bounded tool-call rounds."""
    selected_model = model.strip()
    if not selected_model:
        yield {"type": "error", "error": f"{label} model ID is required"}
        return

    working_messages = list(messages)
    audit = get_audit_logger()
    audit.record(
        audit_event,
        outcome="started",
        actor="operator",
        details={"model": redact_text(selected_model[:128])},
    )

    def build_client() -> httpx.AsyncClient:
        if client_factory is not None:
            return client_factory()
        return httpx.AsyncClient(
            timeout=httpx.Timeout(connect=3.0, read=120.0, write=10.0, pool=5.0),
            follow_redirects=False,
            trust_env=False,
        )

    async with build_client() as client:
        for _round in range(max(1, min(max_tool_rounds, 12))):
            payload = {
                "model": selected_model,
                "messages": working_messages,
                "tools": OPENAI_TOOL_DECLARATIONS,
                "stream": True,
            }
            assistant_text_parts: list[str] = []
            tool_calls_acc: dict[int, dict[str, Any]] = {}
            total_bytes = 0

            try:
                async with client.stream(
                    "POST", endpoint, json=payload, headers=headers
                ) as resp:
                    if 300 <= resp.status_code < 400:
                        yield {
                            "type": "error",
                            "error": f"HTTP redirects disallowed (HTTP {resp.status_code})",
                        }
                        return
                    if resp.status_code != 200:
                        raw_err = await resp.aread()
                        msg = redact_text(raw_err.decode("utf-8", errors="ignore")[:256])
                        hint = ""
                        if resp.status_code == 401 and provider_id == "temu-borg":
                            hint = " Check the Temu Borg API key in Settings."
                        yield {
                            "type": "error",
                            "error": f"{label} returned HTTP {resp.status_code}: {msg}{hint}",
                        }
                        return

                    async for line in resp.aiter_lines():
                        total_bytes += len(line.encode("utf-8"))
                        if total_bytes > max_stream_bytes:
                            yield {
                                "type": "error",
                                "error": f"{label} stream exceeded {max_stream_bytes} bytes",
                            }
                            return
                        stripped = line.strip()
                        if not stripped or not stripped.startswith("data:"):
                            continue
                        data_str = stripped[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        delta = choices[0].get("delta")
                        if not isinstance(delta, dict):
                            continue
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            assistant_text_parts.append(content)
                            yield {"type": "text_delta", "text": content}

                        raw_tcs = delta.get("tool_calls")
                        if isinstance(raw_tcs, list):
                            for tc in raw_tcs:
                                if not isinstance(tc, dict):
                                    continue
                                idx = tc.get("index", 0)
                                if not isinstance(idx, int):
                                    idx = 0
                                entry = tool_calls_acc.setdefault(
                                    idx,
                                    {
                                        "id": tc.get("id") or f"call_{idx}",
                                        "type": "function",
                                        "function": {"name": "", "arguments": ""},
                                    },
                                )
                                if tc.get("id"):
                                    entry["id"] = str(tc["id"])
                                fn_obj = tc.get("function")
                                if isinstance(fn_obj, dict):
                                    if isinstance(fn_obj.get("name"), str):
                                        entry["function"]["name"] += fn_obj["name"]
                                    if isinstance(fn_obj.get("arguments"), str):
                                        entry["function"]["arguments"] += fn_obj["arguments"]
            except (httpx.RequestError, OSError) as exc:
                err = redact_text(f"{label} connection error: {type(exc).__name__}")
                audit.record(audit_event, outcome="unreachable", details={"error": err})
                yield {"type": "error", "error": err}
                return

            if not tool_calls_acc:
                final_text = "".join(assistant_text_parts)
                if final_text:
                    working_messages.append({"role": "assistant", "content": final_text})
                audit.record(
                    audit_event,
                    outcome="completed",
                    actor="operator",
                    details={"model": redact_text(selected_model[:128])},
                )
                yield {
                    "type": "done",
                    "provider": provider_id,
                    "model": selected_model,
                    "messages": working_messages,
                }
                return

            ordered_calls = [tool_calls_acc[idx] for idx in sorted(tool_calls_acc.keys())]
            working_messages.append(
                {
                    "role": "assistant",
                    "content": "".join(assistant_text_parts) or None,
                    "tool_calls": ordered_calls,
                }
            )
            for tc in ordered_calls:
                call_id = str(tc["id"])
                fn_name = str(tc["function"]["name"])
                parsed_args = parse_tool_args(str(tc["function"]["arguments"]))
                yield {
                    "type": "tool_call",
                    "call_id": call_id,
                    "name": fn_name,
                    "arguments": parsed_args,
                }
                result_dict, queued_meta = await tool_executor.execute(fn_name, parsed_args)
                yield {
                    "type": "tool_result",
                    "call_id": call_id,
                    "name": fn_name,
                    "result": result_dict,
                    "untrusted_data": True,
                }
                if queued_meta is not None:
                    yield {"type": "approval_queued", **queued_meta}
                working_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": json.dumps(result_dict, ensure_ascii=False),
                    }
                )

    yield {
        "type": "error",
        "error": f"Exceeded maximum tool-call rounds ({max_tool_rounds})",
    }
