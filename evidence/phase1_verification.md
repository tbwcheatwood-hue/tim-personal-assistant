# Phase 1 Verification Report — Gemini API Orchestrator & Tauri v2 Desktop Shell

- **Branch:** `phase-1-desktop-assistant` (branched from `main` `c7dc6def9800`)
- **Version:** `0.1.0` (`VERSION == pyproject.toml == bridge.version.get_version()`)
- **Host OS:** `Ubuntu 26.04.1 LTS (x86_64)` on `livingroom-MS-7E51`
- **Python / Runtime:** `Python 3.14.4` (`.venv`), `google-genai 3.7.0`, `keyring 25.7.0`, `starlette 1.10.0`, `uvicorn 0.55.0`
- **Desktop Toolchain:** `rustc 1.100.1`, `cargo 1.100.1`, `node v24.22.3`, `npm 11.19.1`, `tauri 2.13.0` (`webkit2gtk-4.1` `2.52.6`)

---

## 1. Python Test Suite (Normal, Reverse, Seeded Random)

All tempfiles were routed to repo-local `.tmp_build` (`TMPDIR`) due to `/tmp` tmpfs quota limits and removed afterward.

| Order | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Normal** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --basetemp="$PWD/.tmp_build/norm"` | `62 passed, 1 skipped in 6.96s` | `0` |
| **Reverse** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --reverse --basetemp="$PWD/.tmp_build/rev"` | `62 passed, 1 skipped in 9.32s` | `0` |
| **Seeded Random (`20261205`)** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider --randomly-seed=20261205 --basetemp="$PWD/.tmp_build/rand"` | `62 passed, 1 skipped in 6.86s` | `0` |

### Coverage Split: Simulated / Mocked vs. Live Integration
- **Baseline Suite (52 tests):** 50 simulated/loopback-fault unit tests + 2 live `stdio` MCP integration tests against real LM Studio (`http://127.0.0.1:1234`).
- **New Phase 1 Unit Tests (9 tests — Mocked / In-Process ASGI):**
  - `tests/unit/test_orchestrator.py` (5 tests): Mocked `google-genai` Interactions API streaming + tool continuation (`previous_interaction_id` & interaction-scoped `tools`/`system_instruction`), mocked LM Studio SSE streaming + tool calling, operator-tool exclusion (`approve_proposal`, `execute`, `kill_switch` blocked), pending-only `memory_propose` / `action_preview`, missing `GEMINI_API_KEY` error handling, and secret redaction.
  - `tests/unit/test_desktop_api.py` (4 tests): Loopback `Host` validation (`403`), missing/bad bearer token (`401`), memory proposal diff & approve/reject, live `RuntimeSafetyState` (`read_only_mode`, `actions_enabled`, `kill_switch`) + `action_approvals` lifecycle, and SSE `/api/chat/stream`.
- **New Phase 1 Integration Tests (2 tests — Real Subprocess / Live Service):**
  - `tests/integration/test_desktop_api_live.py::test_live_desktop_api_subprocess_health_models_and_shutdown`: **PASSED** — spawns `python -m bridge.desktop_api --host 127.0.0.1 --port <free> --token-stdin`, verifies `/internal/health`, `/api/status`, live LM Studio inventory cross-check against `http://127.0.0.1:1234/api/v0/models`, clean `stdout`, and `SIGTERM` shutdown.
  - `tests/integration/test_desktop_api_live.py::test_live_gemini_api_tool_call_when_key_configured`: **SKIPPED** (`GEMINI_API_KEY / GOOGLE_API_KEY not configured in session`).

---

## 2. Static Analysis, Type Checking & Security Scanners

| Check | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Ruff** | `.venv/bin/ruff check --no-cache src tests scripts` | `All checks passed!` | `0` |
| **Bandit (`src/`)** | `.venv/bin/bandit -r src -q` | `0` issues | `0` |
| **Bandit (`src/ + scripts/`, Medium/High)** | `.venv/bin/bandit -r src scripts -ll -q` | `0` Medium/High issues | `0` |
| **Mypy** | `.venv/bin/mypy src scripts --ignore-missing-imports` | `Success: no issues found in 23 source files` | `0` |
| **pip-audit** | `.venv/bin/pip-audit --local` | `No known vulnerabilities found` (local `tim-mcp-bridge 0.1.0` skipped as expected) | `0` |
| **Repo Security Audit** | `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py` | `0` findings (`AUD-TAURI-CSP`, `AUD-TAURI-CAPS`, AST/stdout/shell/secret/version checks clean) | `0` |

---

## 3. Tauri v2 Desktop Frontend & Rust Host Verification

| Check | Exact Command | Result | Exit Code |
|---|---|---|---|
| **TypeScript Check** | `cd desktop && npm run typecheck` | `tsc --noEmit` clean | `0` |
| **Vitest UI Suite** | `cd desktop && TMPDIR="$PWD/../.tmp_build" npm test` | `2 passed` (`App.test.tsx`: streaming chat + tool card + `untrusted_data` badge + approval diff/action + SafetyBar kill-switch) | `0` |
| **Vite Production Bundle** | `cd desktop && TMPDIR="$PWD/../.tmp_build" npm run build` | `dist/index.html`, CSS, and JS built cleanly (`37 modules`) | `0` |
| **Rust Unit & Sidecar Test** | `cd desktop/src-tauri && cargo test` | `2 passed; 0 failed` (`test_pick_port_and_generate_token`, `test_bridge_manager_lifecycle_real_desktop_api` spawning real `bridge.desktop_api`) | `0` |
| **Rust Native Binary Build** | `cd desktop/src-tauri && cargo build` | `Finished dev profile` with `0` warnings | `0` |
