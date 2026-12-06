# Phase 2 Verification Report — Local PC & Homelab Management Adapter

- **Branch:** `phase-2-homelab-adapter` (branched from `phase-1-desktop-assistant` `10e4733308ea`)
- **Version:** `0.1.0`
- **Dependencies Added:** `psutil 7.2.2` (`psutil>=6.0.0` in `pyproject.toml`, locked in `uv.lock`)

---

## 1. Python Test Suite (Normal, Reverse, Seeded Random)

Tempfiles were routed to repo-local `.tmp_build` (`TMPDIR`) and cleaned up afterward.

| Order | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Normal** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -v -p no:cacheprovider -p no:randomly --basetemp="$PWD/.tmp_build/norm"` | `72 passed, 1 skipped in 8.03s` | `0` |
| **Reverse** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider -p no:randomly --reverse --basetemp="$PWD/.tmp_build/rev"` | `72 passed, 1 skipped in 8.22s` | `0` |
| **Seeded Random (`20261205`)** | `TMPDIR="$PWD/.tmp_build" .venv/bin/pytest -q -p no:cacheprovider --randomly-seed=20261205 --basetemp="$PWD/.tmp_build/rand"` | `72 passed, 1 skipped in 8.07s` | `0` |

### Coverage Split: Simulated / Mocked vs. Live Integration
- **Baseline + Phase 1 Suite (63 tests):** 62 passed, 1 skipped (`test_live_gemini_api_tool_call_when_key_configured` skipped due to unset `GEMINI_API_KEY`).
- **New Phase 2 Unit & Fault Tests (8 tests — Mocked / Local Sandbox):**
  - `tests/unit/test_homelab_adapter.py` (6 tests):
    - Private/loopback/Tailscale URL validation (`127.0.0.1`, `192.168.x`, `100.64.x`, `.ts.net`) vs. rejection of public IPs (`8.8.8.8`), external domains (`example.com`), link-local (`169.254.169.254`), credentials, and query params.
    - Empty default allowlist & strict Pydantic schema rejection on invalid configs.
    - Simulated mode telemetry/service/node flags (`simulated=True`) + unlisted service/node rejection.
    - Mocked `psutil` + `nvidia-smi` present/missing GPU metrics.
    - Concurrent HTTP loopback service/node faults (`200`, malformed JSON, `302` redirect, `401`), `systemctl --user is-active`, and `tailscale status --json` strict peer filtering.
    - Independent adapter removal (`BRIDGE_DISABLED_ADAPTERS=homelab`).
  - `tests/unit/test_homelab_actions.py` (2 tests):
    - `homelab_restart_service`: denied when `allow_restart=False`, denied in read-only mode, approved fixed-argv execution via injected runner.
    - `homelab_run_maintenance_script`: real temp Python script execution + **TOCTOU SHA-256 tamper rejection** (`ActionDeniedError` with zero execution).
- **New Phase 2 Live Hardware & MCP Integration Tests (2 tests — Real Host & Subprocess):**
  - `tests/integration/test_homelab_live.py::test_live_homelab_host_metrics_real_hardware`: **PASSED** — real CPU/RAM/disk via `psutil` + real NVIDIA RTX 3050 telemetry via `/usr/bin/nvidia-smi`.
  - `tests/integration/test_homelab_live.py::test_live_mcp_stdio_homelab_metrics_and_allowlist_rejection`: **PASSED** — real `stdio` MCP tool calls (`homelab_host_metrics`, `homelab_service_status` rejection).

---

## 2. Static Analysis, Security Scanners & Desktop Regression Checks

| Check | Exact Command | Result | Exit Code |
|---|---|---|---|
| **Ruff** | `.venv/bin/ruff check --no-cache src tests scripts` | `All checks passed!` | `0` |
| **Bandit (`src/`)** | `.venv/bin/bandit -r src -q` | `0` issues | `0` |
| **Bandit (`src/ + scripts/`, Medium/High)** | `.venv/bin/bandit -r src scripts -ll -q` | `0` Medium/High issues | `0` |
| **Mypy** | `.venv/bin/mypy src scripts --ignore-missing-imports` | `Success: no issues found in 24 source files` | `0` |
| **pip-audit** | `.venv/bin/pip-audit --local` | `No known vulnerabilities found` | `0` |
| **Repo Security Audit** | `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/security_audit.py` | `0` findings | `0` |
| **Desktop Typecheck & Vitest** | `cd desktop && npm run typecheck && npm test` | `2 passed` | `0` |
| **Rust Unit & Sidecar Test** | `cd desktop/src-tauri && cargo test` | `2 passed; 0 failed` | `0` |
