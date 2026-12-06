<p align="center">
  <img src="docs/images/workstation_hero.png" alt="Tim Personal Assistant — Tauri v2 Workstation" width="100%">
</p>

<h1 align="center">Tim Personal Assistant (<code>tim-mcp-bridge</code>)</h1>

<p align="center">
  <strong>Cross-platform Tauri v2 native AI workstation &amp; hardened local MCP bridge uniting Gemini API, LM Studio, Temu Borg Swarm, Homelab telemetry, offline Calendar/Tasks, and local Voice STT/TTS behind server-side policy gates.</strong>
</p>

<p align="center">
  <code>Version: 0.2.0</code> &bull;
  <code>Python &gt;= 3.12</code> &bull;
  <code>Tauri v2 + React 19</code> &bull;
  <code>pytest: 104 passed, 1 skipped</code> &bull;
  <code>Vitest: 12 passed</code> &bull;
  <code>Cargo tests: 6 passed</code> &bull;
  <code>Security Audit: 0 findings</code>
</p>

---

## Overview & Design Principles

**Tim Personal Assistant** (`tim-mcp-bridge`) pairs a fast, keyboard-first **Tauri v2** native desktop workstation with a strict **Python >= 3.12** loopback/stdio backend (`src/bridge/`). Every tool invocation, URL allowlist, secret boundary, memory write, and controlled action is enforced on the server—never only in the UI.

- **Dual-Provider AI Orchestration:** Switch seamlessly between **Google Gemini** (`google-genai` Interactions API) and local **LM Studio** (`http://127.0.0.1:1234`, `trust_env=False`) with shared bounded tool calling (`19` strict tools, `additionalProperties: false`).
- **Read-Only First & Approval-Gated Mutations:** Inspection tools never mutate state. Memory writes (`memory_propose`) and controlled actions (`action_preview`) require explicit human review in the **Approval Queue** before execution, guarded by `Read-Only Mode`, `Actions Enabled`, and an immediate **Kill-Switch**.
- **Native OS Keyring Secrets:** API keys (`gemini_api_key`, `temu_borg_api_key`) are stored in the OS native credential store via Rust `keyring` (GNOME Keyring / KWallet / Windows Credential Manager) with an `0600` per-user config fallback and delivered over a one-line `stdin` handshake (`--token-stdin`)—never in the repo, `localStorage`, frontend state, or redacted logs.
- **Zero Silent Mock Fallbacks:** `BRIDGE_MODE=live` never substitutes simulated fixtures when LM Studio or Temu Borg is offline; every surface reports honest `LIVE`, `STALE`, `SIMULATED`, or `UNAVAILABLE` status with manual `Retry` controls.

---

## Architecture & Security Trust Zones

<p align="center">
  <img src="docs/images/architecture_v2.png" alt="Tim Personal Assistant v0.2.0 Security Boundaries and Architecture" width="100%">
</p>

```mermaid
flowchart LR
    UI["Tauri v2 Desktop<br/>(React 19 + Strict CSP)"] -->|"Scoped IPC<br/>(withGlobalTauri: false)"| RUST["Rust Sidecar Host<br/>(keyring + SSE cap + input validation)"]
    RUST -->|"127.0.0.1 Bearer HTTP/SSE<br/>(--token-stdin handshake)"| API["bridge.desktop_api<br/>&amp; bridge.orchestrator"]
    CLI["Gemini CLI Operator<br/>(stdio JSON-RPC)"] --> SRV["bridge.server<br/>MCP Tool Server"]
    API & SRV --> POL["bridge.policy &amp; tools.py<br/>Allowlists + Kill-Switch + 19 Schemas"]
    POL --> MEM["bridge.memory<br/>SQLite WAL Proposal Queue"]
    POL --> ACT["bridge.actions<br/>HMAC-SHA256 One-Time Approvals"]
    POL --> REG["AdapterRegistry<br/>(Independently Removable)"]
    REG --> A1["LM Studio :1234"]
    REG --> A2["Temu Borg :8080"]
    REG --> A3["Homelab / Tailscale"]
    REG --> A4["Calendar &amp; Tasks"]
    REG --> A5["Voice STT / TTS"]
```

