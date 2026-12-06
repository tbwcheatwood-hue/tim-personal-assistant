<p align="center">
  <img src="docs/images/workstation_hero.png" alt="Tim Personal Assistant — Tauri v2 Workstation" width="100%">
</p>

<h1 align="center">Tim Personal Assistant (<code>tim-mcp-bridge</code>)</h1>

<p align="center">
  <strong>Cross-platform Tauri v2 native AI workstation &amp; hardened local MCP bridge uniting Gemini API, LM Studio, Temu Borg Swarm chat, Homelab telemetry, offline Calendar/Tasks, and Kayock Voice Piper/RVC TTS behind server-side policy gates.</strong>
</p>

<p align="center">
  <code>Version: 0.2.0</code> &bull;
  <code>Python &gt;= 3.12</code> &bull;
  <code>Tauri v2 + React 19</code> &bull;
  <code>pytest: 117 passed, 2 skipped</code> &bull;
  <code>Vitest: 15 passed</code> &bull;
  <code>Cargo tests: 6 passed</code> &bull;
  <code>Security Audit: 0 findings</code>
</p>

---

## Overview & Design Principles

**Tim Personal Assistant** (`tim-mcp-bridge`) pairs a fast, keyboard-first **Tauri v2** native desktop workstation with a strict **Python >= 3.12** loopback/stdio backend (`src/bridge/`). Every tool invocation, URL allowlist, secret boundary, memory write, and controlled action is enforced on the server—never only in the UI.

- **Three Chat Providers:** Switch in the model menu or `Ctrl+K` between **Google Gemini** (`google-genai` Interactions API), local **LM Studio** (`http://127.0.0.1:1234`, loopback only), and **Temu Borg** (`http://127.0.0.1:8080` by default, loopback/LAN/Tailscale allowlist). Temu Borg chat streams OpenAI-compatible `/v1/chat/completions` with the keyring Bearer key. All three share bounded tool calling (`21` strict tools, `additionalProperties: false`). Embedding models are omitted from the Temu Borg picker.
- **Bounded Chat Attachments:** Drop, paste, or pick files in the composer. The sidecar stages them outside the webview (`20 MiB` per file, `50 MiB` and `10` files per turn) and wraps extracts in `<untrusted_attachment>` blocks. Text, code, PDF, DOCX, XLSX, and zip/tar archives are parsed with size and compression caps. Images go inline to Gemini, and to LM Studio only when that loaded model reports vision. Audio can be transcribed locally with Whisper before the turn.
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
    REG --> A6["Kayock Voice :8768/:8766"]
```

### Enforced Security & Reliability Controls

| Layer | Guarantees Enforced | Implementation |
|---|---|---|
| **Tauri v2 Host & CSP** | `connect-src 'none'`, `object-src 'none'`, `style-src 'self'`, `script-src 'self'`, `frame-ancestors 'none'`; `withGlobalTauri: false`; `dangerousDisableAssetCspModification: false`; scoped window-chrome capabilities only (zero `shell:`, `fs:`, `http:`, `process:`); 2 MiB SSE buffer cap; bounded IPC arg validation. | [`tauri.conf.json`](desktop/src-tauri/tauri.conf.json), [`default.json`](desktop/src-tauri/capabilities/default.json), [`commands.rs`](desktop/src-tauri/src/commands.rs), [`bridge.rs`](desktop/src-tauri/src/bridge.rs) |
| **Loopback & Stdio Auth** | Sidecar binds strictly to `127.0.0.1` on an ephemeral port with 256-bit constant-time `Authorization: Bearer` validation, DNS-rebinding `Host` header rejection (`403`), and automatic child teardown on app exit. | [`desktop_api.py`](src/bridge/desktop_api.py), [`server.py`](src/bridge/server.py) |
| **Network & Tool Policy** | Loopback-only enforcement for LM Studio; loopback/RFC1918/CGNAT/Tailscale allowlists for Homelab, Temu Borg & Kayock Voice; `follow_redirects=False`; `trust_env=False`; byte/timeout caps; `additionalProperties: false` + server-side arg validation on all `21` LLM tools. | [`policy.py`](src/bridge/policy.py), [`policy_patterns.py`](src/bridge/policy_patterns.py), [`tools.py`](src/bridge/orchestrator/tools.py) |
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

### 6 Pluggable Service Adapters (`BRIDGE_DISABLED_ADAPTERS`)

| Adapter | Endpoint / Source | Scope & Safety |
|---|---|---|
| `lm-studio` | `http://127.0.0.1:1234` | Read-only `/v1/models` & `/api/v0/models` health + inventory, bounded payloads, `untrusted_data: true`. |
| `temu-borg` | `http://127.0.0.1:8080` *(local/LAN/Tailscale allowlist)* | Chat provider via `POST /v1/chat/completions`, plus read-only `/health`, `/api/node/identity`, `/v1/models`, and `/orchestrator/status`. Bearer key from the OS keyring when gateway auth is on. |
| `homelab` | Local host + `homelab_allowlist.json` | CPU/RAM/disk/temp/GPU metrics, allowlisted `systemd`/`windows_service`/`http_loopback` & Tailscale/LAN health checks; approved restarts/SHA-256 maintenance scripts gated via `actions.py`. |
| `calendar-tasks` | Local SQLite WAL (`calendar_tasks.db`) | Read-only upcoming events, task search, daily briefing, optional HTTPS/loopback read-only sync; mutations gated via `actions.py`. |
| `voice` | Local `faster-whisper` + `piper` / `spd-say` / Kayock | Local RMS VAD capture, optional device index/name forwarding, Stage 05 preview-first TTS + explicit consent gate. |
| `kayock-voice` | `http://127.0.0.1:8768` / `https://127.0.0.1:8766` *(local/LAN allowlist)* | Dual-mode OpenAI Speech Adapter + Native Kayock Voice server (`Piper` + `RVC` profiles), `RVC_CUDA_GRAPH=0` check, bounded payloads, Stage 05 preview-first playback + consent gate. |

