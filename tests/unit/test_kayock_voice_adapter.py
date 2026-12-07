"""Unit & fault-injection tests for the Kayock Voice adapter and Desktop API routes."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from bridge.adapters.kayock_voice import KayockVoiceAdapter
from bridge.adapters.registry import create_default_registry
from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.policy import BridgeConfig, PolicyViolationError
from bridge.settings_store import SettingsStore


def _sample_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"\x01\x00" * 1000)
    return buf.getvalue()


def _make_config(tmp_path: Path, **overrides: object) -> BridgeConfig:
    kwargs: dict[str, object] = {
        "mode": "live",
        "memory_db_path": tmp_path / "mem.db",
        "audit_log_path": tmp_path / "audit.jsonl",
    }
    kwargs.update(overrides)
    return BridgeConfig(**kwargs)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_kayock_voice_discovery_and_synthesis_openai_adapter(tmp_path: Path) -> None:
    wav_payload = _sample_wav_bytes()
    captured: list[tuple[str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, request.url.path, request.content))
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "adapter": "ok",
                    "kayock_voice": {
                        "status": "ok",
                        "engine": "kokoro+rvc",
                        "kokoro_voice_count": 54,
                        "profiles": ["father_fox", "eve"],
                        "special_voices": ["batman"],
                    },
                },
            )
        if request.url.path == "/v1/voices":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {
                            "voice": "picard",
                            "name": "Captain Picard",
                            "engine": "piper",
                            "lang": "en-US",
                        },
                        {
                            "voice": "batman",
                            "name": "Batman",
                            "engine": "rvc",
                            "lang": "en-US",
                        },
                        {
                            "voice": "father_fox",
                            "name": "father_fox",
                            "engine": "kokoro",
                            "lang": "en-US",
                        },
                        {
                            "voice": "af_heart",
                            "name": "af_heart",
                            "engine": "kokoro",
                            "lang": "en-US",
                        },
                    ],
                },
            )
        if request.url.path == "/v1/audio/speech":
            return httpx.Response(
                200, content=wav_payload, headers={"content-type": "audio/wav"}
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cfg = _make_config(tmp_path, kayock_voice_mode="openai_adapter")
    adapter = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False
        ),
    )

    health = await adapter.check_health()
    assert health["status"] == "healthy"
    assert health["engines"] == {"kokoro": True, "piper": True, "rvc": True}
    assert health["kokoro_voice_count"] == 54

    voices = await adapter.list_voices()
    assert voices["status"] == "healthy"
    assert [v["id"] for v in voices["categories"]["piper"]] == ["picard"]
    assert [v["id"] for v in voices["categories"]["special_rvc"]] == ["batman"]
    assert [v["id"] for v in voices["categories"]["profiles"]] == ["father_fox"]
    assert [v["id"] for v in voices["categories"]["kokoro"]] == ["af_heart"]

    audio, meta = await adapter.synthesize_wav(
        "Shields up.", voice="picard", speed=1.1, consent_granted=True
    )
    assert audio == wav_payload
    assert meta["status"] == "ok"
    assert meta["voice"] == "picard"
    speech_req = json.loads(captured[-1][2].decode("utf-8"))
    assert speech_req == {
        "model": "tts-1",
        "input": "Shields up.",
        "voice": "picard",
        "response_format": "wav",
        "speed": 1.1,
    }


@pytest.mark.asyncio
async def test_kayock_voice_native_mode_discovery_and_profile_routing(tmp_path: Path) -> None:
    wav_payload = _sample_wav_bytes()
    speak_bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/voices":
            return httpx.Response(
                200,
                json={
                    "profiles": {
                        "father_fox": {"name": "father_fox", "voice": "am_adam", "speed": 0.92}
                    },
                    "kokoro": ["am_adam", "af_heart"],
                    "special": {"darth_vader": {"name": "Darth Vader"}},
                },
            )
        if request.url.path == "/speak":
            speak_bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, content=wav_payload)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cfg = _make_config(
        tmp_path,
        kayock_voice_mode="native",
        kayock_voice_base_url="https://127.0.0.1:8766",
    )
    adapter = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False
        ),
    )

    voices = await adapter.list_voices()
    assert voices["status"] == "healthy"
    assert len(voices["categories"]["piper"]) == 3
    assert [v["id"] for v in voices["categories"]["special_rvc"]] == ["darth_vader"]
    assert [v["id"] for v in voices["categories"]["profiles"]] == ["father_fox"]

    audio_prof, _ = await adapter.synthesize_wav(
        "Status nominal", voice="father_fox", speed=0.92, consent_granted=True
    )
    assert audio_prof == wav_payload
    assert speak_bodies[-1] == {"text": "Status nominal", "profile": "father_fox", "speed": 0.92}

    audio_rvc, _ = await adapter.synthesize_wav(
        "Engage", voice="darth_vader", speed=1.0, consent_granted=True
    )
    assert audio_rvc == wav_payload
    assert speak_bodies[-1] == {"text": "Engage", "voice": "darth_vader", "speed": 1.0}


@pytest.mark.asyncio
async def test_kayock_voice_faults_validation_and_consent_gate(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)

    with pytest.raises(PolicyViolationError, match="Explicit playback consent"):
        await KayockVoiceAdapter(cfg).synthesize_wav("No consent", consent_granted=False)

    with pytest.raises(PolicyViolationError, match="exceeds 1000"):
        await KayockVoiceAdapter(cfg).synthesize_wav("x" * 1001, consent_granted=True)

    with pytest.raises(PolicyViolationError, match="not an allowed"):
        BridgeConfig(mode="live", kayock_voice_base_url="https://evil.example:8768")

    def unreachable_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    offline = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(unreachable_handler)
        ),
    )
    res_offline = await offline.check_health()
    assert res_offline["status"] == "unreachable"

    def timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out")

    timed_out = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)),
    )
    res_timeout = await timed_out.list_voices()
    assert res_timeout["status"] == "unreachable"

    malformed = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"{bad-json"))
        ),
    )
    assert (await malformed.check_health())["status"] == "malformed"

    non_wav = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, content=b"NOT_A_WAV_FILE")
            )
        ),
    )
    wav_data, meta = await non_wav.synthesize_wav("Hello", consent_granted=True)
    assert wav_data is None
    assert meta["status"] == "malformed"


def test_kayock_voice_desktop_api_preview_first_and_kill_switch(tmp_path: Path) -> None:
    cfg = BridgeConfig(
        mode="simulated",
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    token = "k" * 64
    ctx = DesktopBridgeContext(
        base_config=cfg,
        bearer_token=token,
        settings_store=SettingsStore(tmp_path / "settings.json"),
    )
    client = TestClient(create_desktop_app(ctx), base_url="http://127.0.0.1:8766")
    headers = {"Authorization": f"Bearer {token}"}

    st = client.get("/api/kayock-voice/status", headers=headers)
    assert st.status_code == 200
    assert st.json()["simulated"] is True

    vs = client.get("/api/kayock-voice/voices", headers=headers)
    assert vs.status_code == 200
    assert len(vs.json()["categories"]["piper"]) >= 1

    # Stage 05 preview-first is active by default: stages preview instead of playing
    prev = client.post(
        "/api/kayock-voice/preview-speak",
        headers=headers,
        json={"text": "Bridge status check.", "voice": "picard", "speed": 1.0},
    )
    assert prev.status_code == 200
    assert prev.json()["status"] == "preview_ready"
    assert prev.json()["playback_allowed"] is False

    # Kill switch blocks playback/preview immediately server-side
    client.post("/api/safety", headers=headers, json={"kill_switch": True, "actor": "tim"})
    halted = client.post(
        "/api/kayock-voice/preview-speak",
        headers=headers,
        json={"text": "Halted", "consent_granted": True},
    )
    assert halted.status_code == 403

    # Adapter registry can independently remove kayock-voice
    reg = create_default_registry(disabled={"kayock-voice"})
    assert reg.has("kayock-voice") is False


@pytest.mark.asyncio
async def test_kayock_voice_piper_missing_falls_back_to_kokoro_profile(tmp_path: Path) -> None:
    wav_payload = _sample_wav_bytes()
    requested_voices: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/audio/speech":
            body = json.loads(request.content.decode("utf-8"))
            voice_id = str(body.get("voice", ""))
            requested_voices.append(voice_id)
            if voice_id == "picard":
                return httpx.Response(
                    502,
                    json={
                        "error": {
                            "message": "Piper Python missing: /opt/kayock-voice/piper/.venv/bin/python",
                            "type": "server_error",
                            "code": 502,
                        }
                    },
                )
            if voice_id == "father_fox":
                return httpx.Response(200, content=wav_payload)
        return httpx.Response(404)

    cfg = _make_config(tmp_path, kayock_voice_mode="openai_adapter")
    adapter = KayockVoiceAdapter(
        cfg,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False, trust_env=False
        ),
    )

    audio, meta = await adapter.synthesize_wav(
        "Fallback verification.", voice="picard", consent_granted=True
    )
    assert requested_voices == ["picard", "father_fox"]
    assert audio == wav_payload
    assert meta["status"] == "ok"
    assert meta["voice"] == "father_fox"
    assert meta["fallback_from_voice"] == "picard"
