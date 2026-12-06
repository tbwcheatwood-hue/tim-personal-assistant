"""Loopback-only authenticated HTTP/SSE API for the Tauri v2 desktop assistant."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import logging
import os
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.adapters.homelab import load_homelab_allowlist
from bridge.adapters.kayock_voice import KayockVoiceAdapter, validate_voice_id
from bridge.adapters.registry import AdapterRegistry, create_default_registry
from bridge.attachments import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS_PER_TURN,
    AttachmentStore,
)
from bridge.audit import get_audit_logger, redact_text, redact_value
from bridge.dashboard import collect_dashboard_status, is_valid_loopback_host_header
from bridge.memory import MemoryService
from bridge.orchestrator.router import OrchestratorRouter
from bridge.orchestrator.secrets import (
    gemini_key_status,
    get_gemini_api_key,
    set_runtime_secret,
    temu_borg_key_status,
)
from bridge.policy import (
    LOOPBACK_HOSTS,
    BridgeConfig,
    PolicyViolationError,
    RuntimeSafetyState,
    utc_now_iso,
)
from bridge.settings_store import (
    AVAILABLE_ADAPTERS,
    SettingsStore,
    UserSettings,
    default_settings_path,
    save_allowlist_services_and_nodes,
)
from bridge.version import get_version
from bridge.voice.audio import list_input_devices, list_output_devices
from bridge.voice.stt import STTService
from bridge.voice.tts import TTSService

MAX_JSON_BODY_BYTES = 64 * 1024
MIN_BEARER_TOKEN_LEN = 32
SSE_KEEPALIVE_INTERVAL_SECONDS = 15.0
_LOG = logging.getLogger(__name__)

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
        self.stt = STTService(self.base_config)
        self.tts = TTSService(self.base_config)
        self.attachments = AttachmentStore()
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

    def effective_config(self) -> BridgeConfig:
        """Return base config overlaid with live runtime safety flags."""
        return self.safety_state.apply_to(self.base_config)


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


def create_desktop_app(ctx: DesktopBridgeContext) -> Starlette:
    """Create the authenticated loopback Starlette ASGI application."""
    audit = get_audit_logger()

    async def health(_request: Request) -> Response:
        return _json_response(
            {
                "ok": True,
                "version": get_version(),
                "pid": os.getpid(),
                "observed_at": utc_now_iso(),
            }
        )

    async def status(_request: Request) -> Response:
        cfg = ctx.effective_config()
        payload = await collect_dashboard_status(cfg, registry=ctx.registry)
        pending_mem = ctx.memory.list_proposals(status="pending")
        pending_act = ctx.actions.list_approvals(status="pending")
        payload["pending_memory_count"] = len(pending_mem)
        payload["pending_action_count"] = len(pending_act)
        return _json_response(payload)

    async def models(_request: Request) -> Response:
        return _json_response(await ctx.router.list_models())

    async def chat_stream(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        provider = str(body.get("provider", "gemini"))
        model = str(body.get("model", ""))
        message = body.get("message", "")
        session_id = body.get("session_id")
        raw_att_ids = body.get("attachment_ids")
        raw_req_id = body.get("request_id")
        req_key = (
            raw_req_id.strip()[:64]
            if isinstance(raw_req_id, str) and raw_req_id.strip()
            else f"srv_{time.monotonic_ns()}"
        )
        if session_id is not None and not isinstance(session_id, str):
            return _json_response({"error": "session_id must be a string"}, status_code=400)
        att_ids: list[str] = []
        if raw_att_ids is not None:
            if not isinstance(raw_att_ids, list) or len(raw_att_ids) > MAX_ATTACHMENTS_PER_TURN:
                return _json_response(
                    {
                        "error": (
                            f"attachment_ids must list at most {MAX_ATTACHMENTS_PER_TURN} IDs"
                        )
                    },
                    status_code=400,
                )
            for item in raw_att_ids:
                if not isinstance(item, str) or not item.strip():
                    return _json_response(
                        {"error": "Each attachment_id must be a non-empty string"},
                        status_code=400,
                    )
                att_ids.append(item.strip()[:64])
        if not isinstance(message, str) or (not message.strip() and not att_ids):
            return _json_response(
                {"error": "message must be a non-empty string"}, status_code=400
            )
        normalized_msg = message if message.strip() else "Please inspect the attached file(s)."

        cancel_loop = asyncio.get_running_loop()
        cancel_event = asyncio.Event()
        ctx.active_chat_cancels[req_key] = (cancel_loop, cancel_event)

        async def _event_gen() -> AsyncIterator[str]:
            stream = ctx.router.stream_chat(
                provider=provider,
                model=model,
                message=normalized_msg,
                session_id=session_id,
                attachment_ids=att_ids or None,
            )

            async def _next_event() -> dict[str, Any]:
                return await stream.__anext__()

            next_task: asyncio.Task[dict[str, Any]] | None = None
            cancel_task: asyncio.Task[bool] = asyncio.create_task(cancel_event.wait())
            try:
                while True:
                    if next_task is None:
                        next_task = asyncio.create_task(_next_event())
                    done, _ = await asyncio.wait(
                        {next_task, cancel_task},
                        timeout=SSE_KEEPALIVE_INTERVAL_SECONDS,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if cancel_task in done:
                        yield _sse_frame("stopped", {"type": "stopped", "request_id": req_key})
                        break
                    if not done:
                        yield ": keepalive\n\n"
                        continue
                    try:
                        event = next_task.result()
                    except StopAsyncIteration:
                        next_task = None
                        break
                    next_task = None
                    ev_type = str(event.get("type", "message"))
                    yield _sse_frame(ev_type, event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err = redact_text(f"Chat stream failed: {type(exc).__name__}: {exc}")
                audit.record(
                    "desktop_api.chat_stream",
                    outcome="error",
                    actor="operator",
                    details={"provider": provider, "error": err},
                )
                yield _sse_frame("error", {"type": "error", "error": err})
            finally:
                ctx.active_chat_cancels.pop(req_key, None)
                if not cancel_task.done():
                    cancel_task.cancel()
                    try:
                        await cancel_task
                    except (asyncio.CancelledError, Exception) as exc:
                        _LOG.debug("Cancelled cancel-wait task cleanup: %s", type(exc).__name__)
                if next_task is not None and not next_task.done():
                    next_task.cancel()
                    try:
                        await next_task
                    except (asyncio.CancelledError, StopAsyncIteration, Exception) as exc:
                        _LOG.debug("Cancelled SSE task cleanup: %s", type(exc).__name__)
                aclose = getattr(stream, "aclose", None)
                if callable(aclose):
                    try:
                        await aclose()
                    except Exception as exc:
                        _LOG.debug("Error closing chat stream: %s", type(exc).__name__)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                **_SECURITY_HEADERS,
                "X-Accel-Buffering": "no",
            },
        )

    async def chat_stop(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        req_id = body.get("request_id")
        cur_loop = asyncio.get_running_loop()
        cancelled = 0

        def _signal_entry(entry: tuple[asyncio.AbstractEventLoop, asyncio.Event]) -> None:
            target_loop, ev = entry
            if target_loop is cur_loop:
                ev.set()
            else:
                target_loop.call_soon_threadsafe(ev.set)

        if isinstance(req_id, str) and req_id.strip():
            entry = ctx.active_chat_cancels.get(req_id.strip()[:64])
            if entry is not None:
                _signal_entry(entry)
                cancelled = 1
        else:
            for entry in list(ctx.active_chat_cancels.values()):
                _signal_entry(entry)
                cancelled += 1

        audit.record(
            "desktop_api.chat_stop",
            outcome="stopped",
            actor="operator",
            details={"cancelled_count": cancelled},
        )
        return _json_response({"stopped": cancelled > 0, "cancelled_count": cancelled})

    async def attachment_upload(request: Request) -> Response:
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_ATTACHMENT_BYTES:
                return _json_response(
                    {
                        "error": (
                            f"Attachment exceeds {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MiB limit"
                        )
                    },
                    status_code=413,
                )
            chunks.append(chunk)
        raw_filename = unquote(request.headers.get("x-attachment-filename", "attachment.bin"))
        mime_hint = request.headers.get("x-attachment-mime")
        try:
            meta = await ctx.attachments.stage_bytes(
                filename=raw_filename,
                data=b"".join(chunks),
                mime_hint=mime_hint,
            )
            return _json_response(meta)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def attachment_preview(request: Request) -> Response:
        att_id = str(request.path_params.get("attachment_id", "")).strip()
        preview = ctx.attachments.get_preview(att_id)
        if preview is None:
            return _json_response({"error": "Attachment not found"}, status_code=404)
        return _json_response(preview)

    async def attachment_delete(request: Request) -> Response:
        att_id = str(request.path_params.get("attachment_id", "")).strip()
        return _json_response({"removed": ctx.attachments.remove(att_id)})

    async def attachments_clear(_request: Request) -> Response:
        return _json_response({"cleared_count": ctx.attachments.clear()})

    async def list_memory_proposals(request: Request) -> Response:
        status_filter = request.query_params.get("status", "pending").strip().lower()
        if status_filter not in {"pending", "approved", "rejected"}:
            return _json_response({"error": "Invalid proposal status filter"}, status_code=400)
        proposals = ctx.memory.list_proposals(status=status_filter)
        enriched: list[dict[str, Any]] = []
        for prop in proposals:
            item = dict(prop)
            item["current_value"] = None
            if prop.get("operation") in {"update", "delete"} and prop.get("record_id"):
                existing = ctx.memory.get(prop["namespace"], prop["record_id"])
                if existing.get("found") and isinstance(existing.get("record"), dict):
                    item["current_value"] = existing["record"].get("value")
            enriched.append(item)
        return _json_response({"proposals": enriched, "count": len(enriched)})

    async def approve_memory_proposal(request: Request) -> Response:
        proposal_id = request.path_params["proposal_id"]
        try:
            body = await _read_bounded_json(request)
            decided_by = str(body.get("decided_by", "operator"))
            decision_note = str(body.get("decision_note", ""))
            if ctx.effective_config().kill_switch:
                audit.record(
                    "desktop.memory.approve",
                    outcome="denied_kill_switch",
                    actor=decided_by,
                    details={"proposal_id": proposal_id},
                )
                return _json_response(
                    {"error": "Kill switch is active; memory writes are halted"},
                    status_code=403,
                )
            res = ctx.memory.approve_proposal(
                proposal_id, decided_by=decided_by, decision_note=decision_note
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def reject_memory_proposal(request: Request) -> Response:
        proposal_id = request.path_params["proposal_id"]
        try:
            body = await _read_bounded_json(request)
            decided_by = str(body.get("decided_by", "operator"))
            decision_note = str(body.get("decision_note", ""))
            res = ctx.memory.reject_proposal(
                proposal_id, decided_by=decided_by, decision_note=decision_note
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def list_actions(request: Request) -> Response:
        status_filter = request.query_params.get("status", "all").strip().lower()
        allowed = {
            "all",
            "pending",
            "approved",
            "executing",
            "consumed",
            "failed",
            "rejected",
            "cancelled",
            "expired",
        }
        if status_filter not in allowed:
            return _json_response({"error": "Invalid action status filter"}, status_code=400)
        items = ctx.actions.list_approvals(status=status_filter)
        return _json_response({"approvals": items, "count": len(items)})

    async def approve_and_execute_action(request: Request) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        approved_by = str(body.get("approved_by", "operator")).strip()
        if not approved_by:
            return _json_response({"error": "approved_by is required"}, status_code=400)

        effective = ctx.effective_config()
        ctx.actions.update_config(effective)

        if effective.kill_switch:
            audit.record(
                "desktop.action.approve_execute",
                outcome="denied_kill_switch",
                actor=approved_by,
                details={"approval_id": approval_id},
            )
            return _json_response(
                {"error": "Kill switch is active; all actions are halted"},
                status_code=403,
            )
        if effective.read_only_mode:
            audit.record(
                "desktop.action.approve_execute",
                outcome="denied_read_only",
                actor=approved_by,
                details={"approval_id": approval_id},
            )
            return _json_response({"error": "Bridge is in read-only mode"}, status_code=403)
        if not effective.actions_enabled:
            audit.record(
                "desktop.action.approve_execute",
                outcome="denied_disabled",
                actor=approved_by,
                details={"approval_id": approval_id},
            )
            return _json_response(
                {"error": "Controlled actions are disabled"}, status_code=403
            )

        ctx._loop = asyncio.get_running_loop()
        record = ctx.actions.get_approval(approval_id)
        if record is None:
            return _json_response(
                {"error": f"Approval {approval_id!r} not found"}, status_code=404
            )

        def _approve_and_run() -> dict[str, Any]:
            approved = ctx.actions.approve(approval_id, approved_by=approved_by)
            return ctx.actions.execute(
                approval_id=approval_id,
                token=approved["token"],
                action_name=record["action_name"],
                args=record["args"],
                actor_id=record["actor_id"],
                idempotency_key=f"desktop-{approval_id}",
            )

        try:
            executed = await asyncio.to_thread(_approve_and_run)
            return _json_response(executed)
        except ActionDeniedError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=403)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def reject_action(request: Request) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = await _read_bounded_json(request)
            actor_id = str(body.get("actor_id", "operator"))
            res = ctx.actions.reject(approval_id, actor_id=actor_id)
            return _json_response(res)
        except ActionDeniedError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=403)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def cancel_action(request: Request) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = await _read_bounded_json(request)
            actor_id = str(body.get("actor_id", "operator"))
            res = ctx.actions.cancel(approval_id, actor_id=actor_id)
            return _json_response(res)
        except ActionDeniedError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=403)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def get_safety(_request: Request) -> Response:
        return _json_response(ctx.safety_state.snapshot())

    async def update_safety(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            updated = ctx.safety_state.update(
                read_only_mode=body.get("read_only_mode"),
                actions_enabled=body.get("actions_enabled"),
                kill_switch=body.get("kill_switch"),
                actor=str(body.get("actor", "operator")),
            )
            ctx.actions.update_config(ctx.effective_config())
            return _json_response(updated)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_status(_request: Request) -> Response:
        cfg = ctx.effective_config()
        if ctx.registry.has("voice"):
            adapter = ctx.registry.create_adapter("voice", cfg)
            caps = await adapter.get_capabilities()
        else:
            caps = {"service_id": "voice", "status": "unavailable"}
        return _json_response(
            {
                **caps,
                "recording": ctx.stt.is_recording,
                "muted": ctx.voice_muted,
                "tts_consent": ctx.tts_consent,
            }
        )

    async def voice_stt_start(_request: Request) -> Response:
        try:
            return _json_response(await ctx.stt.start_recording())
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_stt_stop(_request: Request) -> Response:
        try:
            return _json_response(await ctx.stt.stop_and_transcribe())
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_tts_preview(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            voice = body.get("voice")
            speed = body.get("speed")
            clean_voice = validate_voice_id(str(voice)) if voice is not None else None
            clean_speed = float(speed) if speed is not None else None
            return _json_response(
                ctx.tts.preview(
                    str(body.get("text", "")),
                    voice=clean_voice,
                    speed=clean_speed,
                )
            )
        except (PolicyViolationError, ValueError, TypeError) as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_tts_play(request: Request) -> Response:
        if ctx.effective_config().kill_switch:
            return _json_response(
                {"error": "Kill switch is active; audio playback is halted"},
                status_code=403,
            )
        try:
            body = await _read_bounded_json(request)
            preview_id = str(body.get("preview_id", ""))
            consent = body.get("consent_granted")
            if consent is False or (consent is not True and not ctx.tts_consent):
                return _json_response(
                    {"error": "Explicit playback consent is required"}, status_code=403
                )
            if not preview_id and not ctx.settings.require_tts_preview:
                raw_text = str(body.get("text", "")).strip()
                if raw_text:
                    res = await ctx.tts.speak_text(
                        raw_text, consent_granted=True, muted=ctx.voice_muted
                    )
                    return _json_response(res)
            res = await ctx.tts.speak_preview(
                preview_id, consent_granted=True, muted=ctx.voice_muted
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_tts_stop(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            if body.get("mute") is True:
                ctx.voice_muted = True
            res = await ctx.tts.stop()
            return _json_response({**res, "muted": ctx.voice_muted})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_settings(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            if "muted" in body:
                if not isinstance(body["muted"], bool):
                    raise PolicyViolationError("muted must be a boolean")
                ctx.voice_muted = body["muted"]
                if ctx.voice_muted:
                    await ctx.tts.stop()
            if "tts_consent" in body:
                if not isinstance(body["tts_consent"], bool):
                    raise PolicyViolationError("tts_consent must be a boolean")
                ctx.tts_consent = body["tts_consent"]
            audit.record(
                "voice.settings.update",
                outcome="updated",
                actor="operator",
                details={"muted": ctx.voice_muted, "tts_consent": ctx.tts_consent},
            )
            return _json_response(
                {"muted": ctx.voice_muted, "tts_consent": ctx.tts_consent}
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def get_settings(_request: Request) -> Response:
        return _json_response(
            {
                "settings": ctx.settings.model_dump(),
                "safety": ctx.safety_state.snapshot(),
                "secrets": {
                    "gemini": gemini_key_status(),
                    "temu_borg": temu_borg_key_status(),
                },
                "available_adapters": list(AVAILABLE_ADAPTERS),
            }
        )

    async def update_settings_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            actor = str(body.pop("actor", "operator"))
            updated = ctx.apply_settings(body, actor=actor)
            return _json_response(
                {
                    "settings": updated.model_dump(),
                    "safety": ctx.safety_state.snapshot(),
                    "secrets": {
                        "gemini": gemini_key_status(),
                        "temu_borg": temu_borg_key_status(),
                    },
                    "available_adapters": list(AVAILABLE_ADAPTERS),
                }
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def update_runtime_secret_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            name = str(body.get("name", "")).strip()
            raw_val = body.get("value")
            if raw_val is not None and not isinstance(raw_val, str):
                raise PolicyViolationError("Secret value must be a string or null")
            set_runtime_secret(name, raw_val)
            status_payload = (
                gemini_key_status()
                if name == "gemini_api_key"
                else temu_borg_key_status()
            )
            audit.record(
                "settings.secret.update",
                outcome="updated",
                actor="operator",
                details={"name": name, "configured": status_payload["configured"]},
            )
            return _json_response({"name": name, **status_payload})
        except (PolicyViolationError, ValueError) as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def test_gemini_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        candidate = body.get("api_key")
        if isinstance(candidate, str) and candidate.strip():
            api_key = candidate.strip()
            source = "transient_input"
        else:
            maybe_key, source = get_gemini_api_key()
            api_key = maybe_key or ""

        if not api_key:
            return _json_response(
                {
                    "ok": False,
                    "status": "unconfigured",
                    "source": source,
                    "latency_ms": 0.0,
                    "error": "No Gemini API key is configured",
                },
                status_code=400,
            )

        if ctx.effective_config().mode == "simulated":
            audit.record("settings.gemini.test", outcome="simulated", details={"source": source})
            return _json_response(
                {
                    "ok": True,
                    "status": "simulated",
                    "source": source,
                    "latency_ms": 0.0,
                    "model_count": 1,
                    "error": None,
                }
            )

        started = time.monotonic()

        def _ping_gemini() -> int:
            from google import genai

            client = genai.Client(api_key=api_key)
            try:
                pager = client.models.list(config={"page_size": 1})
                items = list(pager)
                return len(items)
            finally:
                close_fn = getattr(client, "close", None)
                if callable(close_fn):
                    close_fn()

        try:
            count = await asyncio.wait_for(asyncio.to_thread(_ping_gemini), timeout=5.0)
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            audit.record("settings.gemini.test", outcome="ok", details={"source": source})
            return _json_response(
                {
                    "ok": True,
                    "status": "connected",
                    "source": source,
                    "latency_ms": latency_ms,
                    "model_count": count,
                    "error": None,
                }
            )
        except TimeoutError:
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            audit.record("settings.gemini.test", outcome="timeout", details={"source": source})
            return _json_response(
                {
                    "ok": False,
                    "status": "timeout",
                    "source": source,
                    "latency_ms": latency_ms,
                    "error": "Gemini connection test timed out after 5s",
                }
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            err = redact_text(f"{type(exc).__name__}: {exc}")
            audit.record("settings.gemini.test", outcome="error", details={"error": err})
            return _json_response(
                {
                    "ok": False,
                    "status": "error",
                    "source": source,
                    "latency_ms": latency_ms,
                    "error": err,
                }
            )

    async def get_allowlist_route(_request: Request) -> Response:
        allow_path = ctx.resolved_allowlist_path()
        if not allow_path.is_file():
            return _json_response(
                {
                    "path": str(allow_path),
                    "services": {},
                    "nodes": {},
                    "maintenance_scripts_count": 0,
                }
            )
        try:
            allow = load_homelab_allowlist(allow_path)
            data = allow.model_dump(mode="json")
            return _json_response(
                {
                    "path": str(allow_path),
                    "services": data.get("services", {}),
                    "nodes": data.get("nodes", {}),
                    "maintenance_scripts_count": len(data.get("maintenance_scripts", {})),
                }
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def save_allowlist_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            allow_path = ctx.resolved_allowlist_path()
            validated = save_allowlist_services_and_nodes(allow_path, body)
            ctx.base_config = replace(ctx.base_config, homelab_config_path=allow_path)
            ctx.actions.update_config(ctx.effective_config())
            ctx.router.update_runtime(base_config=ctx.base_config)
            audit.record(
                "settings.allowlist.update",
                outcome="updated",
                actor="operator",
                details={
                    "services": len(validated.services),
                    "nodes": len(validated.nodes),
                },
            )
            data = validated.model_dump(mode="json")
            return _json_response(
                {
                    "path": str(allow_path),
                    "services": data.get("services", {}),
                    "nodes": data.get("nodes", {}),
                    "maintenance_scripts_count": len(data.get("maintenance_scripts", {})),
                }
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_devices_route(_request: Request) -> Response:
        return _json_response(
            {
                "devices": list_input_devices(),
                "selected": ctx.settings.voice_input_device,
                "output_devices": list_output_devices(),
                "selected_output": ctx.settings.kayock_voice_output_device,
            }
        )

    async def kayock_voice_status_route(_request: Request) -> Response:
        adapter = KayockVoiceAdapter(ctx.effective_config())
        return _json_response(await adapter.check_health())

    async def kayock_voice_voices_route(_request: Request) -> Response:
        adapter = KayockVoiceAdapter(ctx.effective_config())
        return _json_response(await adapter.list_voices())

    async def kayock_voice_test_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)
        mode_raw = body.get("mode")
        url_raw = body.get("base_url")
        mode_override = (
            str(mode_raw).strip() if isinstance(mode_raw, str) and mode_raw.strip() else None
        )
        url_override = (
            str(url_raw).strip() if isinstance(url_raw, str) and url_raw.strip() else None
        )
        adapter = KayockVoiceAdapter(ctx.effective_config())
        res = await adapter.check_health(
            mode_override=mode_override,
            base_url_override=url_override,
        )
        return _json_response(res)

    async def kayock_voice_preview_speak_route(request: Request) -> Response:
        cfg = ctx.effective_config()
        if cfg.kill_switch:
            return _json_response(
                {"error": "Kill switch is active; Kayock Voice playback is halted"},
                status_code=403,
            )
        try:
            body = await _read_bounded_json(request)
            text = str(body.get("text", ""))
            voice_raw = body.get("voice")
            speed_raw = body.get("speed")
            clean_voice = (
                validate_voice_id(str(voice_raw), cfg.kayock_voice_default_voice)
                if isinstance(voice_raw, str) and voice_raw.strip()
                else cfg.kayock_voice_default_voice
            )
            if speed_raw is not None:
                if isinstance(speed_raw, bool) or not isinstance(speed_raw, (int, float)):
                    raise PolicyViolationError("speed must be a number between 0.5 and 2.0")
                clean_speed = float(speed_raw)
            else:
                clean_speed = cfg.kayock_voice_speed
            if not (0.5 <= clean_speed <= 2.0):
                raise PolicyViolationError("speed must be between 0.5 and 2.0")
            consent_granted = body.get("consent_granted")
            if consent_granted is False or (
                cfg.require_tts_preview and consent_granted is not True
            ):
                preview = ctx.tts.preview(text, voice=clean_voice, speed=clean_speed)
                return _json_response(preview)
            played = await ctx.tts.speak_text(
                text,
                consent_granted=True,
                muted=ctx.voice_muted,
                voice=clean_voice,
                speed=clean_speed,
                volume=cfg.kayock_voice_volume,
                output_device=cfg.kayock_voice_output_device,
            )
            return _json_response(played)
        except (PolicyViolationError, ValueError, TypeError) as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    routes = [
        Route("/internal/health", health, methods=["GET"]),
        Route("/api/status", status, methods=["GET"]),
        Route("/api/models", models, methods=["GET"]),
        Route("/api/chat/stream", chat_stream, methods=["POST"]),
        Route("/api/chat/stop", chat_stop, methods=["POST"]),
        Route("/api/attachments/upload", attachment_upload, methods=["POST"]),
        Route("/api/attachments/clear", attachments_clear, methods=["POST"]),
        Route("/api/attachments/{attachment_id}/preview", attachment_preview, methods=["GET"]),
        Route("/api/attachments/{attachment_id}", attachment_delete, methods=["DELETE"]),
        Route("/api/memory/proposals", list_memory_proposals, methods=["GET"]),
        Route(
            "/api/memory/proposals/{proposal_id}/approve",
            approve_memory_proposal,
            methods=["POST"],
        ),
        Route(
            "/api/memory/proposals/{proposal_id}/reject",
            reject_memory_proposal,
            methods=["POST"],
        ),
        Route("/api/actions", list_actions, methods=["GET"]),
        Route(
            "/api/actions/{approval_id}/approve-execute",
            approve_and_execute_action,
            methods=["POST"],
        ),
        Route("/api/actions/{approval_id}/reject", reject_action, methods=["POST"]),
        Route("/api/actions/{approval_id}/cancel", cancel_action, methods=["POST"]),
        Route("/api/safety", get_safety, methods=["GET"]),
        Route("/api/safety", update_safety, methods=["POST"]),
        Route("/api/voice/status", voice_status, methods=["GET"]),
        Route("/api/voice/stt/start", voice_stt_start, methods=["POST"]),
        Route("/api/voice/stt/stop", voice_stt_stop, methods=["POST"]),
        Route("/api/voice/tts/preview", voice_tts_preview, methods=["POST"]),
        Route("/api/voice/tts/play", voice_tts_play, methods=["POST"]),
        Route("/api/voice/tts/stop", voice_tts_stop, methods=["POST"]),
        Route("/api/voice/settings", voice_settings, methods=["POST"]),
        Route("/api/voice/devices", voice_devices_route, methods=["GET"]),
        Route("/api/kayock-voice/status", kayock_voice_status_route, methods=["GET"]),
        Route("/api/kayock-voice/voices", kayock_voice_voices_route, methods=["GET"]),
        Route("/api/kayock-voice/test", kayock_voice_test_route, methods=["POST"]),
        Route(
            "/api/kayock-voice/preview-speak",
            kayock_voice_preview_speak_route,
            methods=["POST"],
        ),
        Route("/api/settings", get_settings, methods=["GET"]),
        Route("/api/settings", update_settings_route, methods=["POST"]),
        Route("/api/settings/runtime-secret", update_runtime_secret_route, methods=["POST"]),
        Route("/api/settings/test-gemini", test_gemini_route, methods=["POST"]),
        Route("/api/settings/allowlist", get_allowlist_route, methods=["GET"]),
        Route("/api/settings/allowlist", save_allowlist_route, methods=["POST"]),
    ]

    @asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            ctx.attachments.cleanup()

    return Starlette(
        routes=routes,
        middleware=[Middleware(_LoopbackAndAuthMiddleware, ctx=ctx, audit=audit)],
        lifespan=_lifespan,
    )


def _read_handshake_from_stdin() -> tuple[str, dict[str, str]]:
    raw = sys.stdin.readline()
    if not raw:
        raise PolicyViolationError("Expected JSON token line on stdin")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PolicyViolationError("Invalid JSON token payload on stdin") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("token"), str):
        raise PolicyViolationError("stdin payload must contain string 'token'")
    raw_secrets = parsed.get("secrets")
    secrets_map: dict[str, str] = {}
    if isinstance(raw_secrets, dict):
        for k, v in raw_secrets.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                secrets_map[k.strip()] = v.strip()
    return parsed["token"].strip(), secrets_map


def _read_token_from_stdin() -> str:
    token, _ = _read_handshake_from_stdin()
    return token


def main(argv: list[str] | None = None) -> int:
    """Start the authenticated loopback desktop API server."""
    parser = argparse.ArgumentParser(description="Tim Personal Assistant Desktop API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument(
        "--token-stdin",
        action="store_true",
        help="Read 1-line JSON {'token': '...', 'secrets': {...}} handshake from stdin",
    )
    args = parser.parse_args(argv)

    if args.host not in LOOPBACK_HOSTS:
        raise PolicyViolationError(f"Desktop API host must be loopback, got {args.host!r}")

    cfg = BridgeConfig.from_env()
    audit_raw = os.environ.get("BRIDGE_AUDIT_LOG")
    if audit_raw:
        get_audit_logger().set_log_path(Path(audit_raw).expanduser())
    else:
        get_audit_logger().set_log_path(cfg.audit_log_path)

    if args.token_stdin:
        token, secrets_map = _read_handshake_from_stdin()
        for sec_name, sec_val in secrets_map.items():
            if sec_name in {"gemini_api_key", "temu_borg_api_key"}:
                set_runtime_secret(sec_name, sec_val)
    else:
        token = os.environ.get("BRIDGE_DESKTOP_TOKEN", "").strip()

    store = SettingsStore(default_settings_path())
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token, settings_store=store)
    app = create_desktop_app(ctx)

    get_audit_logger().record(
        "desktop_api.start",
        outcome="listening",
        details={"host": args.host, "port": args.port, "version": get_version()},
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=args.host,
            port=args.port,
            access_log=False,
            log_level="warning",
        )
    )
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
