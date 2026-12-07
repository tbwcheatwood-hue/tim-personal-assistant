"""Independently removable adapter for local/LAN Kayock Voice TTS server & OpenAI adapter."""

from __future__ import annotations

import io
import json
import os
import re
import time
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from bridge.audit import get_audit_logger, redact_text, redact_value
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BridgeConfig,
    PolicyViolationError,
    utc_now_iso,
    validate_kayock_voice_url,
)
from bridge.voice.tts import validate_tts_text

MAX_VOICES = 200
MAX_AUDIO_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB
VOICE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
DEFAULT_KOKORO_FALLBACK_VOICE = "father_fox"
PIPER_TREK_IDS = frozenset({"data", "picard", "federation_computer"})
NATIVE_PROFILE_IDS = frozenset(
    {"father_fox", "eve", "fenrir", "onyx", "fable", "daniel", "george"}
)

RVC_MEMORY_SAFE_DROPIN_PATH = Path(
    "/etc/systemd/system/kayock-voice.service.d/rvc-memory-safe.conf"
)
KAYOCK_VOICE_CONFIG_PATH = Path("/opt/kayock-voice/kokoro/voice-config.json")
KAYOCK_SPECIAL_VOICES_PATH = Path("/opt/kayock-voice/special-voices/special-voices.json")

ADAPTER_METADATA = {
    "service_id": "kayock-voice",
    "owner": ALLOWLISTED_SERVICES["kayock-voice"].owner,
    "permission_scope": ALLOWLISTED_SERVICES["kayock-voice"].permission_scope,
    "read_only": True,
}


def validate_voice_id(voice: str | None, fallback: str = DEFAULT_KOKORO_FALLBACK_VOICE) -> str:
    """Validate Kayock Voice identifier against safe character bounds."""
    candidate = (voice if voice is not None else fallback).strip()
    if not candidate:
        candidate = fallback
    if not VOICE_ID_RE.fullmatch(candidate):
        raise PolicyViolationError("Invalid Kayock Voice identifier")
    return candidate


def inspect_rvc_memory_safe_config() -> dict[str, Any]:
    """Inspect non-secret local Kayock Voice config paths and RVC_CUDA_GRAPH=0 status."""
    dropin_exists = False
    dropin_has_cuda_graph_0 = False
    try:
        if RVC_MEMORY_SAFE_DROPIN_PATH.is_file():
            dropin_exists = True
            text = RVC_MEMORY_SAFE_DROPIN_PATH.read_text(encoding="utf-8", errors="ignore")
            dropin_has_cuda_graph_0 = "RVC_CUDA_GRAPH=0" in text
    except OSError:
        pass
    env_cuda_graph = os.environ.get("RVC_CUDA_GRAPH")
    return {
        "rvc_cuda_graph_disabled": dropin_has_cuda_graph_0 or env_cuda_graph == "0",
        "rvc_memory_safe_dropin_path": str(RVC_MEMORY_SAFE_DROPIN_PATH),
        "rvc_memory_safe_dropin_exists": dropin_exists,
        "voice_config_path": str(KAYOCK_VOICE_CONFIG_PATH),
        "voice_config_exists": KAYOCK_VOICE_CONFIG_PATH.is_file(),
        "special_voices_path": str(KAYOCK_SPECIAL_VOICES_PATH),
        "special_voices_exists": KAYOCK_SPECIAL_VOICES_PATH.is_file(),
    }


def _make_wav_silence_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"\x00\x00" * 2205)
    return buf.getvalue()


def _validate_wav_bytes(data: bytes) -> bool:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return False
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            return wf.getnchannels() >= 1 and wf.getframerate() > 0
    except wave.Error:
        return False


