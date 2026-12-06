# Stage 11 Release Qualification Report

- **Release / Version:** `tim-mcp-bridge 0.2.0` (Desktop Shell: `Tim Personal Assistant 0.2.0`)
- **Qualification Branch:** `phase-5-audit-qualification` (built on audited baseline commit `36a6e58c77c2bcd1dfa84669b9f1649bf5b1e056`)
- **Target OS (Executed):** `Ubuntu 26.04.1 LTS (x86_64)` on `livingroom-MS-7E51`
- **Python Release Archive:** `/home/livingroom/JAWBS/tim-mcp-bridge/dist/tim-mcp-bridge-0.2.0.tar.gz` (`62` tracked files)
- **Archive SHA-256:** `31c461ecdc48b0dcd75c2786b267412012737c7c784561b70100714a3fa51370`
- **Checksums File:** `/home/livingroom/JAWBS/tim-mcp-bridge/dist/SHA256SUMS`
- **Linux Desktop Package (`.deb`):** `/home/livingroom/JAWBS/tim-mcp-bridge/desktop/src-tauri/target/release/bundle/deb/Tim Personal Assistant_0.2.0_amd64.deb` (`4856868` bytes / `4.63 MiB`)
- **Linux `.deb` SHA-256:** `09722997ada104ea33cf2d78d517e751afd496dc9888e3064d9eca95c313f624`
- **Windows Installers (`.msi` / `.nsis`):** **Not built** (requires a Windows host or Windows CI runner with WiX / NSIS toolchain; not cross-built from this Linux host)

## 1. Python Test Suite Execution (3 Orders + Scope Split)
Note: Pytest temporary files were directed to repo-local `.tmp_build` (`TMPDIR="$PWD/.tmp_build"`) due to `/tmp` per-user tmpfs quota limits and removed cleanly afterward.

| Scope / Order | Exact Command | Result | Exit Code |
|---|---|---|---|
| Full Suite — Normal | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest` | `92 passed, 1 skipped in 11.00s` | `0` |
| Full Suite — Reverse | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest --reverse` | `92 passed, 1 skipped in 9.84s` | `0` |
| Full Suite — Seeded Random (`20261205`) | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest --randomly-seed=20261205` | `92 passed, 1 skipped in 10.17s` | `0` |

## 2. Coverage Breakdown (Mocks vs. Live vs. Desktop)
- **Unit & Fault Tests (86 passed across 3 orders):**
  - `test_policy.py` (29), `test_voice_pipeline.py` (9), `test_memory.py` (8), `test_dashboard.py` (6), `test_homelab_adapter.py` (6), `test_orchestrator.py` (6), `test_actions.py` (5), `test_desktop_api.py` (5), `test_calendar_tasks.py` (4), `test_lm_studio_adapter.py` (3), `test_homelab_actions.py` (2), `test_calendar_actions.py` (2), `test_faults.py` (1).
- **Live Integration Tests (6 passed, 1 skipped):**
  - `test_mcp_stdio_live.py` (2 passed against live `stdio` MCP bridge & LM Studio on `http://127.0.0.1:1234`), `test_homelab_live.py` (2 passed using real host `psutil` + `nvidia-smi` telemetry), `test_calendar_live.py` (1 passed end-to-end offline SQLite + MCP read), `test_desktop_api_live.py` (`1 passed, 1 skipped` — `test_live_gemini_api_tool_call_when_key_configured` skipped honestly because `GEMINI_API_KEY` / `GOOGLE_API_KEY` is unset in the shell environment).
- **Desktop Frontend (`desktop/`) & Tauri Rust Sidecar (`desktop/src-tauri/`):**
  - `npm run typecheck` (`tsc --noEmit`): passed (exit `0`).
  - `npm test` (`vitest run`): `4 passed` (`src/__tests__/App.test.tsx`, exit `0`).
  - `npm run build` (`vite build`): built `dist/` (`37 modules transformed`, `248.52 kB` JS, exit `0`).
  - `cargo test`: `3 passed; 0 failed` (`test_drain_sse_frames_split_utf8`, `test_pick_port_and_generate_token`, and real Python sidecar lifecycle test `test_bridge_manager_lifecycle_real_desktop_api`).

