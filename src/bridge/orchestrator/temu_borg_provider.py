"""Allowlisted Temu Borg gateway chat provider (OpenAI-compatible SSE)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from bridge.audit import redact_text
from bridge.orchestrator.openai_chat import stream_openai_chat
from bridge.orchestrator.secrets import get_temu_borg_api_key
from bridge.orchestrator.tools import BridgeToolExecutor
from bridge.policy import PolicyViolationError, validate_temu_borg_url


class TemuBorgProvider:
    """Streams chat turns through the Temu Borg swarm gateway."""

    def __init__(
        self,
        tool_executor: BridgeToolExecutor,
        *,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self._tools = tool_executor
        self._client_factory = client_factory

    async def stream_turn(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        config = self._tools.effective_config()
        try:
            base_url = validate_temu_borg_url(config.temu_borg_base_url)
        except PolicyViolationError as exc:
            yield {"type": "error", "error": redact_text(str(exc))}
            return

        headers: dict[str, str] | None = None
        key, _source = get_temu_borg_api_key()
        if key:
            headers = {"Authorization": f"Bearer {key}"}

        async for event in stream_openai_chat(
            tool_executor=self._tools,
            client_factory=self._client_factory,
            model=model,
            messages=messages,
            endpoint=f"{base_url}/v1/chat/completions",
            headers=headers,
            provider_id="temu-borg",
            label="Temu Borg",
            audit_event="orchestrator.temu_borg.turn",
        ):
            yield event
