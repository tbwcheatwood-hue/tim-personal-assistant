# Stage 9–10 Audit & Finding Ledger

## Cycle 1 — Initial Self-Audit
- **Candidate Audited Commit:** `7631cbde6437fd3e6ecf08df2a6accf6a6ae277e`
- **Rescan / Repair Commit:** `fe412748b1a017fdd5cac74083106249607569e2`
- **Tools Executed:**
  - `.venv/bin/ruff check src tests scripts` (exit `0`, 0 errors)
  - `.venv/bin/python scripts/security_audit.py` (31 tracked files scanned, 0 findings on rescan)
- **Unavailable External Scanners (Explicitly Recorded):** `bandit` (not installed), `pip-audit` (not installed)
- **External Config Integrity Check:** `~/.lmstudio/mcp.json` untouched (`server_count: 0`), `~/.gemini/` untouched.

| ID | Severity | Affected Commit | Reproduction | Fix Commit | Regression Test | Evidence Path | State |
|---|---|---|---|---|---|---|---|
| F-001 | Low | `7631cbd` | `MemoryService.search("ns", "%")` matched non-percent values via unescaped SQLite `LIKE` wildcards (`count=1`) | `fe41274` | `tests/unit/test_memory.py::test_search_escapes_like_wildcards` | `evidence/audit_ledger.md` | verified |
| F-002 | Medium | `7631cbd` | `BRIDGE_MODE=bogus` caused `bridge_capabilities()` to raise unhandled `PolicyViolationError` | `fe41274` | `tests/unit/test_policy.py::test_server_handles_invalid_env_config_without_unhandled_crash` | `evidence/audit_ledger.md` | verified |
| F-003 | Low | `7631cbd` | `SECRET_VALUE_PATTERNS` `\s*` matched across newlines in prose; dashboard `/api/status` lacked explicit JSON 500 guard | `fe41274` | `tests/unit/test_policy.py`, `tests/unit/test_dashboard.py` | `evidence/audit_ledger.md` | verified |

---

## Cycle 2 — Independent PDF-Referenced Audit & Stage 10 Repair/Rescan
- **Candidate Audited Commit:** `c4d1cac190dfd9caec917cc9e103dc5a9b0c52ae`
- **Stage 10 Repair Commits:** `9f1082d616eed074b9854d7ddb45e4b1551432b5` (`AUD-F01`–`AUD-F14`), `161ebcc5027b348bc093f694b7fc55c56884fb78` (`AUD-F15` `bandit`/`mypy` fixes)
- **Rescan Verification on `161ebcc`:**
  - `.venv/bin/ruff check --no-cache src tests scripts` (exit `0`, `All checks passed!`)
  - `.venv/bin/bandit -r src -q` (exit `0`, `0` issues)
  - `.venv/bin/bandit -r src scripts -ll -q` (exit `0`, `0` Medium/High issues)
  - `.venv/bin/pip-audit --local` (exit `0`, `No known vulnerabilities found`; local `tim-mcp-bridge 0.1.0` skipped as expected)
  - `.venv/bin/mypy src scripts --ignore-missing-imports` (exit `0`, `Success: no issues found in 16 source files`)
  - `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py` (exit `0`, `0` findings, `unavailable_external_tools: []`)
  - Multi-order `pytest` (with repo-local `.pytest_tmp` cleaned up afterward):
    - Full Suite Normal / Reverse / Seeded Random (`20261205`): `52 passed` in all 3 orders (exit `0`: `6.17s` / `5.81s` / `5.79s`)
  - Clean-dir release lifecycle rehearsal (`.venv/bin/python scripts/rehearse_lifecycle.py`): `31` manifest files verified, `50` unit/fault + `2` live integration passed from extracted tarball, SQLite persistence & functional checks verified post-rollback (exit `0`)
  - Real headless Firefox (`161.0.1` + `/snap/bin/geckodriver`) E2E dashboard check: live + disconnect/reconnect verified, `0` console/page errors.
  - Live Gemini CLI (`0.72.0`) verification: `gemini mcp list` (`Connected`), Stages 4–5 (`f107cc71-5376-4542-8de3-652d2e61b67e`), and Stage 6 memory acceptance across 3 restarts (`659583fd`, `13d54dc1`, `3701d902`).
- **Remaining Out-of-Scope / Unimplemented Areas:** Stage 8 remote Streamable HTTP profile (disabled by default; specification-only in `docs/operations.md`).

