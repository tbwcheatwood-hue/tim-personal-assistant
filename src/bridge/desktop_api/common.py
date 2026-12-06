"""Shared context, security middleware, and bounded JSON/SSE helpers for desktop_api."""

from __future__ import annotations

import asyncio
import hmac
import json
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from bridge.actions import ControlledActionController
from bridge.adapters.registry import AdapterRegistry, create_default_registry
from bridge.attachments import MAX_ATTACHMENT_BYTES, AttachmentStore
from bridge.audit import get_audit_logger, redact_text, redact_value
from bridge.conversations import ConversationStore
from bridge.dashboard import is_valid_loopback_host_header
from bridge.mcp_host import McpHubManager
from bridge.memory import MemoryService
from bridge.orchestrator.router import OrchestratorRouter
from bridge.policy import BridgeConfig, PolicyViolationError, RuntimeSafetyState
from bridge.proactive import ProactiveMonitor
from bridge.settings_store import SettingsStore, UserSettings
from bridge.sync import PeerSyncManager
from bridge.telemetry_usage import UsageTelemetryStore
from bridge.vault import VaultIndexer, VaultRetriever, VaultStore
from bridge.voice.stt import STTService
from bridge.voice.tts import TTSService

MAX_JSON_BODY_BYTES = 64 * 1024
MIN_BEARER_TOKEN_LEN = 32
SSE_KEEPALIVE_INTERVAL_SECONDS = 15.0

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class DesktopBridgeContext:
    """Shared state container for the desktop API server."""

    def __init__(
        self,
        *,
        base_config: BridgeConfig,
        bearer_token: str,
        registry: AdapterRegistry | None = None,
        router: OrchestratorRouter | None = None,
        settings_store: SettingsStore | None = None,
    ) -> None:
        if len(bearer_token) < MIN_BEARER_TOKEN_LEN:
            raise PolicyViolationError(
                f"Desktop API bearer token must be at least {MIN_BEARER_TOKEN_LEN} characters"
            )
        self.bearer_token = bearer_token
        self.settings_store = settings_store or SettingsStore(
            Path(base_config.memory_db_path).parent / "settings.json"
        )
        try:
            self.settings: UserSettings = self.settings_store.load()
        except PolicyViolationError:
            self.settings = UserSettings()
        if self.settings_store.path.is_file():
            self.base_config = self.settings_store.apply_to_config(base_config)
        else:
            self.base_config = base_config
        self._explicit_registry = registry is not None
        self.safety_state = RuntimeSafetyState(self.base_config)
        self.registry = (
            registry
            if registry is not None
            else create_default_registry(disabled=set(self.settings.disabled_adapters))
        )
        self.memory = MemoryService(self.base_config.memory_db_path)
        self.conversations = ConversationStore(
            self.base_config.memory_db_path.parent / "conversations.db"
        )
        self.stt = STTService(self.base_config)
        self.tts = TTSService(self.base_config)
        self.attachments = AttachmentStore()
        self.proactive = ProactiveMonitor()
        self.mcp_hub = McpHubManager(storage_dir=self.settings_store.path.parent)
        self.vault_store = VaultStore(
            self.base_config.memory_db_path.parent / "vault.db"
        )
        self.vault_indexer = VaultIndexer(
            self.vault_store,
            lm_base_url_getter=lambda: self.base_config.lm_studio_base_url,
            embedding_model_getter=lambda: self.settings.vault_embedding_model,
            chunk_size_getter=lambda: self.settings.vault_chunk_size,
        )
        self.vault_retriever = VaultRetriever(
            self.vault_store,
            lm_base_url_getter=lambda: self.base_config.lm_studio_base_url,
            embedding_model_getter=lambda: self.settings.vault_embedding_model,
        )
        self.telemetry_usage = UsageTelemetryStore(
            self.base_config.memory_db_path.parent / "telemetry_usage.db"
        )
        self.peer_sync = PeerSyncManager(
            data_dir=self.base_config.memory_db_path.parent,
            settings_dir=self.settings_store.path.parent,
            settings_getter=lambda: self.settings,
            on_restored=self.reload_after_restore,
        )
        self.voice_muted = False
        self.tts_consent = False
        self.active_chat_cancels: dict[
            str, tuple[asyncio.AbstractEventLoop, asyncio.Event]
        ] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        actions_db_path = self.base_config.memory_db_path.parent / "actions.db"
        self.actions = ControlledActionController(
            actions_db_path,
            config=self.base_config,
            tts_runner=self._run_tts_from_action,
            mcp_runner=self._run_mcp_from_action,
            email_draft_runner=self._run_email_draft_from_action,
        )
        self.router = router or OrchestratorRouter(
            base_config=self.base_config,
            safety_state=self.safety_state,
            registry=self.registry,
            memory=self.memory,
            actions=self.actions,
            tts=self.tts,
            attachments=self.attachments,
            stt=self.stt,
            conversations=self.conversations,
            mcp_hub=self.mcp_hub,
            vault_retriever=self.vault_retriever,
            telemetry_usage=self.telemetry_usage,
            settings_getter=lambda: self.settings,
        )

    def resolved_allowlist_path(self) -> Path:
        """Return active homelab allowlist path (explicit config or sibling next to settings)."""
        if self.base_config.homelab_config_path is not None:
            return Path(self.base_config.homelab_config_path)
        return self.settings_store.path.parent / "homelab_allowlist.json"

    def apply_settings(self, patch: dict[str, Any], *, actor: str = "operator") -> UserSettings:
        """Validate, persist, and apply non-secret settings to runtime bridge state."""
        updated = self.settings_store.save(patch)
        prev_whisper = self.base_config.whisper_model
        self.settings = updated
        self.base_config = self.settings_store.apply_to_config(self.base_config, updated)
        self.stt._config = self.base_config
        if prev_whisper != self.base_config.whisper_model:
            self.stt._whisper_model = None
        self.tts._config = self.base_config
        if not self._explicit_registry:
            self.registry = create_default_registry(disabled=set(updated.disabled_adapters))
        effective = self.effective_config()
        self.actions.update_config(effective)
        self.router.update_runtime(base_config=self.base_config, registry=self.registry)
        get_audit_logger().record(
            "settings.update",
            outcome="updated",
            actor=actor,
            details=redact_value(updated.model_dump()),
        )
        return updated

    def _run_tts_from_action(self, text: str) -> dict[str, Any]:
        loop = self._loop
        if loop is not None and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(
                self.tts.speak_text(text, consent_granted=True, muted=self.voice_muted),
                loop,
            )
            return dict(fut.result(timeout=35.0))
        return dict(
            asyncio.run(
                self.tts.speak_text(text, consent_granted=True, muted=self.voice_muted)
            )
        )

    def _run_mcp_from_action(self, args: dict[str, Any]) -> dict[str, Any]:
        coro = self.mcp_hub.call_tool_direct(
            server_id=str(args.get("server_id", "")),
            tool_name=str(args.get("tool_name", "")),
            arguments=args.get("arguments") if isinstance(args.get("arguments"), dict) else {},
            task_ttl_ms=args.get("task_ttl_ms"),
        )
        loop = self._loop
        if loop is not None and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
            return dict(fut.result(timeout=65.0))
        return dict(asyncio.run(coro))

    def create_email_adapter(self) -> Any:
        """Instantiate EmailTriageAdapter bound to live settings_store state."""
        from bridge.adapters.email_triage import EmailTriageAdapter

        return EmailTriageAdapter(
            self.effective_config(),
            settings_getter=lambda: self.settings,
        )

    def _run_email_draft_from_action(self, args: dict[str, Any]) -> dict[str, Any]:
        adapter = self.create_email_adapter()
        coro = adapter.create_draft(
            to=str(args.get("to", "")),
            subject=str(args.get("subject", "")),
            body=str(args.get("body", "")),
            in_reply_to=args.get("in_reply_to"),
        )
        loop = self._loop
        if loop is not None and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
            return dict(fut.result(timeout=20.0))
        return dict(asyncio.run(coro))

    def effective_config(self) -> BridgeConfig:
        """Return base config overlaid with live runtime safety flags."""
        return self.safety_state.apply_to(self.base_config)

    def reload_after_restore(self) -> None:
        """Reload persisted settings and registry after atomic snapshot restore."""
        try:
            updated = self.settings_store.load()
        except PolicyViolationError:
            updated = UserSettings()
        self.settings = updated
        self.base_config = self.settings_store.apply_to_config(self.base_config, updated)
        if not self._explicit_registry:
            self.registry = create_default_registry(disabled=set(updated.disabled_adapters))
        self.actions.update_config(self.effective_config())
        self.router.update_runtime(base_config=self.base_config, registry=self.registry)


