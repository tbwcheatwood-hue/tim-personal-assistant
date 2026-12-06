"""Loopback-only LM Studio streaming chat provider with bounded tool calling."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from bridge.audit import redact_text
from bridge.orchestrator.openai_chat import (
    MAX_STREAM_BYTES,
    MAX_TOOL_ROUNDS,
    stream_openai_chat,
)
from bridge.orchestrator.tools import BridgeToolExecutor
from bridge.policy import PolicyViolationError, validate_loopback_url


class LMStudioProvider:
    """Streams OpenAI-compatible SSE turns from loopback LM Studio without proxy hijacking."""

    def __init__(
        self,
        tool_executor: BridgeToolExecutor,
        *,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
        max_tool_rounds: int = MAX_TOOL_ROUNDS,
        max_stream_bytes: int = MAX_STREAM_BYTES,
    ) -> None:
        self._tools = tool_executor
        self._client_factory = client_factory
        self._max_tool_rounds = max(1, min(max_tool_rounds, 12))
        self._max_stream_bytes = max_stream_bytes

    async def stream_turn(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream one assistant turn (plus bounded tool-calling rounds) from LM Studio."""
        config = self._tools.effective_config()
        try:
            base_url = validate_loopback_url(config.lm_studio_base_url, allow_path=False)
        except PolicyViolationError as exc:
            yield {"type": "error", "error": redact_text(str(exc))}
            return

        async for event in stream_openai_chat(
            tool_executor=self._tools,
            client_factory=self._client_factory,
            model=model,
            messages=messages,
            endpoint=f"{base_url}/v1/chat/completions",
            headers=None,
            provider_id="lm-studio",
            label="LM Studio",
            audit_event="orchestrator.lm_studio.turn",
            max_tool_rounds=self._max_tool_rounds,
            max_stream_bytes=self._max_stream_bytes,
        ):
            yield event