### Enforced Security & Reliability Controls

| Layer | Guarantees Enforced | Implementation |
|---|---|---|
| **Tauri v2 Host & CSP** | `connect-src 'none'`, `object-src 'none'`, `style-src 'self'`, `script-src 'self'`, `frame-ancestors 'none'`; `withGlobalTauri: false`; `dangerousDisableAssetCspModification: false`; scoped window-chrome capabilities only (zero `shell:`, `fs:`, `http:`, `process:`); 2 MiB SSE buffer cap; bounded IPC arg validation. | [`tauri.conf.json`](desktop/src-tauri/tauri.conf.json), [`default.json`](desktop/src-tauri/capabilities/default.json), [`commands.rs`](desktop/src-tauri/src/commands.rs), [`bridge.rs`](desktop/src-tauri/src/bridge.rs) |
| **Loopback & Stdio Auth** | Sidecar binds strictly to `127.0.0.1` on an ephemeral port with 256-bit constant-time `Authorization: Bearer` validation, DNS-rebinding `Host` header rejection (`403`), and automatic child teardown on app exit. | [`desktop_api.py`](src/bridge/desktop_api.py), [`server.py`](src/bridge/server.py) |
| **Network & Tool Policy** | Loopback-only enforcement for LM Studio; loopback/RFC1918/CGNAT/Tailscale allowlists for Homelab & Temu Borg; `follow_redirects=False`; `trust_env=False`; byte/timeout caps; `additionalProperties: false` + server-side arg validation on all `19` LLM tools. | [`policy.py`](src/bridge/policy.py), [`policy_patterns.py`](src/bridge/policy_patterns.py), [`tools.py`](src/bridge/orchestrator/tools.py) |
| **Kill-Switch & Read-Only** | Server-side enforcement blocks `stream_chat`, `memory_propose`, `action_preview`, `approve_memory_proposal`, and `approve_and_execute_action` whenever Kill-Switch or Read-Only restrictions apply. | [`router.py`](src/bridge/orchestrator/router.py), [`desktop_api.py`](src/bridge/desktop_api.py), [`actions.py`](src/bridge/actions.py) |
| **Shared Memory & Actions** | SQLite WAL namespace isolation, key-spoofing checks, secret rejection, online backup/restore, HMAC-SHA256 one-time action tokens, TTL expiry, hourly quota, and idempotency keys. | [`memory.py`](src/bridge/memory.py), [`actions.py`](src/bridge/actions.py) |
| **Secrets & Audit Logs** | Native OS keyring + `0600` per-user fallback; keys passed via `stdin` handshake or in-memory override only; redacted JSONL audit trail (`0600`). | [`secrets.rs`](desktop/src-tauri/src/secrets.rs), [`secrets.py`](src/bridge/orchestrator/secrets.py), [`audit.py`](src/bridge/audit.py) |

---

## Workstation UI, Themes & Tactile Controls

<p align="center">
  <img src="docs/images/themes_and_controls.png" alt="Themes, UI Scale, Command Palette, Mechanical Switches, and Approval Queue" width="100%">
</p>

- **Render-Isolated Performance (`useSyncExternalStore`):** High-frequency telemetry polling (`TelemetryHeader`, `InspectorPane`, `ObservabilityView`) and live 1-second approval expiry countdowns (`ExpiryCountdown`) are isolated from `ChatComposer` and `MessageList`, keeping typing and scrolling locked at 60 fps with zero full-app re-render storms.
- **3 CSS-Variable Theme Presets + Live UI Scale:** Switch live in Settings (persisted to `localStorage` without backend edits):
  - **Lavender-Olive & Copper (default):** `#0B0C0E` canvas, `#14161A` elevated panels, `#B8A1E3` primary, `#7D8E5A` olive, `#C87D55` highlight.
  - **Copper-Slate:** Slate-black canvas, steel-grey surfaces, warm copper primary, muted amber/teal status colors.
  - **High-Contrast Mono:** Pure `#000000` / `#FFFFFF` with stark semantic badges.
  - **UI Scale:** `90%` / `100%` / `115%` / `130%` scaling text and hit targets smoothly without clipping panes.