def _json_response(payload: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status_code, headers=_SECURITY_HEADERS)


async def _read_bounded_json(request: Request) -> dict[str, Any]:
    body_bytes = await request.body()
    if len(body_bytes) > MAX_JSON_BODY_BYTES:
        raise PolicyViolationError(f"Request body exceeds {MAX_JSON_BODY_BYTES} bytes")
    if not body_bytes.strip():
        return {}
    try:
        parsed = json.loads(body_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PolicyViolationError(f"Invalid JSON request body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise PolicyViolationError("JSON request body must be an object")
    return parsed


def _sse_frame(event_name: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
    return f"event: {event_name}\ndata: {data}\n\n"


class _LoopbackAndAuthMiddleware:
    """Pure ASGI loopback Host + Bearer token middleware without BaseHTTPMiddleware buffering."""

    def __init__(self, app: ASGIApp, *, ctx: DesktopBridgeContext, audit: Any) -> None:
        self.app = app
        self.ctx = ctx
        self.audit = audit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers_raw: list[tuple[bytes, bytes]] = list(scope.get("headers", ()))
        host_header: str | None = None
        auth_header = ""
        for key, val in headers_raw:
            lower_key = key.lower()
            if lower_key == b"host" and host_header is None:
                host_header = val.decode("latin-1")
            elif lower_key == b"authorization" and not auth_header:
                auth_header = val.decode("latin-1")

        if not is_valid_loopback_host_header(host_header):
            self.audit.record(
                "desktop_api.security",
                outcome="forbidden_host",
                details={"host": redact_text(str(host_header or "")[:64])},
            )
            resp = _json_response({"error": "Forbidden Host header"}, status_code=403)
            await resp(scope, receive, send)
            return

        if not auth_header.startswith("Bearer "):
            resp = _json_response({"error": "Unauthorized"}, status_code=401)
            await resp(scope, receive, send)
            return
        supplied_token = auth_header[7:].strip()
        if not hmac.compare_digest(supplied_token, self.ctx.bearer_token):
            self.audit.record("desktop_api.security", outcome="unauthorized")
            resp = _json_response({"error": "Unauthorized"}, status_code=401)
            await resp(scope, receive, send)
            return

        async def _send_with_security_headers(message: Message) -> None:
            if message.get("type") == "http.response.start":
                raw_headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in raw_headers}
                for hdr_name, hdr_val in _SECURITY_HEADERS.items():
                    key_bytes = hdr_name.lower().encode("latin-1")
                    if key_bytes not in present:
                        raw_headers.append((key_bytes, hdr_val.encode("latin-1")))
                message["headers"] = raw_headers
            await send(message)

        await self.app(scope, receive, _send_with_security_headers)


__all__ = [
    "DesktopBridgeContext",
    "MAX_ATTACHMENT_BYTES",
    "MAX_JSON_BODY_BYTES",
    "MIN_BEARER_TOKEN_LEN",
    "SSE_KEEPALIVE_INTERVAL_SECONDS",
    "_LoopbackAndAuthMiddleware",
    "_SECURITY_HEADERS",
    "_json_response",
    "_read_bounded_json",
    "_sse_frame",
]