### Allowlisted LLM Tools (`21` Total, `additionalProperties: false`)

- **Core & Inference:** `bridge_capabilities`, `service_status`, `lm_studio_models`
- **Temu Borg:** `temu_borg_status`, `temu_borg_node_identity`, `temu_borg_models`, `temu_borg_orchestrator_status`
- **Homelab:** `homelab_host_metrics`, `homelab_service_status`, `homelab_node_status`
- **Calendar & Tasks:** `calendar_upcoming_events`, `tasks_search`, `daily_briefing`
- **Voice & Kayock Voice:** `voice_capabilities`, `voice_tts_preview`, `kayock_voice_status`, `kayock_voice_list_voices`
- **Memory & Controlled Actions:** `memory_search`, `memory_get`, `memory_propose` (queue-only), `action_preview` (queue-only)

### 6-Tab Settings Menu, Kayock Voice Options & Cross-Platform Shortcuts

- **API & Models:** Masked Gemini & Temu Borg API key fields with show/hide toggle, OS Keyring save/clear, live `Test Connection`, default provider (`Gemini API`, `LM Studio Local`, or `Temu Borg Swarm`), Gemini model, and allowlisted base URLs. The chat model menu lists loaded LM Studio models and Temu Borg swarm models (loaded first, then not-yet-loaded).
- **Adapters & Homelab:** Tactile switches to enable/disable adapters + validated Homelab allowlist editor preserving SHA-256-pinned maintenance scripts.
- **Security & Approvals:** Read-Only / Controlled Actions / Kill-Switch controls, approval TTL (`30–600s`), audit retention (`1–365d`), and dashboard buffer size.
- **Voice & Audio:** Microphone selector, Whisper model, hotkey config, TTS engine selector (`auto` / `kayock` / `piper` / `spd-say`), and Stage 05 preview-before-playback toggle.
- **Kayock Voice:** Dedicated options menu (also reachable from the Voice Bar gear icon and `Ctrl+K`) with OpenAI Adapter (`:8768`) / Native Server (`:8766`) mode selector, allowlisted endpoint + live `Test Connection`, standard Piper & Special/RVC voice profile pickers, OpenAI voice alias mapping, RVC/audio/output device/volume controls, Stage 05 text-preview synthesis, and `RVC_CUDA_GRAPH=0` safety telemetry.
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
| `TEMU_BORG_API_KEY` | unset | Optional gateway Bearer key. The OS keyring value wins when the desktop app has saved one. |
| `BRIDGE_DISABLED_ADAPTERS` | `""` | Comma-separated adapter IDs disabled at startup |
| `BRIDGE_MEMORY_DB` | `./data/memory.db` | SQLite shared memory DB path (`calendar_tasks.db` & `actions.db` alongside) |
| `BRIDGE_AUDIT_LOG` | `<db_dir>/audit.jsonl` | Redacted JSONL audit log path (`0600`) |
| `KAYOCK_VOICE_ENABLED` | `true` | Enable Kayock Voice Piper/RVC TTS integration |
| `KAYOCK_VOICE_MODE` | `openai_adapter` | Kayock Voice mode (`openai_adapter` or `native`) |
| `KAYOCK_VOICE_ENDPOINT` | `http://127.0.0.1:8768` | Allowlisted Kayock Voice base URL |