- **Resizable 3-Pane Workspace & Window Chrome:** Left Navigation Rail, Primary Workspace, and collapsible Right Inspector (`Telemetry`, `Traces`, `Queue` tabs) with `requestAnimationFrame` drag dividers, layout persistence, one-click **Reset Layout**, and an optional frameless custom titlebar (with a Settings toggle to restore native OS window decorations).
- **Markdown, Voice Bar & Safe Approvals:** CSP-safe AST Markdown (`marked.lexer` + `highlight.js` class tokens, zero `dangerouslySetInnerHTML`), one-click code & message copy, sticky smart auto-scroll with floating **Jump to Latest** pill, docked Voice Bar (VAD waveform, editable transcript preview, always-visible **Stop Audio**), and side-by-side Approval Queue cards that **never auto-focus** `Approve Once`.

### Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+K` / `Cmd+K` | Open / toggle Command Palette (fuzzy search views, models, Read-Only, themes, voice) |
| `Ctrl+1` / `2` / `3` / `4` | Switch between Chat, Approvals, Observability, and Settings |
| `Ctrl+B` | Collapse / expand Right Inspector pane |
| `Ctrl+Shift+M` | Start / stop Voice STT capture |
| `Enter` / `Shift+Enter` | Send prompt / insert newline in Chat Composer |
| `ArrowUp` / `ArrowDown` / `Escape` | Navigate Command Palette items or dismiss modal |

---

## Adapters, Tools & Settings

### 5 Pluggable Service Adapters (`BRIDGE_DISABLED_ADAPTERS`)

| Adapter | Endpoint / Source | Scope & Safety |
|---|---|---|
| `lm-studio` | `http://127.0.0.1:1234` | Read-only `/v1/models` & `/api/v0/models` health + inventory, bounded payloads, `untrusted_data: true`. |
| `temu-borg` | `http://127.0.0.1:8080` *(local/LAN/Tailscale allowlist)* | Read-only `/health`, `/api/node/identity`, `/v1/models`, `/orchestrator/status` with optional Bearer keyring auth. |
| `homelab` | Local host + `homelab_allowlist.json` | CPU/RAM/disk/temp/GPU metrics, allowlisted `systemd`/`windows_service`/`http_loopback` & Tailscale/LAN health checks; approved restarts/SHA-256 maintenance scripts gated via `actions.py`. |
| `calendar-tasks` | Local SQLite WAL (`calendar_tasks.db`) | Read-only upcoming events, task search, daily briefing, optional HTTPS/loopback read-only sync; mutations gated via `actions.py`. |
| `voice` | Local `faster-whisper` + `piper` / `spd-say` | Local RMS VAD capture, optional device index/name forwarding, Stage 05 preview-first TTS + explicit consent gate. |

### Allowlisted LLM Tools (`19` Total, `additionalProperties: false`)

- **Core & Inference:** `bridge_capabilities`, `service_status`, `lm_studio_models`
- **Temu Borg:** `temu_borg_status`, `temu_borg_node_identity`, `temu_borg_models`, `temu_borg_orchestrator_status`
- **Homelab:** `homelab_host_metrics`, `homelab_service_status`, `homelab_node_status`
- **Calendar & Tasks:** `calendar_upcoming_events`, `tasks_search`, `daily_briefing`
- **Voice:** `voice_capabilities`, `voice_tts_preview`
- **Memory & Controlled Actions:** `memory_search`, `memory_get`, `memory_propose` (queue-only), `action_preview` (queue-only)

### 5-Tab Settings Menu & Cross-Platform Shortcuts