| ID | Severity | PDF Ref | Affected Commit | Reproduction | Fix Commit | Regression Test | Evidence Path | State |
|---|---|---|---|---|---|---|---|---|
| `AUD-F01` | High | Stage 7 | `c4d1cac` | `ControlledActionController.execute()` returned cached `executed=True` for any forged `approval_id`/`token`/`actor_id`/`args` sharing a prior `idempotency_key` | `9f1082d` | `tests/unit/test_actions.py::test_idempotent_replay_rejects_mismatched_actor_token_or_args` | `evidence/audit_ledger.md` | verified |
| `AUD-F02` | High | Stage 7 | `c4d1cac` | `preview()` directly returned signed execution `token` with `status='pending'` (self-approval bypass) and `reject()` accepted empty `actor_id` | `9f1082d` | `tests/unit/test_actions.py::test_preview_cannot_execute_without_separate_approval_and_reject_requires_actor` | `evidence/audit_ledger.md` | verified |
| `AUD-F03` | High | Stage 3 / Stage 9 | `c4d1cac` | `HTTP_PROXY=http://127.0.0.1:<port>` hijacked `bounded_http_get_json("http://127.0.0.1:9/v1/models")` because `httpx.AsyncClient` defaulted to `trust_env=True` | `9f1082d` | `tests/unit/test_policy.py::test_bounded_http_ignores_env_http_proxy` | `evidence/audit_ledger.md` | verified |
| `AUD-F04` | High | Stage 6 | `c4d1cac` | `MemoryService.propose(operation="delete", key="harmless_temp_note", record_id=<critical_id>)` queued spoofed key name and deleted target record on approval | `9f1082d` | `tests/unit/test_memory.py::test_update_and_delete_reject_mismatched_key_for_record_id` | `evidence/audit_ledger.md` | verified |
| `AUD-F05` | High | Stage 7 | `c4d1cac` | Dashboard `AuditLogger` only read in-process `deque` (missing `bridge.server` events) and `TOOL_PERMISSIONS` was hardcoded despite `actions_enabled=True` | `9f1082d` | `tests/unit/test_dashboard.py::test_dashboard_reflects_cross_process_audit_events_and_dynamic_permissions` | `evidence/audit_ledger.md` | verified |
| `AUD-F06` | High | Stages 4, 6, 7, 9, 11 | `c4d1cac` | `qualification_report.md` declared `PASS` despite untrusted/disabled `tim-lab` in Gemini CLI, zero browser tests, unavailable `bandit`/`pip-audit`, and misstated unit count (`27` vs `36`) | `161ebcc` (external gates closed) | `evidence/live_verification.md` (Gemini CLI `f107cc71`, `659583fd`, `13d54dc1`, `3701d902`; Firefox E2E; `bandit`/`pip-audit`/`mypy` clean) | `evidence/qualification_report.md` | verified |
| `AUD-F07` | Medium | Stage 6 | `c4d1cac` | `propose(source="sk-...")` persisted raw secrets; `restore_database(empty.db)` wiped memory schema; `#` in DB path broke `file:...` URI | `9f1082d` | `tests/unit/test_memory.py::test_source_rejects_secrets_restore_validates_schema_and_special_char_paths` | `evidence/audit_ledger.md` | verified |
| `AUD-F08` | Medium | Stage 3 | `c4d1cac` | `BRIDGE_MODE="Bearer ..."` returned unredacted secret in tool error; `lm_studio_models` error omitted schema fields; memory/model rejects lacked audit events | `9f1082d` | `tests/unit/test_policy.py::test_tool_errors_are_redacted_audited_and_schema_complete` | `evidence/audit_ledger.md` | verified |
| `AUD-F09` | Medium | Stages 3, 6, 11 | `c4d1cac` | `validate_loopback_url` accepted arbitrary base URL paths and non-editable `BridgeConfig.from_env()` defaulted `memory_db_path` inside `site-packages` parent | `9f1082d` | `tests/unit/test_policy.py::test_base_url_rejects_path_prefix_and_default_db_outside_site_packages` | `evidence/audit_ledger.md` | verified |
| `AUD-F10` | Medium | Stage 7 | `c4d1cac` | `start_dashboard_server(host="::1")` crashed with `gaierror` (`AF_INET`), lacked `Host` validation / security headers, and `refresh()` lacked in-flight guard | `9f1082d` | `tests/unit/test_dashboard.py::test_dashboard_ipv6_security_headers_and_host_validation` | `evidence/audit_ledger.md` | verified |
| `AUD-F11` | Medium | Stage 5 Gate | `c4d1cac` | Top-level `LMStudioAdapter` imports in `server.py` and `dashboard.py` crashed on startup if `lm_studio.py` was removed | `9f1082d` | `tests/unit/test_policy.py::test_bridge_starts_cleanly_with_zero_registered_adapters` | `evidence/audit_ledger.md` | verified |
| `AUD-F12` | Medium | Stages 11–12 | `c4d1cac` | `deployment_plan.md` relocated `.venv` via `mv` after `uv sync`; `rehearse_lifecycle.py` skipped integration tests & post-rollback functional checks | `9f1082d` | `scripts/rehearse_lifecycle.py` (executed post-rollback MCP, SQLite, dashboard, and integration verification) | `evidence/deployment_plan.md` | verified |
| `AUD-F13` | Low | Stage 5 | `c4d1cac` | `get_model_inventory()` truncated >100 models without `truncated` flag, left context lengths untyped, and omitted redaction on several string fields | `9f1082d` | `tests/unit/test_lm_studio_adapter.py::test_inventory_truncation_flag_type_validation_and_redaction` | `evidence/audit_ledger.md` | verified |
| `AUD-F14` | Low | Stages 3, 6, 9 | `c4d1cac` | `AuditLogger.record()` crashed on `stderr` `OSError` (observed `Errno 122`); `MemoryService` ran `_migrate()` write transaction on every read-only instance | `9f1082d` | `tests/unit/test_policy.py::test_audit_logger_survives_stderr_oserror`, `tests/unit/test_memory.py::test_readonly_queries_avoid_repeated_migrations` | `evidence/audit_ledger.md` | verified |
| `AUD-F15` | Medium | Stages 9–11 | `9f1082d` | `bandit` flagged `B310` (`urllib.request.urlopen` in `rehearse_lifecycle.py`) & `B101` (`assert` in `dashboard.py:104`); `mypy` flagged 6 errors in `server.py` (`ToolAnnotations` camelCase) & `memory_admin.py` | `161ebcc` | `.venv/bin/bandit -r src -q` (exit `0`), `.venv/bin/bandit -r src scripts -ll -q` (exit `0`), `.venv/bin/mypy src scripts --ignore-missing-imports` (exit `0`) | `evidence/audit_ledger.md` | verified |

