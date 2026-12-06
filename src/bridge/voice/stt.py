"""Local Speech-to-Text (STT) service using faster-whisper with RMS VAD."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import tempfile
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import BridgeConfig, PolicyViolationError, utc_now_iso
from bridge.voice.audio import (
    MAX_AUDIO_BYTES,
    AudioRecorder,
    pcm_to_wav_bytes,
    trim_silence_vad,
)


def detect_stt_engine() -> str:
    """Report whether faster-whisper is installed in this environment."""
    if importlib.util.find_spec("faster_whisper") is not None:
        return "faster-whisper"
    return "unavailable"


class STTService:
    """Offline-capable Whisper STT with silence VAD and untrusted_data framing."""

    def __init__(
        self,
        config: BridgeConfig,
        *,
        recorder: AudioRecorder | None = None,
        transcriber: Callable[[bytes], dict[str, Any]] | None = None,
    ) -> None:
        self._config = config
        self._recorder = recorder or AudioRecorder(max_seconds=config.voice_max_seconds)
        self._transcriber = transcriber
        self._whisper_model: Any = None
        self._audit = get_audit_logger()

    @property
    def is_recording(self) -> bool:
        return self._recorder.is_recording

    def _get_whisper_model(self) -> Any:
        if self._whisper_model is not None:
            return self._whisper_model
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        compute_type = "float16" if self._config.whisper_device == "cuda" else "int8"
        self._whisper_model = WhisperModel(
            self._config.whisper_model,
            device=self._config.whisper_device,
            compute_type=compute_type,
        )
        return self._whisper_model

    def _run_whisper_sync(self, wav_bytes: bytes) -> dict[str, Any]:
        if self._transcriber is not None:
            return self._transcriber(wav_bytes)
        model = self._get_whisper_model()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            tmp.write(wav_bytes)
            tmp.flush()
            segments, info = model.transcribe(tmp.name, vad_filter=True)
            parts = [
                seg.text.strip() for seg in segments if getattr(seg, "text", "").strip()
            ]
            text = " ".join(parts)
            return {
                "text": text.strip(),
                "language": getattr(info, "language", "en"),
                "duration": round(float(getattr(info, "duration", 0.0)), 2),
            }

    async def start_recording(self) -> dict[str, Any]:
        """Start bounded microphone recording (or simulated session)."""
        if self._config.mode == "simulated":
            self._audit.record("voice.stt.start", outcome="simulated")
            return {
                "recording": True,
                "backend": "simulated",
                "simulated": True,
                "max_seconds": self._config.voice_max_seconds,
            }
        info = await self._recorder.start()
        self._audit.record(
            "voice.stt.start",
            outcome="ok",
            details={"backend": info["backend"]},
        )
        return {**info, "simulated": False}

    async def stop_and_transcribe(self) -> dict[str, Any]:
        """Stop recording, apply RMS VAD, and transcribe locally."""
        if self._config.mode == "simulated":
            self._audit.record("voice.stt.transcribe", outcome="simulated")
            return {
                "status": "ok",
                "text": "Simulated voice check: show bridge capabilities.",
                "language": "en",
                "duration": 1.2,
                "speech_detected": True,
                "simulated": True,
                "untrusted_data": True,
                "observed_at": utc_now_iso(),
            }

        pcm = await self._recorder.stop()
        trimmed, speech_detected = trim_silence_vad(pcm)
        if not speech_detected or not trimmed:
            self._audit.record("voice.stt.transcribe", outcome="silence")
            return {
                "status": "silence",
                "text": "",
                "language": None,
                "duration": 0.0,
                "speech_detected": False,
                "simulated": False,
                "untrusted_data": True,
                "observed_at": utc_now_iso(),
            }

        wav_bytes = pcm_to_wav_bytes(trimmed)
        return await self.transcribe_wav(wav_bytes)

    async def transcribe_wav(self, wav_bytes: bytes) -> dict[str, Any]:
        """Validate WAV bytes (<= 5 MiB) and transcribe locally with faster-whisper."""
        if not isinstance(wav_bytes, (bytes, bytearray)) or not wav_bytes:
            raise PolicyViolationError("Audio payload must be non-empty WAV bytes")
        if len(wav_bytes) > MAX_AUDIO_BYTES:
            raise PolicyViolationError(f"Audio payload exceeds {MAX_AUDIO_BYTES} bytes")
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                if wf.getnframes() <= 0 or wf.getframerate() <= 0:
                    raise PolicyViolationError("WAV audio contains zero frames")
        except wave.Error as exc:
            raise PolicyViolationError(f"Invalid WAV audio header: {exc}") from exc

        if self._config.mode == "simulated":
            self._audit.record("voice.stt.transcribe", outcome="simulated")
            return {
                "status": "ok",
                "text": "Simulated transcription output.",
                "language": "en",
                "duration": 1.0,
                "speech_detected": True,
                "simulated": True,
                "untrusted_data": True,
                "observed_at": utc_now_iso(),
            }

        if detect_stt_engine() == "unavailable" and self._transcriber is None:
            return {
                "status": "unavailable",
                "text": "",
                "language": None,
                "duration": 0.0,
                "speech_detected": True,
                "simulated": False,
                "untrusted_data": True,
                "error": "faster-whisper is not installed",
                "observed_at": utc_now_iso(),
            }

        raw_res = await asyncio.to_thread(self._run_whisper_sync, bytes(wav_bytes))
        cleaned_text = redact_text(str(raw_res.get("text", "")).strip()[:4000])
        self._audit.record(
            "voice.stt.transcribe",
            outcome="ok",
            details={"chars": len(cleaned_text), "model": self._config.whisper_model},
        )
        return {
            "status": "ok",
            "text": cleaned_text,
            "language": raw_res.get("language"),
            "duration": raw_res.get("duration", 0.0),
            "speech_detected": bool(cleaned_text),
            "simulated": False,
            "untrusted_data": True,
            "observed_at": utc_now_iso(),
        }

    def model_path_exists(self) -> Path | None:
        """Return configured piper/whisper path helper for diagnostics if local path given."""
        p = Path(self._config.whisper_model)
        return p if p.exists() else None