- **API & Models:** Masked Gemini & Temu Borg API key fields with show/hide toggle, OS Keyring save/clear, live `Test Connection`, default provider & model routing, and base URL configuration.
- **Adapters & Homelab:** Tactile switches to enable/disable adapters + validated Homelab allowlist editor preserving SHA-256-pinned maintenance scripts.
- **Security & Approvals:** Read-Only / Controlled Actions / Kill-Switch controls, approval TTL (`30–600s`), audit retention (`1–365d`), and dashboard buffer size.
- **Voice & Audio:** Microphone selector, Whisper model, hotkey config, TTS engine selector (`auto` / `piper` / `spd-say`), and Stage 05 preview-before-playback toggle.
- **Appearance & System:** 3 Theme Presets, 4 UI Scales, Custom Frameless Titlebar toggle, Reset Layout, launch-on-login toggle, and idempotent desktop shortcut creation with overwrite confirmation (`desktop/src-tauri/src/shortcuts.rs` & [`scripts/create_shortcut.py`](scripts/create_shortcut.py)).

---

## Standalone Read-Only Observability Dashboard

The standalone loopback web UI (`tim-mcp-dashboard`) remains available alongside the desktop workstation for headless/browser inspection of adapter health, tool permissions, and redacted audit events:

| Live Healthy State | Disconnected & Reconnecting State |
|---|---|
| ![Live Dashboard](docs/images/dashboard_live.png) | ![Disconnected Dashboard](docs/images/dashboard_disconnected.png) |

---

## Quick Start & Build

### Prerequisites
- **Python >= 3.12** with project `.venv` (`uv sync --frozen` or `pip install -e .`)
- **Node.js >= 20** & **Rust / Cargo** (with Tauri v2 Linux system deps when building the native desktop binary)

### Run Desktop App & Standalone Tools

```bash
# 1. Start the native Tauri v2 desktop app in dev mode
cd desktop && npm install && npm run tauri dev

# 2. Or build the release/debug native desktop binary
cd desktop && npx tauri build --debug

# 3. Create / repair cross-platform desktop & menu shortcuts via helper script
.venv/bin/python scripts/create_shortcut.py --desktop --yes

# 4. Run standalone CLI services (optional)
gemini mcp list                                             # Project stdio MCP (trust: false)
.venv/bin/tim-mcp-dashboard --host 127.0.0.1 --port 8765    # Read-only browser observability UI
.venv/bin/tim-mcp-memory-admin list-pending                 # Review pending SQLite memory proposals
```

### Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `BRIDGE_MODE` | `live` | `live` (never falls back to mocks) or `simulated` (explicit test mode) |
| `BRIDGE_READ_ONLY` | `1` | Enforces server-side read-only mode by default |
| `BRIDGE_ACTIONS_ENABLED` | `0` | Must be `1` alongside `BRIDGE_READ_ONLY=0` for action execution |
| `BRIDGE_KILL_SWITCH` | `0` | Immediately halts assistant turns, proposals, memory approvals, and actions |
| `LM_STUDIO_ENDPOINT` | `http://127.0.0.1:1234` | Loopback-only LM Studio base URL |
| `TEMU_BORG_ENDPOINT` | `http://127.0.0.1:8080` | Loopback/LAN/Tailscale-allowlisted Temu Borg base URL |
| `BRIDGE_DISABLED_ADAPTERS` | `""` | Comma-separated adapter IDs disabled at startup |
| `BRIDGE_MEMORY_DB` | `./data/memory.db` | SQLite shared memory DB path (`calendar_tasks.db` & `actions.db` alongside) |
| `BRIDGE_AUDIT_LOG` | `<db_dir>/audit.jsonl` | Redacted JSONL audit log path (`0600`) |

---

## Verification Matrix

| Check | Result | Scope / Notes |
|---|---|---|
| `python scripts/security_audit.py` | **0 findings** | Audited tracked files, CSP (`connect-src 'none'`, `object-src 'none'`), `withGlobalTauri: false`, `dangerousDisableAssetCspModification: false`, and capabilities; `bandit` & `pip-audit` not installed in `.venv`. |
| `.venv/bin/ruff check src tests scripts` | **0 errors** | Full Python lint coverage (`E`, `F`, `I`, `B`, `S`). |
| `.venv/bin/mypy src scripts` | **0 errors** | Checked all `33` source files. |
| `.venv/bin/pytest -q` | **104 passed, 1 skipped** | Unit, fault-injection, policy/kill-switch, settings/keyring, Temu Borg, voice, and live integration tests (`test_live_gemini_api_tool_call_when_key_configured` skipped when `GEMINI_API_KEY` env var is unset). |
| `cd desktop && npm run typecheck` | **0 errors** | `tsc --noEmit`. |
| `cd desktop && npm test` | **12 passed, 0 failed** | `App.test.tsx` (`5`) + `Overhaul.test.tsx` (`7`: render isolation profiler, 3 themes, 4 UI scales, `Ctrl+K`, approval expiry/no-autofocus, keyboard shortcuts, `UNAVAILABLE` + Retry, Markdown + Copy + Jump to Latest). |
| `cd desktop && npm run build` | **Passed** | Vite production bundle (`2272` modules). |
| `cd desktop/src-tauri && cargo check && cargo test` | **6 passed, 0 failed** | Rust compilation + IPC bounds, SSE splitting, ephemeral port/token, `0600` secret fallback, shortcut idempotency, and live sidecar lifecycle test. |

