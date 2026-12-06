# Phase 3 Verification Report — Calendar & Tasks Adapter

- **Branch:** `phase-3-calendar-tasks` (branched from `phase-2-homelab-adapter` `d318e85a3767`)
- **Version:** `0.1.0`
- **External Dependencies Added:** None (`sqlite3`, `httpx`, `pydantic`, `keyring` already in `.venv`)

---

## 1. Python Test Suite (Normal, Reverse, Seeded Random)

Tempfiles were routed to repo-local `.tmp_build` (`TMPDIR`) and cleaned up afterward.

| Order | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Normal** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --basetemp="$PWD/.tmp_build/norm"` | `78 passed, 1 skipped in 8.82s` | `0` |
| **Reverse** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --reverse --basetemp="$PWD/.tmp_build/rev"` | `78 passed, 1 skipped in 8.78s` | `0` |
| **Seeded Random (`20261205`)** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider --randomly-seed=20261205 --basetemp="$PWD/.tmp_build/rand"` | `78 passed, 1 skipped in 8.77s` | `0` |

### Coverage Split: Simulated / Mocked vs. Live Integration
- **Baseline + Phases 1–2 Suite (73 tests):** 72 passed, 1 skipped (`test_live_gemini_api_tool_call_when_key_configured` skipped due to unset `GEMINI_API_KEY`).
- **New Phase 3 Unit & Mocked Sync Tests (5 tests):**
  - `tests/unit/test_calendar_tasks.py` (3 tests):
    - SQLite WAL schema v1 migrations, CRUD, `LIKE` wildcard escaping, secret rejection, online backup/restore validation & special `#` path URI handling, daily briefing counts.
    - Simulated mode (`simulated=True`), offline concurrent queries, and independent adapter removal (`BRIDGE_DISABLED_ADAPTERS=calendar-tasks`).
    - Optional read-only sync: disabled by default (zero network), sync URL policy validation, mocked Google Calendar JSON sync (`200`, `401`, `302` redirect rejection), and pure-Python `VEVENT` iCalendar parser + CalDAV read-only sync.
  - `tests/unit/test_calendar_actions.py` (2 tests):
    - All 6 approval-gated actions (`calendar_task_create`, `calendar_task_update`, `calendar_task_complete`, `calendar_event_create`, `calendar_event_update`, `calendar_event_delete`), read-only gate denial, title binding, and idempotent replay after deletion.
    - End-to-end Desktop API `/api/safety` + `/api/actions/{id}/approve-execute` task creation.
- **New Phase 3 Live Subprocess Integration Test (1 test):**
  - `tests/integration/test_calendar_live.py::test_live_mcp_stdio_calendar_tasks_and_restart_persistence`: **PASSED** — real `stdio` MCP subprocess verifying `tasks_search` and `daily_briefing` against an isolated SQLite DB populated by approved actions.

---

## 2. Static Analysis, Security Scanners & Desktop Regression Checks

| Check | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Ruff** | `.venv/bin/ruff check --no-cache src tests scripts` | `All checks passed!` | `0` |
| **Bandit (`src/`)** | `.venv/bin/bandit -r src -q` | `0` issues | `0` |
| **Bandit (`src/ + scripts/`, Medium/High)** | `.venv/bin/bandit -r src scripts -ll -q` | `0` Medium/High issues | `0` |
| **Mypy** | `.venv/bin/mypy src scripts --ignore-missing-imports` | `Success: no issues found in 25 source files` | `0` |
| **pip-audit** | `.venv/bin/pip-audit --local` | `No known vulnerabilities found` | `0` |
| **Repo Security Audit** | `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py` | `0` findings | `0` |
| **Desktop Typecheck & Vitest** | `cd desktop && npm run typecheck && npm test` | `2 passed` | `0` |
| **Rust Unit & Sidecar Test** | `cd desktop/src-tauri && cargo test` | `2 passed; 0 failed` | `0` |
