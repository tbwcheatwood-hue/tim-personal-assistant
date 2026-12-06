"""Unit tests for Stage 05 local Voice Pipeline (RMS VAD, STT, TTS preview/consent, actions)."""

from __future__ import annotations

import array
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from bridge.actions import ActionDeniedError, ControlledActionController
from bridge.adapters.registry import create_default_registry
from bridge.adapters.voice import VoiceAdapter
from bridge.dashboard import collect_dashboard_status
from bridge.desktop_api import DesktopBridgeContext, create_desktop_app
from bridge.policy import BridgeConfig, PolicyViolationError
from bridge.voice.audio import compute_rms_16bit, pcm_to_wav_bytes, trim_silence_vad
from bridge.voice.stt import STTService
from bridge.voice.tts import TTSService, validate_tts_text


def _pcm_silence(samples: int) -> bytes:
    return bytes(samples * 2)


def _pcm_tone(samples: int, amplitude: int = 8000) -> bytes:
    arr = array.array("h", [amplitude if i % 2 == 0 else -amplitude for i in range(samples)])
    return arr.tobytes()


def test_rms_vad_trims_silence_and_detects_speech() -> None:
    silent = _pcm_silence(3200)
    assert compute_rms_16bit(silent) == 0.0
    trimmed_silent, detected_silent = trim_silence_vad(silent)
    assert detected_silent is False
    assert trimmed_silent == b""

    # 1s silence + 0.3s speech + 1s silence (at 16kHz)
    mixed = _pcm_silence(16000) + _pcm_tone(4800) + _pcm_silence(16000)
    trimmed, detected = trim_silence_vad(mixed)
    assert detected is True
    assert 0 < len(trimmed) < len(mixed)

    wav_bytes = pcm_to_wav_bytes(trimmed)
    assert wav_bytes[:4] == b"RIFF"


@pytest.mark.asyncio
async def test_stt_service_simulated_mocked_whisper_and_redaction(tmp_path: Path) -> None:
    sim_cfg = BridgeConfig(mode="simulated", audit_log_path=tmp_path / "audit.jsonl")
    sim_stt = STTService(sim_cfg)
    st = await sim_stt.start_recording()
    assert st["recording"] is True
    assert st["simulated"] is True
    res = await sim_stt.stop_and_transcribe()
    assert res["untrusted_data"] is True
    assert res["simulated"] is True

    # Real mode with injected transcriber verifies WAV validation + secret redaction
    live_cfg = BridgeConfig(mode="live", audit_log_path=tmp_path / "audit.jsonl")
    live_stt = STTService(
        live_cfg,
        transcriber=lambda _wav: {
            "text": "Use Bearer secret-token-1234567890 to test",
            "language": "en",
            "duration": 0.5,
        },
    )
    wav_ok = pcm_to_wav_bytes(_pcm_tone(1600))
    t_res = await live_stt.transcribe_wav(wav_ok)
    assert t_res["status"] == "ok"
    assert t_res["untrusted_data"] is True
    assert "secret-token-1234567890" not in t_res["text"]
    assert "[REDACTED]" in t_res["text"]

    with pytest.raises(PolicyViolationError, match="Invalid WAV"):
        await live_stt.transcribe_wav(b"not-a-wav")


@pytest.mark.asyncio
async def test_tts_stage05_preview_first_consent_mute_and_stop(tmp_path: Path) -> None:
    with pytest.raises(PolicyViolationError, match="Secret-like"):
        validate_tts_text("token=sk-SecretTokenValue1234567890")

    played_texts: list[str] = []

    async def fake_synth(text: str) -> dict[str, object]:
        played_texts.append(text)
        return {"played": True, "status": "played", "engine": "mock"}

    cfg = BridgeConfig(mode="live", audit_log_path=tmp_path / "audit.jsonl")
    tts = TTSService(cfg, synthesizer=fake_synth)

    # Preview never plays audio
    prev = tts.preview("System health is green.")
    assert prev["status"] == "preview_ready"
    assert prev["playback_allowed"] is False
    assert prev["consent_required"] is True
    assert played_texts == []

    # Speaking without consent is denied
    with pytest.raises(PolicyViolationError, match="consent"):
        await tts.speak_preview(prev["preview_id"], consent_granted=False)
    assert played_texts == []

    # Speaking when muted is suppressed
    muted_res = await tts.speak_preview(prev["preview_id"], consent_granted=True, muted=True)
    assert muted_res["played"] is False
    assert muted_res["status"] == "muted"
    assert played_texts == []

    # Explicit consent + unmuted plays once
    ok_res = await tts.speak_preview(prev["preview_id"], consent_granted=True, muted=False)
    assert ok_res["played"] is True
    assert played_texts == ["System health is green."]

    stop_res = await tts.stop()
    assert stop_res["stopped"] is True