## Coverage Classification (After `161ebcc`)
- **Reviewed & Tested:** `src/bridge/{__init__,version,policy_patterns,audit,policy,memory,memory_admin,actions,dashboard,server}.py`, `src/bridge/adapters/{__init__,registry,lm_studio}.py`, `.gemini/settings.json`, `scripts/{build_release,rehearse_lifecycle,security_audit}.py`, `docs/{architecture,operations,permissions}.md`, `tests/{unit,fault,integration}/*`.
- **Out of Scope (Disabled by Default):** Stage 8 remote Streamable HTTP profile (specification-only in `docs/operations.md`).

---

## Cycle 3 — Phase 1–4 Native Assistant Independent Stage 09 Audit & Repair/Rescan (`0.2.0`)
- **Candidate Audited Commit:** `36a6e58c77c2bcd1dfa84669b9f1649bf5b1e056` (`phase-4-voice-pipeline`, independent `research` subagent audit)
- **Repair & Qualification Branch:** `phase-5-audit-qualification` (`0.2.0`)
- **Severity Summary:** `0` Critical, `3` High (`AUD-P4-01`–`AUD-P4-03`), `9` Medium (`AUD-P4-04`–`AUD-P4-12`), `2` Low (`AUD-P4-13`–`AUD-P4-14`).

