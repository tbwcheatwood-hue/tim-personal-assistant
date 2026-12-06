# Phase 4 Verification Report — Cross-Platform Local Voice Pipeline (STT & TTS)

- **Branch:** `phase-4-voice-pipeline` (branched from `phase-3-calendar-tasks` `813ab6919ed3`)
- **Version:** `0.1.0`
- **Optional Dependencies (`[project.optional-dependencies] voice`):**
  - `faster-whisper 1.2.1`
  - `piper-tts 1.9.0`
  - `sounddevice 0.5.6`
  - `numpy 2.5.5`
- **Host Audio Environment Observed:**
  - `sounddevice` raises `OSError: PortAudio library not found` on host (no `libportaudio2` installed).
  - Native PipeWire (`pw-record`, `pw-play`), ALSA (`arecord`, `aplay`), and Speech Dispatcher (`spd-say`) detected and wired cleanly as cross-platform Linux backends alongside `sounddevice`/WASAPI for Windows.

---

## 1. Python Test Suite (Normal, Reverse, Seeded Random)

Tempfiles were routed to repo-local `.tmp_build` (`TMPDIR`) and cleaned up afterward.

| Order | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Normal** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --basetemp="$PWD/.tmp_build/norm"` | `83 passed, 1 skipped in 9.76s` | `0` |
| **Reverse** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --reverse --basetemp="$PWD/.tmp_build/rev"` | `83 passed, 1 skipped in 12.06s` | `0` |
| **Seeded Random (`20261205`)** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider --randomly-seed=20261205 --basetemp="$PWD/.tmp_build/rand"` | `83 passed, 1 skipped in 12.88s` | `0` |

### Coverage Split: Simulated / Mocked vs. Live Integration
- **Baseline + Phases 1–3 Suite (79 tests):** 78 passed, 1 skipped (`test_live_gemini_api_tool_call_when_key_configured` skipped due to unset `GEMINI_API_KEY`).
- **New Phase 4 Unit Tests (5 tests in `tests/unit/test_voice_pipeline.py` — Mocked/Simulated Engines & In-Process ASGI):**
  - Pure-Python RMS VAD (`compute_rms_16bit`, `trim_silence_vad`) + WAV framing (`pcm_to_wav_bytes`).
  - `STTService` simulated mode + mocked `transcriber` WAV validation, secret redaction, `untrusted_data: True` framing, and invalid WAV rejection.
  - `TTSService` Stage 05 enforcement: `preview()` never plays audio, rejects secret-like text, `speak_preview(..., consent_granted=False)` denied, `muted=True` suppresses playback, explicit consent plays once, `stop()` halts playback.
  - `VoiceAdapter` capabilities & independent removal (`BRIDGE_DISABLED_ADAPTERS=voice`).
  - `ControlledActionController` `voice_speak_text` action + Desktop API `/api/voice/*` endpoints (`401` unauthenticated, `403` missing consent, simulated STT & TTS preview/play/stop).
- **Live MCP Discovery Update (`tests/integration/test_mcp_stdio_live.py`):** **PASSED** — verified `voice_capabilities` and `voice_tts_preview` exposed over real `stdio` MCP. *(Note: Live microphone/Whisper/Piper model downloads were not triggered in automated tests; Whisper/Piper execution is verified via injected mock engines while backend detection runs against the real host.)*

---

## 2. Static Analysis, Security Scanners & Desktop Verification

| Check | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Ruff** | `.venv/bin/ruff check --no-cache src tests scripts` | `All checks passed!` | `0` |
| **Bandit (`src/`)** | `.venv/bin/bandit -r src -q` | `0` issues | `0` |
| **Bandit (`src/ + scripts/`, Medium/High)** | `.venv/bin/bandit -r src scripts -ll -q` | `0` Medium/High issues | `0` |
| **Mypy** | `.venv/bin/mypy src scripts --ignore-missing-imports` | `Success: no issues found in 30 source files` | `0` |
| **pip-audit** | `.venv/bin/pip-audit --local` | `No known vulnerabilities found` | `0` |
| **Repo Security Audit** | `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py` | `0` findings | `0` |
| **Desktop Typecheck, Vitest & Vite Build** | `cd desktop && npm run typecheck && npm test && npm run build` | `3 passed` (including STT draft population + TTS preview-first/play/stop test), `37 modules` built | `0` |
| **Rust Unit & Sidecar Test + Build** | `cd desktop/src-tauri && cargo test && cargo build` | `2 passed; 0 failed`, `0` warnings | `0` |