---

## Repository Layout

```text
tim-personal-assistant/
├── .gemini/settings.json                # Project-scoped Gemini CLI MCP config (trust: false)
├── GEMINI.md                            # Non-negotiable security, policy & evidence rules
├── VERSION                              # Single-source-of-truth version (0.2.0)
├── pyproject.toml & uv.lock             # Python >=3.12 dependencies, ruff & mypy config
├── src/bridge/
│   ├── server.py                        # Local stdio MCP server
│   ├── desktop_api.py                   # Authenticated 127.0.0.1 HTTP/SSE sidecar API
│   ├── policy.py & policy_patterns.py   # URL/host allowlists, bounded HTTP, secret redaction
│   ├── audit.py                         # Redacted stderr + 0600 audit.jsonl logger
│   ├── settings_store.py                # 0600 non-secret settings & allowlist persistence
│   ├── memory.py & memory_admin.py      # SQLite WAL shared memory & operator CLI
│   ├── actions.py                       # Preview -> HMAC approve -> idempotent action controller
│   ├── dashboard.py                     # Standalone loopback read-only web UI
│   ├── adapters/                        # lm_studio.py, temu_borg.py, homelab.py, calendar_tasks.py, voice.py, registry.py
│   ├── orchestrator/                    # router.py, gemini_provider.py, lm_studio_provider.py, tools.py, secrets.py
│   └── voice/                           # audio.py (RMS VAD), stt.py (Whisper), tts.py (Piper/spd-say)
├── desktop/
│   ├── package.json & vite.config.ts    # React 19, TypeScript, Vitest, Lucide, Marked, Highlight.js
│   ├── src/
│   │   ├── App.tsx & windowChrome.ts    # Thin shell, global hotkeys, Tauri window chrome wrapper
│   │   ├── stores/                      # layoutStore, telemetryStore, approvalStore, chatStore, settingsStore
│   │   ├── styles/tokens.css & styles.css # 3 themes, 4 UI scales, class-based hljs tokens, tactile UI
│   │   ├── components/                  # TitleBar, TelemetryHeader, NavRail, ResizeHandle, InspectorPane,
│   │   │                                # ChatWorkspace, MessageList, MessageItem, ChatComposer, MarkdownContent,
│   │   │                                # ToolCallCard, VoiceBar, ApprovalQueue, ExpiryCountdown,
│   │   │                                # ObservabilityView, SettingsView, CommandPalette, MechanicalSwitch
│   │   └── __tests__/                   # App.test.tsx & Overhaul.test.tsx (12 Vitest tests)
│   └── src-tauri/
│       ├── tauri.conf.json              # Strict CSP, frameless defaults, MSI/NSIS/deb/AppImage bundling
│       ├── capabilities/default.json    # Scoped window-chrome permissions only
│       └── src/                         # lib.rs, bridge.rs, commands.rs, secrets.rs, shortcuts.rs
├── tests/{unit,fault,integration}/      # 105 Python tests (104 passed, 1 optional Gemini live skip)
├── scripts/                             # build_release.py, create_shortcut.py, rehearse_lifecycle.py, security_audit.py
├── docs/                                # architecture.md, operations.md, permissions.md & docs/images/*
└── evidence/                            # Audit ledger, live verification, qualification & deployment reports
```