| ID | Severity | Area | Affected Commit | Issue Summary | Regression Test / Verification | Evidence Path | State |
|---|---|---|---|---|---|---|---|
| `AUD-P4-01` | High | Voice Audio | `36a6e58` | `AudioPlayer.play_wav()` held `self._lock` across blocking playback, deadlocking `AudioPlayer.stop()`; Windows `winsound` stop unimplemented | `tests/unit/test_voice_pipeline.py::test_audio_player_stop_interrupts_without_deadlock` | `src/bridge/voice/audio.py` | verified |
| `AUD-P4-02` | High | Desktop API / Voice | `36a6e58` | `voice_speak_text` executed outside `DesktopBridgeContext.tts` and ignored UI `voice_muted` toggle & loopback cancellation | `tests/unit/test_desktop_api.py::test_desktop_api_voice_consent_and_shared_tts_preview` | `src/bridge/desktop_api.py` | verified |
| `AUD-P4-03` | High | Actions / Desktop API & UI | `36a6e58` | `ControlledActionController.execute()` ran side effects inside the SQLite transaction, lacked atomic `'executing'` claim / `'failed'` error status, could run on event loop, and UI hid Dismiss on `approved` rows | `tests/unit/test_actions.py::test_execute_atomic_claim_and_failed_state_on_error`, `desktop/src/__tests__/App.test.tsx` | `src/bridge/actions.py`, `src/bridge/desktop_api.py`, `desktop/src/components/ApprovalQueue.tsx` | verified |
| `AUD-P4-04` | Medium | Desktop API / Voice | `36a6e58` | `voice_tts_play` allowed sticky `ctx.tts_consent` to override an explicit `consent_granted: false` request field | `tests/unit/test_desktop_api.py::test_desktop_api_voice_consent_and_shared_tts_preview` | `src/bridge/desktop_api.py` | verified |
| `AUD-P4-05` | Medium | Voice Audio | `36a6e58` | `AudioRecorder.start()` left `_active = True` on stream/subprocess failure, `sounddevice` ignored `max_seconds`, `_chunks` lacked thread lock, and VAD stop left recorder proc alive | `tests/unit/test_voice_pipeline.py::test_audio_recorder_cleanup_on_start_failure_and_max_bytes` | `src/bridge/voice/audio.py` | verified |
| `AUD-P4-06` | Medium | Voice TTS | `36a6e58` | `detect_tts_engine()` reported `"windows-sapi"` without an implementation and `_spd_proc` replacement lacked an `asyncio.Lock` | `tests/unit/test_voice_pipeline.py::test_detect_tts_engine_windows_without_piper_or_spd` | `src/bridge/voice/tts.py` | verified |
| `AUD-P4-07` | Medium | Orchestrator / Voice | `36a6e58` | `BridgeToolExecutor` `voice_tts_preview` created a throwaway `TTSService` so `preview_id` was not playable via `/api/voice/tts/play` | `tests/unit/test_desktop_api.py::test_desktop_api_voice_consent_and_shared_tts_preview` | `src/bridge/orchestrator/{tools,router}.py`, `src/bridge/desktop_api.py` | verified |
| `AUD-P4-08` | Medium | Voice STT | `36a6e58` | `_run_whisper_sync()` wrote raw WAV bytes to `tempfile.NamedTemporaryFile` instead of transcribing in memory via `io.BytesIO` | `tests/unit/test_voice_pipeline.py::test_stt_transcribe_uses_in_memory_bytesio` | `src/bridge/voice/stt.py` | verified |
| `AUD-P4-09` | Medium | Orchestrator / Gemini | `36a6e58` | `GeminiProvider` did not close sync stream or `genai.Client` on early consumer abort/completion | `tests/unit/test_orchestrator.py::test_gemini_provider_closes_stream_and_client_on_early_abort` | `src/bridge/orchestrator/gemini_provider.py` | verified |
| `AUD-P4-10` | Medium | Calendar & Actions | `36a6e58` | `CalendarTasksStore.update_task` / `actions.py` could not distinguish omitted `due_at` from explicit `due_at=None` | `tests/unit/test_calendar_tasks.py::test_update_task_preserves_and_clears_due_at` | `src/bridge/adapters/calendar_tasks.py`, `src/bridge/actions.py` | verified |
| `AUD-P4-11` | Medium | Desktop React UI | `36a6e58` | Async Tauri `listen()` promises in `App.tsx` could leak listeners if unmounted before resolution | `desktop/src/__tests__/App.test.tsx` (`handles approved actions dismiss controls and unmounts cleanly on delayed listeners`) | `desktop/src/App.tsx` | verified |
| `AUD-P4-12` | Medium | Tauri Rust IPC | `36a6e58` | `BridgeManager` lacked `lifecycle_lock` across `start`/`manual_restart`/`shutdown`/monitor, and 15s timeout was too short for STT/TTS/long actions | `desktop/src-tauri/src/bridge.rs::bridge::tests::test_bridge_manager_lifecycle_real_desktop_api` | `desktop/src-tauri/src/{bridge,commands}.rs` | verified |
| `AUD-P4-13` | Low | Tauri Rust SSE | `36a6e58` | `stream_chat()` decoded raw HTTP chunks with `from_utf8_lossy` before `\n\n` framing, risking split multi-byte UTF-8 glyphs | `desktop/src-tauri/src/bridge.rs::bridge::tests::test_drain_sse_frames_split_utf8` | `desktop/src-tauri/src/bridge.rs` | verified |
| `AUD-P4-14` | Low | Policy & MCP Server | `36a6e58` | `validate_calendar_sync_url` allowed link-local/unspecified/multicast IPs over HTTPS; `server.calendar_upcoming_events` lacked `(PolicyViolationError, ValueError)` guard | `tests/unit/test_policy.py::test_calendar_sync_url_and_mcp_validation_boundaries` | `src/bridge/policy.py`, `src/bridge/server.py` | verified |

