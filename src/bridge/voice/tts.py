"""Local Text-to-Speech (TTS) service enforcing Stage 05 preview-first + consent."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import shutil
import uuid
import wave
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import BridgeConfig, PolicyViolationError, utc_now_iso
from bridge.policy_patterns import contains_secret_like_material
from bridge.voice.audio import AudioPlayer

MAX_TTS_CHARS = 1000
MAX_PREVIEW_ENTRIES = 50


def validate_tts_text(text: Any) -> str:
    """Validate TTS input text, enforcing length cap and rejecting secret-like substrings."""
    if not isinstance(text, str) or not text.strip():
        raise PolicyViolationError("TTS text must be a non-empty string")
    cleaned = text.strip()
    if len(cleaned) > MAX_TTS_CHARS:
        raise PolicyViolationError(f"TTS text exceeds {MAX_TTS_CHARS} characters")
    if any(ord(ch) < 32 and ch not in {"\n", "\t"} for ch in cleaned):
        raise PolicyViolationError("TTS text contains prohibited control characters")
    if contains_secret_like_material(cleaned):
        raise PolicyViolationError("Secret-like content prohibited in TTS text")
    return cleaned


def detect_tts_engine(
    piper_model_path: Path | None = None,
    *,
    preferred_engine: str = "auto",
    kayock_enabled: bool = False,
) -> str:
    """Detect available local TTS engine honoring preferred_engine & Kayock Voice."""
    pref = (preferred_engine or "auto").strip().lower()
    has_piper = importlib.util.find_spec("piper_tts") is not None
    piper_ready = has_piper and piper_model_path is not None and Path(piper_model_path).is_file()
    spd_ready = bool(shutil.which("spd-say"))

    if pref == "kayock-voice":
        return "kayock-voice" if kayock_enabled else "unavailable"
    if pref == "piper":
        return "piper" if piper_ready else "unavailable"
    if pref == "spd-say":
        return "spd-say" if spd_ready else "unavailable"
    if kayock_enabled:
        return "kayock-voice"
    if piper_ready:
        return "piper"
    if spd_ready:
        return "spd-say"
    return "unavailable"


class TTSService:
    """Stage 05 compliant TTS controller: text preview first, playback only with consent."""

    def __init__(
        self,
        config: BridgeConfig,
        *,
        player: AudioPlayer | None = None,
        synthesizer: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        kayock_adapter_factory: Callable[[BridgeConfig], Any] | None = None,
    ) -> None:
        self._config = config
        self._player = player or AudioPlayer()
        self._synthesizer = synthesizer
        self._kayock_adapter_factory = kayock_adapter_factory
        self._previews: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._spd_lock = asyncio.Lock()
        self._spd_proc: asyncio.subprocess.Process | None = None
        self._piper_voice: Any = None
        self._audit = get_audit_logger()

    def preview(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float | None = None,
    ) -> dict[str, Any]:
        """Validate text and stage a speech preview WITHOUT playing audio."""
        cleaned = validate_tts_text(text)
        preview_id = f"tts_{uuid.uuid4().hex[:16]}"
        engine = (
            "simulated"
            if self._config.mode == "simulated"
            else detect_tts_engine(
                self._config.piper_model_path,
                preferred_engine=self._config.tts_engine,
                kayock_enabled=self._config.kayock_voice_enabled,
            )
        )
        selected_voice = (voice or self._config.kayock_voice_default_voice).strip()
        selected_speed = float(speed if speed is not None else self._config.kayock_voice_speed)
        if not (0.5 <= selected_speed <= 2.0):
            raise PolicyViolationError("Speech speed must be between 0.5 and 2.0")
        entry = {
            "preview_id": preview_id,
            "text": cleaned,
            "char_count": len(cleaned),
            "engine": engine,
            "voice": selected_voice,
            "speed": selected_speed,
            "created_at": utc_now_iso(),
        }
        while len(self._previews) >= MAX_PREVIEW_ENTRIES:
            self._previews.popitem(last=False)
        self._previews[preview_id] = entry

        self._audit.record(
            "voice.tts.preview",
            outcome="preview_ready",
            details={"preview_id": preview_id, "char_count": len(cleaned), "engine": engine},
        )
        return {
            **entry,
            "status": "preview_ready",
            "playback_allowed": False,
            "consent_required": True,
            "simulated": self._config.mode == "simulated",
        }

    def _synthesize_piper_wav(self, text: str) -> bytes:
        from piper_tts import PiperVoice  # type: ignore[import-not-found]

        if self._piper_voice is None:
            if not self._config.piper_model_path or not self._config.piper_model_path.is_file():
                raise PolicyViolationError("Piper voice ONNX model file is not configured")
            self._piper_voice = PiperVoice.load(self._config.piper_model_path)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            self._piper_voice.synthesize_wav(text, wf)
        return buf.getvalue()

    async def speak_text(
        self,
        text: str,
        *,
        consent_granted: bool,
        muted: bool = False,
        voice: str | None = None,
        speed: float | None = None,
        volume: float | None = None,
        output_device: str | None = None,
    ) -> dict[str, Any]:
        """Synthesize and play validated text ONLY when explicit consent is granted."""
        if not consent_granted:
            self._audit.record("voice.tts.play", outcome="denied_no_consent")
            raise PolicyViolationError("Explicit playback consent is required before speaking")
        cleaned = validate_tts_text(text)
        if muted:
            self._audit.record("voice.tts.play", outcome="suppressed_muted")
            return {
                "played": False,
                "status": "muted",
                "char_count": len(cleaned),
                "simulated": self._config.mode == "simulated",
                "error": None,
            }

        if self._synthesizer is not None:
            res = await self._synthesizer(cleaned)
            self._audit.record(
                "voice.tts.play",
                outcome="ok" if res.get("played") else "unavailable",
                details={"char_count": len(cleaned)},
            )
            return res

        if self._config.mode == "simulated":
            self._audit.record(
                "voice.tts.play",
                outcome="simulated",
                details={"char_count": len(cleaned)},
            )
            return {
                "played": True,
                "status": "simulated",
                "engine": "simulated",
                "char_count": len(cleaned),
                "simulated": True,
                "error": None,
            }

        engine = detect_tts_engine(
            self._config.piper_model_path,
            preferred_engine=self._config.tts_engine,
            kayock_enabled=self._config.kayock_voice_enabled,
        )
        effective_vol = (
            float(volume) if volume is not None else float(self._config.kayock_voice_volume)
        )
        effective_dev = (
            output_device if output_device is not None else self._config.kayock_voice_output_device
        )
        if engine == "kayock-voice":
            from bridge.adapters.kayock_voice import KayockVoiceAdapter

            adapter = (
                self._kayock_adapter_factory(self._config)
                if self._kayock_adapter_factory is not None
                else KayockVoiceAdapter(self._config)
            )
            wav_bytes, synth_meta = await adapter.synthesize_wav(
                cleaned,
                voice=voice,
                speed=speed,
                consent_granted=True,
            )
            if wav_bytes is None:
                return {
                    "played": False,
                    "status": synth_meta.get("status", "unavailable"),
                    "engine": "kayock-voice",
                    "voice": synth_meta.get("voice"),
                    "char_count": len(cleaned),
                    "simulated": False,
                    "error": synth_meta.get("error") or "Kayock Voice synthesis failed",
                }
            play_res = await self._player.play_wav(
                wav_bytes, volume=effective_vol, device=effective_dev
            )
            self._audit.record(
                "voice.tts.play",
                outcome="ok" if play_res["played"] else "error",
                details={
                    "engine": "kayock-voice",
                    "voice": synth_meta.get("voice"),
                    "char_count": len(cleaned),
                },
            )
            return {
                "played": play_res["played"],
                "status": "played" if play_res["played"] else "unavailable",
                "engine": "kayock-voice",
                "voice": synth_meta.get("voice"),
                "char_count": len(cleaned),
                "simulated": False,
                "error": play_res.get("error"),
            }
        if engine == "piper":
            wav_bytes = await asyncio.to_thread(self._synthesize_piper_wav, cleaned)
            play_res = await self._player.play_wav(
                wav_bytes, volume=effective_vol, device=effective_dev
            )
            self._audit.record(
                "voice.tts.play",
                outcome="ok" if play_res["played"] else "error",
                details={"engine": "piper", "char_count": len(cleaned)},
            )
            return {
                "played": play_res["played"],
                "status": "played" if play_res["played"] else "unavailable",
                "engine": "piper",
                "char_count": len(cleaned),
                "simulated": False,
                "error": play_res.get("error"),
            }

        if engine == "spd-say":
            exe = shutil.which("spd-say") or "spd-say"
            async with self._spd_lock:
                await self._stop_spd_locked()
                proc = await asyncio.create_subprocess_exec(
                    exe,
                    "--wait",
                    "--",
                    cleaned,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                self._spd_proc = proc
            try:
                await asyncio.wait_for(proc.wait(), timeout=30.0)
                ok = proc.returncode == 0
                self._audit.record(
                    "voice.tts.play",
                    outcome="ok" if ok else "error",
                    details={"engine": "spd-say", "char_count": len(cleaned)},
                )
                return {
                    "played": ok,
                    "status": "played" if ok else "unavailable",
                    "engine": "spd-say",
                    "char_count": len(cleaned),
                    "simulated": False,
                    "error": None if ok else f"spd-say exited {proc.returncode}",
                }
            except TimeoutError:
                await self.stop()
                return {
                    "played": False,
                    "status": "unavailable",
                    "engine": "spd-say",
                    "char_count": len(cleaned),
                    "simulated": False,
                    "error": "TTS playback timed out",
                }
            finally:
                async with self._spd_lock:
                    if self._spd_proc is proc:
                        self._spd_proc = None

        return {
            "played": False,
            "status": "unavailable",
            "engine": engine,
            "char_count": len(cleaned),
            "simulated": False,
            "error": "No configured Piper model or OS TTS engine available",
        }

    async def speak_preview(
        self, preview_id: str, *, consent_granted: bool, muted: bool = False
    ) -> dict[str, Any]:
        """Play a previously previewed speech item after explicit user consent."""
        if not consent_granted:
            self._audit.record(
                "voice.tts.play",
                outcome="denied_no_consent",
                details={"preview_id": redact_text(str(preview_id)[:64])},
            )
            raise PolicyViolationError("Explicit playback consent is required before speaking")
        if not isinstance(preview_id, str) or preview_id not in self._previews:
            raise PolicyViolationError(f"TTS preview {preview_id!r} not found")
        entry = self._previews[preview_id]
        res = await self.speak_text(
            entry["text"],
            consent_granted=True,
            muted=muted,
            voice=entry.get("voice"),
            speed=entry.get("speed"),
        )
        return {"preview_id": preview_id, **res}

    async def _stop_spd_locked(self) -> bool:
        stopped_spd = False
        if self._spd_proc is not None and self._spd_proc.returncode is None:
            try:
                self._spd_proc.terminate()
                await asyncio.wait_for(self._spd_proc.wait(), timeout=1.0)
            except ProcessLookupError:
                pass
            except TimeoutError:
                try:
                    self._spd_proc.kill()
                    await self._spd_proc.wait()
                except ProcessLookupError:
                    pass
            stopped_spd = True
        self._spd_proc = None
        spd_exe = shutil.which("spd-say")
        if stopped_spd and spd_exe:
            cancel_proc = await asyncio.create_subprocess_exec(
                spd_exe,
                "--cancel",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(cancel_proc.wait(), timeout=1.0)
            except TimeoutError:
                cancel_proc.kill()
                await cancel_proc.wait()
        return stopped_spd

    async def stop(self) -> dict[str, Any]:
        """Immediately stop any active TTS playback."""
        stopped_player = await self._player.stop()
        async with self._spd_lock:
            stopped_spd = await self._stop_spd_locked()
        self._audit.record("voice.tts.stop", outcome="stopped")
        return {"stopped": True, "was_playing": bool(stopped_player or stopped_spd)}
