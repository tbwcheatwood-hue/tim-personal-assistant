"""Independently removable read-only / preview-first adapter for local STT & TTS."""

from __future__ import annotations

import time
from typing import Any

from bridge.audit import get_audit_logger
from bridge.policy import ALLOWLISTED_SERVICES, BridgeConfig, utc_now_iso
from bridge.voice.audio import detect_capture_backend, detect_playback_backend
from bridge.voice.stt import detect_stt_engine
from bridge.voice.tts import TTSService, detect_tts_engine

ADAPTER_METADATA = {
    "service_id": "voice",
    "owner": ALLOWLISTED_SERVICES["voice"].owner,
    "permission_scope": ALLOWLISTED_SERVICES["voice"].permission_scope,
    "read_only": True,
}


class VoiceAdapter:
    """Voice capabilities & Stage 05 preview-first TTS adapter (never plays audio directly)."""

    service_id = "voice"

    def __init__(self, config: BridgeConfig) -> None:
        self._config = config
        self._audit = get_audit_logger()

    async def check_health(self) -> dict[str, Any]:
        """Report local STT/TTS & audio backend readiness."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.voice.health", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:voice",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "stt_engine": "simulated",
                "tts_engine": "simulated",
                "capture_backend": "simulated",
                "playback_backend": "simulated",
                "error": None,
            }

        started = time.monotonic()
        stt_eng = detect_stt_engine()
        tts_eng = detect_tts_engine(self._config.piper_model_path)
        cap = detect_capture_backend()
        play = detect_playback_backend()
        any_ready = any(x != "unavailable" for x in (stt_eng, tts_eng, cap, play))
        status = "healthy" if any_ready else "unavailable"
        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        self._audit.record(
            "adapter.voice.health",
            outcome=status,
            details={"stt": stt_eng, "tts": tts_eng, "capture": cap, "playback": play},
        )
        return {
            "service_id": self.service_id,
            "status": status,
            "source": "local:voice",
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "stt_engine": stt_eng,
            "tts_engine": tts_eng,
            "capture_backend": cap,
            "playback_backend": play,
            "error": None if any_ready else "No local audio or STT/TTS backend available",
        }

    async def get_capabilities(self) -> dict[str, Any]:
        """Return voice engines, audio backends, and Stage 05 consent policy flags."""
        health = await self.check_health()
        return {
            **health,
            "whisper_model": self._config.whisper_model,
            "whisper_device": self._config.whisper_device,
            "voice_max_seconds": self._config.voice_max_seconds,
            "preview_first_required": True,
            "auto_submit_stt_default": False,
            "untrusted_data": True,
        }

    async def tts_preview(self, text: str) -> dict[str, Any]:
        """Validate and stage TTS text preview without playing any audio."""
        tts = TTSService(self._config)
        return tts.preview(text)