def _categorize_voices(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    cats: dict[str, list[dict[str, Any]]] = {
        "piper": [],
        "special_rvc": [],
        "profiles": [],
        "kokoro": [],
    }
    for entry in entries:
        cat = str(entry.get("category", "kokoro"))
        if cat not in cats:
            cat = "kokoro"
        cats[cat].append(entry)
    return cats


class KayockVoiceAdapter:
    """Adapter for Kayock Voice native server (/health, /voices, /speak) and OpenAI adapter."""

    service_id = "kayock-voice"

    def __init__(
        self,
        config: BridgeConfig,
        *,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self._config = config
        self._client_factory = client_factory
        self._audit = get_audit_logger()

    def _build_client(self, base_url: str, timeout_seconds: float) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        # Self-signed loopback/LAN certificate is allowed strictly after validate_kayock_voice_url.
        verify_tls: bool = not base_url.startswith("https://")
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            verify=verify_tls,  # noqa: S501
        )

    def _resolve_target(
        self, mode_override: str | None = None, base_url_override: str | None = None
    ) -> tuple[str, str]:
        mode = (mode_override or self._config.kayock_voice_mode or "openai_adapter").strip().lower()
        if mode not in {"openai_adapter", "native"}:
            raise PolicyViolationError(f"Unsupported Kayock Voice mode: {mode!r}")
        raw_url = base_url_override or self._config.kayock_voice_base_url
        base = validate_kayock_voice_url(raw_url)
        return mode, base

    async def _get_bounded_json(
        self, base: str, path: str, *, timeout_seconds: float
    ) -> tuple[str, str, float, dict[str, Any] | None, str | None]:
        url = f"{base}{path}"
        started = time.monotonic()
        try:
            async with self._build_client(base, timeout_seconds) as client:
                async with client.stream("GET", url) as resp:
                    if 300 <= resp.status_code < 400:
                        return (
                            url,
                            "malformed",
                            round((time.monotonic() - started) * 1000.0, 2),
                            None,
                            f"HTTP redirects disallowed (HTTP {resp.status_code})",
                        )
                    if resp.status_code >= 500:
                        raw_err = await resp.aread()
                        msg = redact_text(raw_err.decode("utf-8", errors="ignore")[:240])
                        return (
                            url,
                            "unavailable",
                            round((time.monotonic() - started) * 1000.0, 2),
                            None,
                            msg or f"HTTP {resp.status_code}",
                        )
                    if resp.status_code != 200:
                        return (
                            url,
                            "unreachable",
                            round((time.monotonic() - started) * 1000.0, 2),
                            None,
                            f"Unexpected HTTP status {resp.status_code}",
                        )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes(chunk_size=16384):
                        total += len(chunk)
                        if total > self._config.max_bytes:
                            return (
                                url,
                                "malformed",
                                round((time.monotonic() - started) * 1000.0, 2),
                                None,
                                f"Response exceeded {self._config.max_bytes} bytes limit",
                            )
                        chunks.append(chunk)
                    raw = b"".join(chunks)
                    try:
                        parsed = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        return (
                            url,
                            "malformed",
                            round((time.monotonic() - started) * 1000.0, 2),
                            None,
                            f"Malformed JSON payload: {exc}",
                        )
                    if not isinstance(parsed, dict):
                        return (
                            url,
                            "malformed",
                            round((time.monotonic() - started) * 1000.0, 2),
                            None,
                            "Expected top-level JSON object",
                        )
                    return (
                        url,
                        "healthy",
                        round((time.monotonic() - started) * 1000.0, 2),
                        parsed,
                        None,
                    )
        except httpx.TimeoutException:
            return (
                url,
                "unreachable",
                round((time.monotonic() - started) * 1000.0, 2),
                None,
                f"Request timed out after {timeout_seconds}s",
            )
        except (httpx.RequestError, OSError) as exc:
            return (
                url,
                "unreachable",
                round((time.monotonic() - started) * 1000.0, 2),
                None,
                f"Connection failed: {type(exc).__name__}",
            )

    async def check_health(
        self,
        *,
        mode_override: str | None = None,
        base_url_override: str | None = None,
    ) -> dict[str, Any]:
        """Query Kayock Voice /health (native or OpenAI adapter) read-only."""
        observed_at = utc_now_iso()
        diag = inspect_rvc_memory_safe_config()

        try:
            mode, base = self._resolve_target(mode_override, base_url_override)
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "adapter.kayock_voice.health", outcome="rejected", details={"error": err}
            )
            return {
                "service_id": self.service_id,
                "status": "rejected",
                "mode": mode_override or self._config.kayock_voice_mode,
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": False,
                "untrusted_data": True,
                "engines": {"kokoro": False, "piper": False, "rvc": False},
                "kokoro_voice_count": 0,
                "profiles_count": 0,
                "special_voices_count": 0,
                "rvc_memory_safe": {
                    **diag,
                    "setting_enabled": self._config.kayock_voice_rvc_memory_safe,
                },
                "error": err,
            }

        if self._config.mode == "simulated":
            self._audit.record("adapter.kayock_voice.health", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "mode": mode,
                "source": f"simulated:kayock-voice:{mode}",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "engines": {"kokoro": True, "piper": True, "rvc": True},
                "kokoro_voice_count": 2,
                "profiles_count": 2,
                "special_voices_count": 1,
                "rvc_memory_safe": {
                    **diag,
                    "setting_enabled": self._config.kayock_voice_rvc_memory_safe,
                },
                "error": None,
            }

        url, status, latency_ms, payload, http_err = await self._get_bounded_json(
            base, "/health", timeout_seconds=self._config.timeout_seconds
        )
        if status != "healthy" or payload is None:
            safe_err = redact_text(http_err or f"Kayock Voice {status}")
            self._audit.record(
                "adapter.kayock_voice.health",
                outcome=status,
                details={"mode": mode, "error": safe_err},
            )
            return {
                "service_id": self.service_id,
                "status": status,
                "mode": mode,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "engines": {"kokoro": False, "piper": False, "rvc": False},
                "kokoro_voice_count": 0,
                "profiles_count": 0,
                "special_voices_count": 0,
                "rvc_memory_safe": {
                    **diag,
                    "setting_enabled": self._config.kayock_voice_rvc_memory_safe,
                },
                "error": safe_err,
            }

        core = payload.get("kayock_voice") if mode == "openai_adapter" else payload
        if not isinstance(core, dict):
            return {
                "service_id": self.service_id,
                "status": "malformed",
                "mode": mode,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "engines": {"kokoro": False, "piper": False, "rvc": False},
                "kokoro_voice_count": 0,
                "profiles_count": 0,
                "special_voices_count": 0,
                "rvc_memory_safe": {
                    **diag,
                    "setting_enabled": self._config.kayock_voice_rvc_memory_safe,
                },
                "error": "Malformed Kayock Voice /health payload",
            }

        engine_str = str(core.get("engine", "")).lower()
        raw_specials = core.get("special_voices")
        specials = raw_specials if isinstance(raw_specials, list) else []
        raw_profiles = core.get("profiles")
        profiles = raw_profiles if isinstance(raw_profiles, list) else []
        kokoro_count = int(core.get("kokoro_voice_count") or 0)
        engines = {
            "kokoro": "kokoro" in engine_str or kokoro_count > 0,
            "piper": True,
            "rvc": "rvc" in engine_str or len(specials) > 0,
        }
        self._audit.record(
            "adapter.kayock_voice.health",
            outcome="healthy",
            details={"mode": mode, "latency_ms": latency_ms, "kokoro_count": kokoro_count},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "mode": mode,
            "source": url,
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "engines": engines,
            "kokoro_voice_count": kokoro_count,
            "profiles_count": len(profiles),
            "special_voices_count": len(specials),
            "rvc_memory_safe": {
                **diag,
                "setting_enabled": self._config.kayock_voice_rvc_memory_safe,
            },
            "raw": dict(redact_value(payload)),
            "error": None,
        }

    async def list_voices(
        self,
        *,
        mode_override: str | None = None,
        base_url_override: str | None = None,
    ) -> dict[str, Any]:
        """Discover categorized Piper, Special/RVC, Profile, and Kokoro voices."""
        observed_at = utc_now_iso()
        try:
            mode, base = self._resolve_target(mode_override, base_url_override)
        except PolicyViolationError as exc:
            err = redact_text(str(exc))
            return {
                "service_id": self.service_id,
                "status": "rejected",
                "mode": mode_override or self._config.kayock_voice_mode,
                "source": "policy",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": False,
                "untrusted_data": True,
                "voices": [],
                "categories": _categorize_voices([]),
                "total_count": 0,
                "truncated": False,
                "error": err,
            }

        if self._config.mode == "simulated":
            sim_entries = [
                {
                    "id": "picard",
                    "name": "Captain Picard",
                    "engine": "piper",
                    "category": "piper",
                    "lang": "en-US",
                    "is_rvc": False,
                },
                {
                    "id": "data",
                    "name": "Data",
                    "engine": "piper",
                    "category": "piper",
                    "lang": "en-US",
                    "is_rvc": False,
                },
                {
                    "id": "federation_computer",
                    "name": "Federation Computer",
                    "engine": "piper",
                    "category": "piper",
                    "lang": "en-US",
                    "is_rvc": False,
                },
                {
                    "id": "batman",
                    "name": "Batman (Simulated RVC)",
                    "engine": "rvc",
                    "category": "special_rvc",
                    "lang": "en-US",
                    "is_rvc": True,
                },
                {
                    "id": "father_fox",
                    "name": "Father Fox",
                    "engine": "kokoro",
                    "category": "profiles",
                    "lang": "en-US",
                    "is_rvc": False,
                },
                {
                    "id": "am_adam",
                    "name": "am_adam",
                    "engine": "kokoro",
                    "category": "kokoro",
                    "lang": "en-US",
                    "is_rvc": False,
                },
            ]
            self._audit.record("adapter.kayock_voice.voices", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "mode": mode,
                "source": f"simulated:kayock-voice:{mode}",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "untrusted_data": True,
                "voices": sim_entries,
                "categories": _categorize_voices(sim_entries),
                "total_count": len(sim_entries),
                "truncated": False,
                "error": None,
            }

        path = "/v1/voices" if mode == "openai_adapter" else "/voices"
        url, status, latency_ms, payload, http_err = await self._get_bounded_json(
            base, path, timeout_seconds=self._config.timeout_seconds
        )
        if status != "healthy" or payload is None:
            safe_err = redact_text(http_err or f"Kayock Voice {status}")
            self._audit.record(
                "adapter.kayock_voice.voices", outcome=status, details={"error": safe_err}
            )
            return {
                "service_id": self.service_id,
                "status": status,
                "mode": mode,
                "source": url,
                "observed_at": observed_at,
                "latency_ms": latency_ms,
                "simulated": False,
                "untrusted_data": True,
                "voices": [],
                "categories": _categorize_voices([]),
                "total_count": 0,
                "truncated": False,
                "error": safe_err,
            }

        parsed_entries: list[dict[str, Any]] = []
        raw_total = 0

        if mode == "openai_adapter":
            raw_list = payload.get("data")
            if not isinstance(raw_list, list):
                return {
                    "service_id": self.service_id,
                    "status": "malformed",
                    "mode": mode,
                    "source": url,
                    "observed_at": observed_at,
                    "latency_ms": latency_ms,
                    "simulated": False,
                    "untrusted_data": True,
                    "voices": [],
                    "categories": _categorize_voices([]),
                    "total_count": 0,
                    "truncated": False,
                    "error": "Malformed /v1/voices response: missing list 'data'",
                }
            raw_total = len(raw_list)
            for item in raw_list[:MAX_VOICES]:
                if not isinstance(item, dict) or not isinstance(item.get("voice"), str):
                    continue
                vid = redact_text(item["voice"][:64])
                engine = redact_text(str(item.get("engine", "kokoro"))[:24]).lower()
                if engine == "piper" or vid in PIPER_TREK_IDS:
                    cat = "piper"
                elif engine == "rvc":
                    cat = "special_rvc"
                elif vid in NATIVE_PROFILE_IDS:
                    cat = "profiles"
                else:
                    cat = "kokoro"
                parsed_entries.append(
                    {
                        "id": vid,
                        "name": redact_text(str(item.get("name") or vid)[:80]),
                        "engine": engine,
                        "category": cat,
                        "lang": redact_text(str(item.get("lang", "en-US"))[:16]),
                        "is_rvc": engine == "rvc",
                    }
                )
        else:
            profiles = payload.get("profiles")
            specials = payload.get("special")
            kokoro = payload.get("kokoro")
            if not isinstance(profiles, dict) and not isinstance(kokoro, list):
                return {
                    "service_id": self.service_id,
                    "status": "malformed",
                    "mode": mode,
                    "source": url,
                    "observed_at": observed_at,
                    "latency_ms": latency_ms,
                    "simulated": False,
                    "untrusted_data": True,
                    "voices": [],
                    "categories": _categorize_voices([]),
                    "total_count": 0,
                    "truncated": False,
                    "error": "Malformed /voices response",
                }
            seen: set[str] = set()
            for pid in sorted(PIPER_TREK_IDS):
                seen.add(pid)
                parsed_entries.append(
                    {
                        "id": pid,
                        "name": pid.replace("_", " ").title(),
                        "engine": "piper",
                        "category": "piper",
                        "lang": "en-US",
                        "is_rvc": False,
                    }
                )
            if isinstance(specials, dict):
                for key, meta in specials.items():
                    vid = redact_text(str(key)[:64])
                    seen.add(vid)
                    label = (
                        meta.get("name") if isinstance(meta, dict) else vid
                    ) or vid
                    parsed_entries.append(
                        {
                            "id": vid,
                            "name": redact_text(str(label)[:80]),
                            "engine": "rvc",
                            "category": "special_rvc",
                            "lang": "en-US",
                            "is_rvc": True,
                        }
                    )
            if isinstance(profiles, dict):
                for key, meta in profiles.items():
                    vid = redact_text(str(key)[:64])
                    if vid in seen:
                        continue
                    seen.add(vid)
                    is_rvc = bool(isinstance(meta, dict) and meta.get("special"))
                    label = (meta.get("name") if isinstance(meta, dict) else vid) or vid
                    parsed_entries.append(
                        {
                            "id": vid,
                            "name": redact_text(str(label)[:80]),
                            "engine": "rvc" if is_rvc else "kokoro",
                            "category": "special_rvc" if is_rvc else "profiles",
                            "lang": "en-US",
                            "is_rvc": is_rvc,
                        }
                    )
            if isinstance(kokoro, list):
                for raw_id in kokoro:
                    vid = redact_text(str(raw_id)[:64])
                    if vid in seen:
                        continue
                    seen.add(vid)
                    parsed_entries.append(
                        {
                            "id": vid,
                            "name": vid,
                            "engine": "kokoro",
                            "category": "kokoro",
                            "lang": "en-US",
                            "is_rvc": False,
                        }
                    )
            raw_total = len(parsed_entries)
            parsed_entries = parsed_entries[:MAX_VOICES]

        self._audit.record(
            "adapter.kayock_voice.voices",
            outcome="healthy",
            details={"mode": mode, "count": len(parsed_entries)},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "mode": mode,
            "source": url,
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "untrusted_data": True,
            "voices": parsed_entries,
            "categories": _categorize_voices(parsed_entries),
            "total_count": raw_total,
            "truncated": raw_total > MAX_VOICES,
            "error": None,
        }

    def _build_speech_request(
        self, mode: str, base: str, cleaned_text: str, selected_voice: str, selected_speed: float
    ) -> tuple[str, dict[str, Any]]:
        if mode == "openai_adapter":
            return f"{base}/v1/audio/speech", {
                "model": "tts-1",
                "input": cleaned_text,
                "voice": selected_voice,
                "response_format": "wav",
                "speed": selected_speed,
            }
        if selected_voice in NATIVE_PROFILE_IDS:
            return f"{base}/speak", {
                "text": cleaned_text,
                "profile": selected_voice,
                "speed": selected_speed,
            }
        return f"{base}/speak", {
            "text": cleaned_text,
            "voice": selected_voice,
            "speed": selected_speed,
        }

    async def _post_synthesize_wav(
        self,
        *,
        mode: str,
        base: str,
        cleaned_text: str,
        selected_voice: str,
        selected_speed: float,
    ) -> tuple[bytes | None, dict[str, Any]]:
        url, body = self._build_speech_request(
            mode, base, cleaned_text, selected_voice, selected_speed
        )
        synth_timeout = max(10.0, min(self._config.timeout_seconds * 10.0, 60.0))
        started = time.monotonic()
        try:
            async with self._build_client(base, synth_timeout) as client:
                async with client.stream("POST", url, json=body) as resp:
                    if 300 <= resp.status_code < 400:
                        return None, {
                            "status": "malformed",
                            "engine": "kayock-voice",
                            "mode": mode,
                            "voice": selected_voice,
                            "simulated": False,
                            "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                            "error": f"HTTP redirects disallowed (HTTP {resp.status_code})",
                        }
                    if resp.status_code != 200:
                        raw_err = await resp.aread()
                        msg = redact_text(raw_err.decode("utf-8", errors="ignore")[:240])
                        return None, {
                            "status": "unavailable",
                            "engine": "kayock-voice",
                            "mode": mode,
                            "voice": selected_voice,
                            "simulated": False,
                            "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                            "error": msg or f"Kayock Voice HTTP {resp.status_code}",
                        }
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes(chunk_size=32768):
                        total += len(chunk)
                        if total > MAX_AUDIO_RESPONSE_BYTES:
                            return None, {
                                "status": "malformed",
                                "engine": "kayock-voice",
                                "mode": mode,
                                "voice": selected_voice,
                                "simulated": False,
                                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                                "error": (
                                    f"Audio response exceeded {MAX_AUDIO_RESPONSE_BYTES} bytes"
                                ),
                            }
                        chunks.append(chunk)
                    audio = b"".join(chunks)
        except httpx.TimeoutException:
            return None, {
                "status": "unreachable",
                "engine": "kayock-voice",
                "mode": mode,
                "voice": selected_voice,
                "simulated": False,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "error": f"Synthesis timed out after {synth_timeout}s",
            }
        except (httpx.RequestError, OSError) as exc:
            return None, {
                "status": "unreachable",
                "engine": "kayock-voice",
                "mode": mode,
                "voice": selected_voice,
                "simulated": False,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "error": f"Connection failed: {type(exc).__name__}",
            }

        if not _validate_wav_bytes(audio):
            return None, {
                "status": "malformed",
                "engine": "kayock-voice",
                "mode": mode,
                "voice": selected_voice,
                "simulated": False,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
                "error": "Kayock Voice returned invalid or non-WAV audio payload",
            }

        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        return audio, {
            "status": "ok",
            "engine": "kayock-voice",
            "mode": mode,
            "voice": selected_voice,
            "speed": selected_speed,
            "simulated": False,
            "latency_ms": latency_ms,
            "error": None,
        }

    async def synthesize_wav(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float | None = None,
        consent_granted: bool = False,
        mode_override: str | None = None,
        base_url_override: str | None = None,
    ) -> tuple[bytes | None, dict[str, Any]]:
        """Synthesize WAV audio via Kayock Voice ONLY with explicit consent."""
        if not consent_granted:
            self._audit.record("adapter.kayock_voice.synthesize", outcome="denied_no_consent")
            raise PolicyViolationError(
                "Explicit playback consent is required before Kayock Voice synthesis"
            )

        cleaned_text = validate_tts_text(text)
        selected_voice = validate_voice_id(voice, self._config.kayock_voice_default_voice)
        selected_speed = float(speed if speed is not None else self._config.kayock_voice_speed)
        if not (0.5 <= selected_speed <= 2.0):
            raise PolicyViolationError("Speech speed must be between 0.5 and 2.0")

        mode, base = self._resolve_target(mode_override, base_url_override)

        if self._config.mode == "simulated":
            self._audit.record(
                "adapter.kayock_voice.synthesize",
                outcome="simulated",
                details={"voice": selected_voice, "char_count": len(cleaned_text)},
            )
            return _make_wav_silence_bytes(), {
                "status": "simulated",
                "engine": "kayock-voice",
                "mode": mode,
                "voice": selected_voice,
                "speed": selected_speed,
                "simulated": True,
                "latency_ms": 0.0,
                "error": None,
            }

        audio, meta = await self._post_synthesize_wav(
            mode=mode,
            base=base,
            cleaned_text=cleaned_text,
            selected_voice=selected_voice,
            selected_speed=selected_speed,
        )
        fallback_from: str | None = None
        if (
            audio is None
            and selected_voice in PIPER_TREK_IDS
            and selected_voice != DEFAULT_KOKORO_FALLBACK_VOICE
            and meta.get("status") == "unavailable"
            and "piper" in str(meta.get("error") or "").lower()
        ):
            retry_audio, retry_meta = await self._post_synthesize_wav(
                mode=mode,
                base=base,
                cleaned_text=cleaned_text,
                selected_voice=DEFAULT_KOKORO_FALLBACK_VOICE,
                selected_speed=selected_speed,
            )
            if retry_audio is not None:
                fallback_from = selected_voice
                audio = retry_audio
                meta = {**retry_meta, "fallback_from_voice": selected_voice}

        if audio is None:
            return None, meta

        audit_details: dict[str, Any] = {
            "mode": mode,
            "voice": meta["voice"],
            "bytes": len(audio),
            "latency_ms": meta["latency_ms"],
        }
        if fallback_from is not None:
            audit_details["fallback_from_voice"] = fallback_from
        self._audit.record(
            "adapter.kayock_voice.synthesize",
            outcome="ok",
            details=audit_details,
        )
        return audio, meta
