"""Voice STT/TTS, audio device enumeration, and Kayock Voice routes."""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.adapters.kayock_voice import KayockVoiceAdapter, validate_voice_id
from bridge.audit import redact_text
from bridge.desktop_api.common import (
    DesktopBridgeContext,
    _json_response,
    _read_bounded_json,
)
from bridge.policy import PolicyViolationError


def build_voice_routes(ctx: DesktopBridgeContext, audit: Any) -> list[Route]:
    """Build Starlette routes for local STT/TTS and Kayock Voice management."""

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

    async def voice_devices_route(_request: Request) -> Response:
        import bridge.desktop_api as _pkg

        return _json_response(
            {
                "devices": _pkg.list_input_devices(),
                "selected": ctx.settings.voice_input_device,
                "output_devices": _pkg.list_output_devices(),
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

    return [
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
    ]
