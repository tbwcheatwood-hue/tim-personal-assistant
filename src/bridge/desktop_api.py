"""Loopback-only authenticated HTTP/SSE API for the Tauri v2 desktop assistant."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.adapters.registry import AdapterRegistry, create_default_registry
from bridge.audit import get_audit_logger, redact_text
from bridge.dashboard import collect_dashboard_status, is_valid_loopback_host_header
from bridge.memory import MemoryService
from bridge.orchestrator.router import OrchestratorRouter
from bridge.policy import (
    LOOPBACK_HOSTS,
    BridgeConfig,
    PolicyViolationError,
    RuntimeSafetyState,
    utc_now_iso,
)
from bridge.version import get_version
from bridge.voice.stt import STTService
from bridge.voice.tts import TTSService

MAX_JSON_BODY_BYTES = 64 * 1024
MIN_BEARER_TOKEN_LEN = 32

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
    ) -> None:
        if len(bearer_token) < MIN_BEARER_TOKEN_LEN:
            raise PolicyViolationError(
                f"Desktop API bearer token must be at least {MIN_BEARER_TOKEN_LEN} characters"
            )
        self.base_config = base_config
        self.bearer_token = bearer_token
        self.safety_state = RuntimeSafetyState(base_config)
        self.registry = registry if registry is not None else create_default_registry()
        self.memory = MemoryService(base_config.memory_db_path)
        self.stt = STTService(base_config)
        self.tts = TTSService(base_config)
        self.voice_muted = False
        self.tts_consent = False
        self._loop: asyncio.AbstractEventLoop | None = None
        actions_db_path = base_config.memory_db_path.parent / "actions.db"
        self.actions = ControlledActionController(
            actions_db_path,
            config=base_config,
            tts_runner=self._run_tts_from_action,
        )
        self.router = router or OrchestratorRouter(
            base_config=base_config,
            safety_state=self.safety_state,
            registry=self.registry,
            memory=self.memory,
            actions=self.actions,
            tts=self.tts,
        )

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
    data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return f"event: {event_name}\ndata: {data}\n\n"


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
        if session_id is not None and not isinstance(session_id, str):
            return _json_response({"error": "session_id must be a string"}, status_code=400)
        if not isinstance(message, str) or not message.strip():
            return _json_response(
                {"error": "message must be a non-empty string"}, status_code=400
            )

        async def _event_gen() -> AsyncIterator[str]:
            async for event in ctx.router.stream_chat(
                provider=provider,
                model=model,
                message=message,
                session_id=session_id,
            ):
                ev_type = str(event.get("type", "message"))
                yield _sse_frame(ev_type, event)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                **_SECURITY_HEADERS,
                "X-Accel-Buffering": "no",
            },
        )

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
            return _json_response(ctx.tts.preview(str(body.get("text", ""))))
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def voice_tts_play(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            preview_id = str(body.get("preview_id", ""))
            consent = body.get("consent_granted")
            if consent is False or (consent is not True and not ctx.tts_consent):
                return _json_response(
                    {"error": "Explicit playback consent is required"}, status_code=403
                )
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

    routes = [
        Route("/internal/health", health, methods=["GET"]),
        Route("/api/status", status, methods=["GET"]),
        Route("/api/models", models, methods=["GET"]),
        Route("/api/chat/stream", chat_stream, methods=["POST"]),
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
    ]

    async def loopback_and_auth_dispatch(request: Request, call_next: Any) -> Response:
        if not is_valid_loopback_host_header(request.headers.get("host")):
            audit.record(
                "desktop_api.security",
                outcome="forbidden_host",
                details={"host": redact_text(str(request.headers.get("host", ""))[:64])},
            )
            return _json_response({"error": "Forbidden Host header"}, status_code=403)

        auth_header = request.headers.get("authorization", "")
        if not auth_header.startswith("Bearer "):
            return _json_response({"error": "Unauthorized"}, status_code=401)
        supplied_token = auth_header[7:].strip()
        if not hmac.compare_digest(supplied_token, ctx.bearer_token):
            audit.record("desktop_api.security", outcome="unauthorized")
            return _json_response({"error": "Unauthorized"}, status_code=401)

        response: Response = await call_next(request)
        for k, v in _SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    return Starlette(
        routes=routes,
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=loopback_and_auth_dispatch)],
    )


def _read_token_from_stdin() -> str:
    raw = sys.stdin.readline()
    if not raw:
        raise PolicyViolationError("Expected JSON token line on stdin")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PolicyViolationError("Invalid JSON token payload on stdin") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("token"), str):
        raise PolicyViolationError("stdin payload must contain string 'token'")
    return parsed["token"].strip()


def main(argv: list[str] | None = None) -> int:
    """Start the authenticated loopback desktop API server."""
    parser = argparse.ArgumentParser(description="Tim Personal Assistant Desktop API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument(
        "--token-stdin",
        action="store_true",
        help="Read 1-line JSON {'token': '...'} handshake from stdin",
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
        token = _read_token_from_stdin()
    else:
        token = os.environ.get("BRIDGE_DESKTOP_TOKEN", "").strip()

    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token)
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