@pytest.mark.asyncio
async def test_voice_adapter_and_removability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sim_adapter = VoiceAdapter(BridgeConfig(mode="simulated"))
    caps = await sim_adapter.get_capabilities()
    assert caps["status"] == "healthy"
    assert caps["preview_first_required"] is True
    assert caps["auto_submit_stt_default"] is False
    prev = await sim_adapter.tts_preview("Hello Tim")
    assert prev["consent_required"] is True

    monkeypatch.setenv("BRIDGE_DISABLED_ADAPTERS", "voice")
    reg = create_default_registry()
    assert not reg.has("voice")
    dash = await collect_dashboard_status(BridgeConfig(mode="simulated"), registry=reg)
    assert all(not p["tool"].startswith("voice_") for p in dash["tool_permissions"])


def test_voice_speak_text_controlled_action_and_desktop_api(tmp_path: Path) -> None:
    spoken: list[str] = []
    ro_cfg = BridgeConfig(
        mode="simulated",
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    ctrl = ControlledActionController(
        tmp_path / "actions.db",
        config=ro_cfg,
        tts_runner=lambda txt: (spoken.append(txt) or {"played": True, "engine": "mock"}),
    )
    prev = ctrl.preview(
        action_name="voice_speak_text",
        args={"text": "Approved briefing ready."},
        actor_id="assistant",
    )
    apr = ctrl.approve(prev["approval_id"], approved_by="tim")
    with pytest.raises(ActionDeniedError, match="read-only"):
        ctrl.execute(
            approval_id=prev["approval_id"],
            token=apr["token"],
            action_name="voice_speak_text",
            args=prev["args"],
            actor_id="assistant",
            idempotency_key="idem-voice-ro",
        )
    assert spoken == []

    rw_cfg = BridgeConfig(
        mode="simulated",
        read_only_mode=False,
        actions_enabled=True,
        kill_switch=False,
        memory_db_path=tmp_path / "mem.db",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    ctrl.update_config(rw_cfg)
    ok = ctrl.execute(
        approval_id=prev["approval_id"],
        token=apr["token"],
        action_name="voice_speak_text",
        args=prev["args"],
        actor_id="assistant",
        idempotency_key="idem-voice-ok",
    )
    assert ok["executed"] is True
    assert spoken == ["Approved briefing ready."]

    # Desktop API /api/voice/* endpoints
    token = "c" * 64
    ctx = DesktopBridgeContext(base_config=ro_cfg, bearer_token=token)
    client = TestClient(create_desktop_app(ctx), base_url="http://127.0.0.1:8766")
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/voice/status").status_code == 401
    vs = client.get("/api/voice/status", headers=headers)
    assert vs.status_code == 200
    assert vs.json()["muted"] is False
    assert vs.json()["tts_consent"] is False

    assert client.post("/api/voice/stt/start", headers=headers, json={}).status_code == 200
    stt_res = client.post("/api/voice/stt/stop", headers=headers, json={})
    assert stt_res.status_code == 200
    assert stt_res.json()["untrusted_data"] is True

    prev_resp = client.post(
        "/api/voice/tts/preview", headers=headers, json={"text": "Preview first"}
    )
    assert prev_resp.status_code == 200
    pid = prev_resp.json()["preview_id"]

    # Play denied without consent
    denied_play = client.post(
        "/api/voice/tts/play",
        headers=headers,
        json={"preview_id": pid, "consent_granted": False},
    )
    assert denied_play.status_code == 403

    ok_play = client.post(
        "/api/voice/tts/play",
        headers=headers,
        json={"preview_id": pid, "consent_granted": True},
    )
    assert ok_play.status_code == 200
    assert ok_play.json()["played"] is True

    stop_resp = client.post("/api/voice/tts/stop", headers=headers, json={"mute": True})
    assert stop_resp.status_code == 200
    assert stop_resp.json()["muted"] is True