## 3. Clean-Directory Extraction, Parity & Lifecycle Rehearsal
Executed via `TMPDIR="$PWD/.tmp_build" .venv/bin/python scripts/rehearse_lifecycle.py` (exit `0`):
- **Archive & Manifest Checksums:** Verified `dist/SHA256SUMS` (`31c461ecdc48b0dcd75c2786b267412012737c7c784561b70100714a3fa51370`) and all `62` shipped files in `MANIFEST.json`.
- **Isolated Offline Locked Install:** `uv sync --frozen --offline` into `.rehearsal_tmp/venv`.
- **Shipped Tests Re-run from Extracted Archive:** `86 passed in 9.13s` (`tests/unit`, `tests/fault`) and `6 passed, 1 skipped in 5.15s` (`tests/integration`).
- **Version Parity:** `VERSION` (`0.2.0`) == `pyproject.toml` (`0.2.0`) == installed package (`0.2.0`) == MCP `bridge_capabilities` (`0.2.0`) == dashboard `GET /api/status` (`0.2.0`) == `desktop/package.json`, `Cargo.toml`, `tauri.conf.json` (`0.2.0`).
- **Lifecycle & Functional Rollback Proof:** Install (`0.2.0`) -> seed SQLite rehearsal fact -> Upgrade (`0.2.1rc0`) -> Rollback (`0.2.0`) -> post-rollback functional check (`mcp_version: "0.2.0"`, `db_count: 1`, `dash_status: 200`) -> Uninstall (`import bridge` fails cleanly, `uninstall_verified: true`).

## 4. Static, Type & Security Scanners
- `.venv/bin/ruff check .` → `All checks passed!` (exit `0`).
- `.venv/bin/bandit -r src -q` → `0` issues (exit `0`).
- `.venv/bin/bandit -r src scripts -ll -q` → `0` Medium/High issues (exit `0`).
- `.venv/bin/pip-audit --local` → `No known vulnerabilities found` (exit `0`; local `tim-mcp-bridge 0.2.0` skipped as not published on PyPI).
- `.venv/bin/mypy src scripts --ignore-missing-imports` → `Success: no issues found in 30 source files` (exit `0`).
- `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py` → `0` findings across `102` tracked files, `unavailable_external_tools: []` (exit `0`).
- Stage 09 Audit (`AUD-P4-01` – `AUD-P4-14`): All `14` findings (`3` High, `9` Medium, `2` Low) fixed, regression-tested, and closed in `evidence/audit_ledger.md` (Cycle 3).

## Verdict
**`CONDITIONAL PASS` (Linux Release `0.2.0` Qualified; Platform/Credential Holds Documented)**
- **PASS (Linux Bridge & Tauri `.deb`):** Python bridge `0.2.0` (`92 passed, 1 skipped` in 3 orders), static/security/type/dependency scanners, offline clean-directory lifecycle & rollback rehearsal, Vitest/Vite/Cargo tests, and native Linux `.deb` bundle (`Tim Personal Assistant_0.2.0_amd64.deb`) all succeeded with **zero unresolved Critical/High/Medium/Low code or security findings**.
- **HOLD (Explicitly Unverified / Unbuilt):**
  1. Live Gemini API tool-calling roundtrip (`test_live_gemini_api_tool_call_when_key_configured` skipped until `GEMINI_API_KEY` / `GOOGLE_API_KEY` or OS keyring secret is provided).
  2. Native Windows installer packaging (`.msi` / `.nsis`) requires running `npx tauri build` on Windows or Windows CI.

Stage 12 host deployment (`/home/livingroom/apps/tim-mcp-bridge` / desktop install) remains **pending Tim's explicit sign-off**.