## Coverage Classification (`0.2.0`)
- **Reviewed & Tested (Python Core, Adapters, Orchestrator, Desktop API, Voice):** `src/bridge/{__init__,version,policy_patterns,audit,policy,memory,memory_admin,actions,dashboard,desktop_api,server}.py`, `src/bridge/adapters/{__init__,registry,lm_studio,homelab,calendar_tasks,voice}.py`, `src/bridge/orchestrator/{__init__,secrets,tools,gemini_provider,lm_studio_provider,router}.py`, `src/bridge/voice/{__init__,audio,stt,tts}.py`, `.gemini/settings.json`, `scripts/{build_release,rehearse_lifecycle,security_audit}.py`, `tests/{unit,fault,integration}/*`.
- **Reviewed & Tested (Desktop Shell):** `desktop/src/**`, `desktop/src-tauri/src/**`, `desktop/src-tauri/{tauri.conf.json,capabilities/default.json,Cargo.toml}`.
- **External / Platform Holds:** Live Gemini API end-to-end tool call (`test_live_gemini_api_tool_call_when_key_configured` skipped when `GEMINI_API_KEY` is unset in host env); Windows `.msi`/`.nsis` installer compilation (not runnable natively on Linux host without Windows CI/host).
- **Out of Scope (Disabled by Default):** Stage 8 remote Streamable HTTP profile (specification-only in `docs/operations.md`).

---

## Cycle 4 — Temu Borg Adapter, Full Settings Menu & Cross-Platform Desktop Shortcut
- **Feature Branch:** `feature/temu-borg-settings-shortcut` (`tim-personal-assistant`)
- **Added / Updated Components:**
  - **Settings & Secure Key Storage:** `src/bridge/settings_store.py`, `src/bridge/policy.py`, `src/bridge/orchestrator/secrets.py`, `src/bridge/voice/audio.py`, `src/bridge/desktop_api.py`, `desktop/src-tauri/src/{secrets,bridge,commands,lib}.rs`, `desktop/src/components/SettingsView.tsx`, `desktop/src/{App,api,types,styles.css}`, `desktop/src/components/ChatView.tsx`.
  - **Temu Borg Read-Only Adapter:** `src/bridge/adapters/temu_borg.py`, `src/bridge/adapters/registry.py`, `src/bridge/server.py`, `src/bridge/orchestrator/tools.py`, `src/bridge/dashboard.py`, `.gemini/settings.json` (`"trust": false`).
  - **Desktop Shortcut & Autostart:** `desktop/src-tauri/src/shortcuts.rs`, `desktop/src-tauri/tauri.conf.json` (`bundle.windows` NSIS/WiX), `scripts/create_shortcut.py`.
- **Verification Summary (Cycle 4):**
  - `.venv/bin/ruff check .`: `All checks passed!` (exit `0`).
  - `.venv/bin/bandit -r src -q` & `.venv/bin/bandit -r src scripts -ll -q`: exit `0` (`0` issues).
  - `.venv/bin/mypy src scripts --ignore-missing-imports`: `Success: no issues found in 33 source files` (exit `0`).
  - `.venv/bin/pip-audit --local`: `No known vulnerabilities found` (`tim-mcp-bridge 0.2.0` skipped as local package).
  - `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py`: `0` findings (`unavailable_external_tools: []`).
  - **3-Order `pytest` (`102` collected):** `101 passed, 1 skipped` (`normal`, `--reverse`, and `--randomly-seed=20261205` in `10.22s`), including live `tests/integration/test_temu_borg_live.py` against `http://127.0.0.1:8080` and unit/fault tests `test_settings_and_secrets.py`, `test_temu_borg_adapter.py`, and `test_create_shortcut.py`. Only `test_live_gemini_api_tool_call_when_key_configured` skipped (`GEMINI_API_KEY` unset).
  - **Desktop & Rust:** `npm run typecheck` (`0` errors), `vitest run` (`5 passed`), `vite build` (`38 modules` built), `cargo test` (`5 passed; 0 failed`), and `npx tauri build --bundles deb` (`Tim Personal Assistant_0.2.0_amd64.deb`, `5260866` bytes, SHA-256 `84169ab256de6db8214e54f7c038b21d0bc787bff7076932ad06a0d59ac583bd`).
- **Remaining Holds:** `GEMINI_API_KEY` live Gemini API end-to-end tool-calling test and Windows `.msi`/`.nsis` installer compilation on a Windows host/CI.