---

## Verification Matrix

| Check | Result | Scope / Notes |
|---|---|---|
| `.venv/bin/python scripts/security_audit.py` | **0 findings** | Audited `140` tracked files, CSP (`connect-src 'none'`, `object-src 'none'`), `withGlobalTauri: false`, `dangerousDisableAssetCspModification: false`, and capabilities; `bandit` & `pip-audit` not installed in `.venv`. |
| `.venv/bin/ruff check src tests scripts` | **0 errors** | Full Python lint coverage (`E`, `F`, `I`, `B`, `S`). |
| `.venv/bin/mypy src scripts` | **0 errors** | Checked all `34` source files. |
| `.venv/bin/pytest -q` | **117 passed, 2 skipped** | Unit, fault-injection, policy/kill-switch, attachments, Temu Borg chat provider, settings/keyring, voice, Kayock Voice, and live integration tests. Live Gemini tool-call coverage stays skipped when `GEMINI_API_KEY` is unset. |
| `cd desktop && npm run typecheck` | **0 errors** | `tsc --noEmit`. |
| `cd desktop && npm test` | **15 passed, 0 failed** | `App.test.tsx` (`5`) + `Overhaul.test.tsx` (`10`). |
| `cd desktop && npm run build` | **Passed** | Vite production bundle (`2276` modules). |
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
│   ├── attachments.py                   # Bounded multi-format chat attachment staging and provider formatting
│   ├── adapters/                        # lm_studio.py, temu_borg.py, homelab.py, calendar_tasks.py, voice.py, kayock_voice.py, registry.py
│   ├── orchestrator/                    # router.py, gemini_provider.py, lm_studio_provider.py, temu_borg_provider.py, openai_chat.py, tools.py, secrets.py
│   └── voice/                           # audio.py (RMS VAD), stt.py (Whisper), tts.py (Piper/spd-say)
├── desktop/
│   ├── package.json & vite.config.ts    # React 19, TypeScript, Vitest, Lucide, Marked, Highlight.js
│   ├── src/
│   │   ├── App.tsx & windowChrome.ts    # Thin shell, global hotkeys, Tauri window chrome wrapper
│   │   ├── stores/                      # layoutStore, telemetryStore, approvalStore, chatStore, settingsStore, kayockVoiceStore
│   │   ├── styles/tokens.css & styles.css # 3 themes, 4 UI scales, class-based hljs tokens, tactile UI
│   │   ├── components/                  # TitleBar, TelemetryHeader, NavRail, ResizeHandle, InspectorPane,
│   │   │                                # ChatWorkspace, MessageList, MessageItem, ChatComposer, AttachmentPreviewModal, MarkdownContent,
│   │   │                                # ToolCallCard, VoiceBar, ApprovalQueue, ExpiryCountdown,
│   │   │                                # ObservabilityView, SettingsView, KayockVoiceMenu, CommandPalette, MechanicalSwitch
│   │   └── __tests__/                   # App.test.tsx & Overhaul.test.tsx (15 Vitest tests)
│   └── src-tauri/
│       ├── tauri.conf.json              # Strict CSP, frameless defaults, MSI/NSIS/deb/AppImage bundling
│       ├── capabilities/default.json    # Scoped window-chrome permissions only
│       └── src/                         # lib.rs, bridge.rs, commands.rs, secrets.rs, shortcuts.rs
├── tests/{unit,fault,integration}/      # 119 Python tests (117 passed, 2 skipped)
├── scripts/                             # build_release.py, create_shortcut.py, rehearse_lifecycle.py, security_audit.py
├── docs/                                # architecture.md, operations.md, permissions.md & docs/images/*
└── evidence/                            # Audit ledger, live verification, qualification & deployment reports
```
