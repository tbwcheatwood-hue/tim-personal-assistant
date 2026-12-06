<p align="center">
  <img src="docs/images/workstation_hero.png" alt="Tim Personal Assistant — Tauri v2 Workstation" width="100%">
</p>

<h1 align="center">Tim Personal Assistant (<code>tim-mcp-bridge</code>)</h1>

<p align="center">
  <strong>Cross-platform Tauri v2 native AI workstation &amp; hardened local MCP bridge/host uniting Gemini API, LM Studio, Temu Borg Swarm, external MCP servers, Local Knowledge Vault RAG, Email Triage, Homelab telemetry, Calendar/Tasks, Kayock Voice TTS, and Argon2id encrypted snapshots &amp; Tailscale peer sync behind server-side policy gates.</strong>
</p>

<p align="center">
  <code>Version: 0.2.0</code> &bull;
  <code>Python &gt;= 3.12</code> &bull;
  <code>Tauri v2 + React 19</code> &bull;
  <code>pytest: 139 passed, 1 skipped</code> &bull;
  <code>Vitest: 23 passed</code> &bull;
  <code>Cargo tests: 12 passed</code> &bull;
  <code>Security Audit: 0 findings</code>
</p>

---

## Overview & Design Principles

**Tim Personal Assistant** (`tim-mcp-bridge`) pairs a fast, keyboard-first **Tauri v2** native desktop workstation with a strict **Python >= 3.12** loopback/stdio backend (`src/bridge/`). Every tool invocation, external MCP call, filesystem folder allowlist, URL allowlist, secret boundary, memory write, email draft, and controlled action is enforced on the server—never only in the UI.

- **Three Chat Providers + Smart Model Router (`router.py`):** Switch manually or let the router select between **Google Gemini**, local **LM Studio** (`http://127.0.0.1:1234`, loopback only), and **Temu Borg** (`http://127.0.0.1:8080`, loopback/LAN/Tailscale allowlist). Supports `manual`, `auto_smart` (complexity/latency fallback), and **`local_only_strict`** (hard server-side block against cloud Gemini routing) across `27` allowlisted tools (`additionalProperties: false`). Usage, TTFT, throughput, and estimated cost are recorded asynchronously in `telemetry_usage.db`.
- **External MCP Client Hub (`mcp_host/` + MCP 2026-07-28 Spec):** Host external `stdio` and Streamable HTTP MCP servers with strict schema validation, isolated environments, per-tool toggles, immutable approval gates on `destructiveHint`/`readOnlyHint=false` write tools, timeouts, response-size caps, async **Tasks** (`tasks/get`, `tasks/update`, `tasks/cancel`), and **Elicitations** (Form mode blocks credential/password fields; URL mode requires explicit consent without auto-opening).
- **Local Knowledge Vault (Offline Hybrid RAG, `vault/`):** Indexes only directories explicitly selected through Tauri's native folder picker (`allowed_vault_folders` + traversal/symlink escape rejection) using SHA-256 change detection, SQLite FTS5, and optional local LM Studio vector embeddings (honest degradation to `fts5_only` when embeddings are offline). Excerpts are injected strictly inside `<untrusted_vault_context untrusted_data="true">` delimiters.
- **Persistent Searchable Chat Threads (`conversations.py`):** Local SQLite + FTS5 full-text search across thread titles, messages, tool outputs, and attachment links, with pinned threads and collapsible sidebar.
- **On-Demand Screen-Region & Clipboard Capture (`capture.rs`):** Strictly user-initiated via global hotkey (`Alt+Shift+S`) or composer button—zero background capture or passive polling. Confines staging PNGs (`0600`) to a symlink-checked `0700` capture directory (`tim-assistant-capture`) and prefers `xdg-desktop-portal` on Wayland.
- **Opt-In Email Triage (`email_triage.py`, disabled by default):** IMAP/Gmail adapter storing credentials exclusively in the OS keyring (`secrets.rs`), bounding IMAP fetches against auto-downloading attachments, stripping HTML, capping outputs, and gating `email_create_draft` to Drafts-only behind explicit human approval (no auto-send path).
- **Encrypted Snapshots & Tailscale Peer Sync (`sync/`):** Exports Argon2id + AES-256-GCM `.timsnap` backups with SHA-256 manifest verification, atomic rollback on restore failures, secret-material rejection on export, and optional Tailscale CGNAT/private-network peer sync (`0.0.0.0`/public IPs rejected).
- **System Tray, Single-Instance, Quick-Summon & Proactive Briefing:** Tauri v2 tray menu (`Open`, `Quick-Summon` via `Alt+Space`, `Read-Only Mode`, `Mute Voice`, `Kill-Switch`, `Quit`), clean sidecar teardown, optional minimize-to-tray, and strictly read-only proactive alerts & daily briefings.
- **Bounded Chat Attachments & Native OS Keyring Secrets:** `20 MiB` per file / `50 MiB` & `10` files per turn staged outside the webview; all secrets (Gemini, Temu Borg, IMAP, Gmail OAuth, MCP HTTP auth, Peer Sync token) live in the OS native keyring (or `0600` per-user fallback) and arrive over one-line `stdin` handshake (`--token-stdin`).

---

## Architecture & Security Trust Zones

<p align="center">
  <img src="docs/images/architecture_v2.png" alt="Tim Personal Assistant v0.2.0 Security Boundaries and Architecture" width="100%">
</p>

```mermaid
flowchart LR
    UI["Tauri v2 Desktop<br/>(React 19 + Strict CSP)"] -->|"Scoped IPC<br/>(withGlobalTauri: false)"| RUST["Rust Sidecar Host<br/>(keyring + capture + hotkey + tray)"]
    RUST -->|"127.0.0.1 Bearer HTTP/SSE<br/>(--token-stdin handshake)"| API["bridge.desktop_api/<br/>&amp; bridge.orchestrator"]
    CLI["Gemini CLI Operator<br/>(stdio JSON-RPC)"] --> SRV["bridge.server<br/>MCP Tool Server"]
    API & SRV --> POL["bridge.policy &amp; tools.py<br/>Allowlists + Kill-Switch + 27 Schemas"]
    POL --> MEM["bridge.memory<br/>SQLite WAL Proposal Queue"]
    POL --> ACT["bridge.actions/<br/>HMAC-SHA256 One-Time Approvals"]
    POL --> MCP["bridge.mcp_host/<br/>Sandboxed External MCP Host"]
    POL --> VLT["bridge.vault/<br/>Allowlisted FTS5 + Embeddings"]
    POL --> REG["AdapterRegistry<br/>(7 Pluggable Adapters)"]
    REG --> A1["LM Studio :1234"]
    REG --> A2["Temu Borg :8080"]
    REG --> A3["Homelab / Tailscale"]
    REG --> A4["Calendar &amp; Tasks"]
    REG --> A5["Voice STT / TTS"]
    REG --> A6["Kayock Voice :8768/:8766"]
    REG --> A7["Email Triage (IMAP/Gmail, Opt-In)"]
```

### Enforced Security & Reliability Controls

| Layer | Guarantees Enforced | Implementation |
|---|---|---|
| **Tauri v2 Host & CSP** | `connect-src 'none'`, `object-src 'none'`, `style-src 'self'`, `script-src 'self'`, `frame-ancestors 'none'`; `withGlobalTauri: false`; `dangerousDisableAssetCspModification: false`; scoped window/shortcut/dialog/notification capabilities only; 2 MiB SSE buffer cap; picker allowlists (`allowed_dropped_paths`, `allowed_vault_folders`). | [`tauri.conf.json`](desktop/src-tauri/tauri.conf.json), [`default.json`](desktop/src-tauri/capabilities/default.json), [`commands.rs`](desktop/src-tauri/src/commands.rs), [`bridge.rs`](desktop/src-tauri/src/bridge.rs) |
| **Loopback & Stdio Auth** | Sidecar binds strictly to `127.0.0.1` on an ephemeral port with 256-bit constant-time `Authorization: Bearer` validation, DNS-rebinding `Host` header rejection (`403`), and automatic child teardown on app exit. | [`desktop_api/`](src/bridge/desktop_api/__init__.py), [`server.py`](src/bridge/server.py) |
| **Network & Tool Policy** | Loopback-only enforcement for LM Studio; loopback/RFC1918/CGNAT/Tailscale allowlists for Homelab, Temu Borg, Kayock Voice, MCP HTTP & Peer Sync; `follow_redirects=False`; `trust_env=False`; `additionalProperties: false` + server-side arg validation on all `27` LLM tools; `local_only_strict` cloud block. | [`policy.py`](src/bridge/policy.py), [`policy_patterns.py`](src/bridge/policy_patterns.py), [`tools.py`](src/bridge/orchestrator/tools.py) |
| **Kill-Switch & Read-Only** | Server-side enforcement blocks chat turns, `memory_propose`, `action_preview`, external MCP writes, `email_create_draft`, `approve_memory_proposal`, and `approve_and_execute_action` whenever Kill-Switch or Read-Only restrictions apply. | [`router.py`](src/bridge/orchestrator/router.py), [`desktop_api/`](src/bridge/desktop_api/__init__.py), [`actions/`](src/bridge/actions/__init__.py), [`mcp_host/`](src/bridge/mcp_host/__init__.py) |
| **Memory, Vault, Sync & Capture** | SQLite WAL namespace isolation & approval queue; Vault traversal/symlink rejection; Argon2id + AES-256-GCM snapshots w/ secret-leakage export blocking & atomic rollback; `0700`/`0600` on-demand screen capture staging. | [`memory.py`](src/bridge/memory.py), [`vault/`](src/bridge/vault/__init__.py), [`sync/`](src/bridge/sync/__init__.py), [`capture.rs`](desktop/src-tauri/src/capture.rs) |
| **Secrets & Audit Logs** | Native OS keyring + `0600` per-user fallback; secrets passed via `stdin` handshake or in-memory override only; redacted JSONL audit trail (`0600`). | [`secrets.rs`](desktop/src-tauri/src/secrets.rs), [`secrets.py`](src/bridge/orchestrator/secrets.py), [`audit.py`](src/bridge/audit.py) |

---

## Workstation UI, Views, Themes & Tactile Controls

<p align="center">
  <img src="docs/images/themes_and_controls.png" alt="Themes, UI Scale, Command Palette, Mechanical Switches, and Approval Queue" width="100%">
</p>

- **8 Dedicated Workspace Views:** **Assistant Chat** (with collapsible FTS5 **Threads** sidebar & daily briefing card), **Calendar & Tasks**, **Homelab**, **Memory**, **Knowledge Vault**, **Approvals**, **Observability** (live telemetry + router usage/latency/cost breakdown + redacted audit logs), and **Settings**.
- **Render-Isolated Performance (`useSyncExternalStore`):** High-frequency telemetry polling (`TelemetryHeader`, `InspectorPane`, `ObservabilityView`) and 1-second approval countdowns (`ExpiryCountdown`) are isolated from `ChatComposer` and `MessageList`, keeping typing and scrolling locked at 60 fps.
- **3 CSS-Variable Theme Presets + Live UI Scale (`90%–130%`):** **Lavender-Olive & Copper (default)**, **Copper-Slate**, and **High-Contrast Mono** persisted cleanly without inline `style={{}}` (`script-src 'self'` CSP compliance).
- **Resizable 3-Pane Workspace, Tray & Quick-Summon Bar:** Left Navigation Rail, Primary Workspace, and collapsible Right Inspector with `requestAnimationFrame` drag dividers, layout persistence, custom frameless or native OS titlebar, compact always-on-top Quick-Summon Bar (`Alt+Space`), and System Tray controls.
- **Markdown, Voice Bar & Safe Approvals:** CSP-safe AST Markdown (`marked.lexer` + `highlight.js` class tokens, zero `dangerouslySetInnerHTML`), Voice Bar (VAD waveform, editable transcript preview, **Stop Audio**), Screen/Clipboard capture controls, and Approval Queue / MCP Elicitation dialogs that **never auto-focus** `Approve Once`.

### Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Alt+Space` *(configurable)* | Toggle global Quick-Summon Bar (desktop shell) |
| `Alt+Shift+S` *(configurable)* | On-demand screen-region capture into composer staging |
| `Ctrl+K` / `Cmd+K` | Open / toggle Command Palette |
| `Ctrl+1` .. `7` / `Cmd+1` .. `7` | Jump to Chat, Approvals, Observability, Settings, Calendar & Tasks, Homelab, Memory |
| `Ctrl+N` / `Cmd+N` | Start a new persistent chat thread |
| `Ctrl+Shift+T` / `Cmd+Shift+T` | Toggle collapsible Threads sidebar |
| `Ctrl+B` / `Cmd+B` | Collapse / expand Right Inspector pane |
| `Enter` / `Shift+Enter` / `Escape` | Send prompt / newline / stop streaming or dismiss modal |

---

## Adapters, Tools & Settings

### 7 Pluggable Service Adapters (`BRIDGE_DISABLED_ADAPTERS`)

| Adapter | Endpoint / Source | Scope & Safety |
|---|---|---|
| `lm-studio` | `http://127.0.0.1:1234` | Read-only `/v1/models` & `/api/v0/models` health + inventory, bounded payloads, `untrusted_data: true`. |
| `temu-borg` | `http://127.0.0.1:8080` *(local/LAN/Tailscale allowlist)* | Chat provider via `POST /v1/chat/completions`, plus read-only `/health`, `/api/node/identity`, `/v1/models`, and `/orchestrator/status`. Bearer key from the OS keyring when gateway auth is on. |
| `homelab` | Local host + `homelab_allowlist.json` | CPU/RAM/disk/temp/GPU metrics, allowlisted `systemd`/`windows_service`/`http_loopback` & Tailscale/LAN health checks; approved restarts/SHA-256 maintenance scripts gated via `actions/`. |
| `calendar-tasks` | Local SQLite WAL (`calendar_tasks.db`) | Read-only upcoming events, task search, daily briefing, optional HTTPS/loopback read-only sync; mutations gated via `actions/`. |
| `voice` | Local `faster-whisper` + `piper` / `spd-say` / Kayock | Local RMS VAD capture, optional device index/name forwarding, Stage 05 preview-first TTS + explicit consent gate. |
| `kayock-voice` | `http://127.0.0.1:8768` / `https://127.0.0.1:8766` *(local/LAN allowlist)* | Dual-mode OpenAI Speech Adapter + Native Kayock Voice server (`Piper` + `RVC` profiles), `RVC_CUDA_GRAPH=0` check, bounded payloads, Stage 05 preview-first playback + consent gate. |
| `email-triage` | IMAP / Gmail REST *(disabled by default)* | Read-only bounded triage & snippet search (no attachment auto-download, stripped HTML, keyring credentials); `email_create_draft` saves to Drafts only with human approval (zero send path). |

### Allowlisted LLM Tools (`27` Total, `additionalProperties: false`)

- **Core & Inference:** `bridge_capabilities`, `service_status`, `lm_studio_models`
- **Temu Borg:** `temu_borg_status`, `temu_borg_node_identity`, `temu_borg_models`, `temu_borg_orchestrator_status`
- **Homelab:** `homelab_host_metrics`, `homelab_service_status`, `homelab_node_status`
- **Calendar & Tasks:** `calendar_upcoming_events`, `tasks_search`, `daily_briefing`
- **Voice & Kayock Voice:** `voice_capabilities`, `voice_tts_preview`, `kayock_voice_status`, `kayock_voice_list_voices`
- **External MCP & Knowledge Vault:** `mcp_list_tools`, `mcp_call_tool` (routes writes through `action_preview`), `vault_search`
- **Email Triage (Opt-In):** `email_triage_unread`, `email_triage_search`, `email_triage_thread`
- **Memory & Controlled Actions:** `memory_search`, `memory_get`, `memory_propose` (queue-only), `action_preview` (queue-only)

### 7-Tab Settings Menu & Cross-Platform Shortcuts

- **API & Models:** Masked Gemini & Temu Borg API keys (OS Keyring), live `Test Connection`, smart routing mode (`manual` / `auto_smart` / `local_only_strict`), model & pricing settings, and allowlisted base URLs.
- **Adapters & Homelab:** Enable/disable switches for adapters (including opt-in Email Triage IMAP/Gmail config) + validated Homelab allowlist editor preserving SHA-256-pinned maintenance scripts.
- **MCP Hub (`McpHubTab.tsx`):** Add/remove external `stdio` and Streamable HTTP MCP servers, enable/disable servers, inspect live status (`LIVE / UNAVAILABLE`), set read-only vs. approval-gated policies, and manage per-tool switches.
- **Security & Approvals:** Read-Only / Controlled Actions / Kill-Switch controls, approval TTL (`30–600s`), audit retention (`1–365d`), and dashboard buffer size.
- **Voice & Audio:** Microphone selector, Whisper model, TTS engine (`auto` / `kayock` / `piper` / `spd-say`), and Stage 05 preview-before-playback toggle.
- **Kayock Voice:** Dual-mode endpoint config, Piper/RVC profiles, device/volume controls, Stage 05 preview synthesis, and `RVC_CUDA_GRAPH=0` safety telemetry.
- **Appearance & System:** 3 Theme Presets, 4 UI Scales, Titlebar/Layout reset, Global Quick-Summon & Screen-Capture hotkeys, System Tray close behavior, launch-on-startup, desktop shortcut creator, **Argon2id Encrypted Snapshot Export/Restore**, and **Tailscale Peer Sync** config/push/pull.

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

# 2. Or build the release native desktop binary & bundles (.deb / .AppImage)
cd desktop && npm run build && npx tauri build

# 3. Create / repair cross-platform desktop & menu shortcuts via helper script
.venv/bin/python scripts/create_shortcut.py --desktop --yes

# 4. Build versioned standalone release tarball + SHA256SUMS
.venv/bin/python scripts/build_release.py

# 5. Run standalone CLI services (optional)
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
| `BRIDGE_MEMORY_DB` | `./data/memory.db` | SQLite shared memory DB path (`conversations.db`, `vault.db`, `telemetry_usage.db`, `calendar_tasks.db`, `actions.db` alongside) |
| `BRIDGE_AUDIT_LOG` | `<db_dir>/audit.jsonl` | Redacted JSONL audit log path (`0600`) |
| `KAYOCK_VOICE_ENABLED` | `true` | Enable Kayock Voice Piper/RVC TTS integration |
| `KAYOCK_VOICE_MODE` | `openai_adapter` | Kayock Voice mode (`openai_adapter` or `native`) |
| `KAYOCK_VOICE_ENDPOINT` | `http://127.0.0.1:8768` | Allowlisted Kayock Voice base URL |

---

## Verification Matrix

| Check | Result | Scope / Notes |
|---|---|---|
| `.venv/bin/python scripts/security_audit.py` | **0 findings** | Static security audit over `209` tracked repository files, CSP (`connect-src 'none'`, `object-src 'none'`), `withGlobalTauri: false`, `dangerousDisableAssetCspModification: false`, and capabilities; `bandit` & `pip-audit` not installed in `.venv`. |
| `.venv/bin/pytest -q` | **139 passed, 1 skipped** | Unit, fault-injection, policy/kill-switch, MCP Host (`mcp_host/`), Knowledge Vault (`vault/`), Smart Router & Usage Telemetry, Email Triage, Encrypted Snapshots & Tailscale Peer Sync, Conversations FTS5, Proactive Alerts, Voice/Kayock, and live integration tests. Live Gemini API tool-call test skips when `GEMINI_API_KEY` is unset. |
| `cd desktop && npx tsc --noEmit` | **0 errors** | Full TypeScript strict typecheck. |
| `cd desktop && npm test -- --run` | **23 passed, 0 failed** | `App.test.tsx` (`5`), `Overhaul.test.tsx` (`10`), `Upgrade.test.tsx` (`4`), and `Expansion.test.tsx` (`4`). |
| `cd desktop && npm run build` | **Passed** | Vite production bundle (`2292` modules). |
| `cd desktop/src-tauri && cargo test` | **12 passed, 0 failed** | Rust compilation + IPC bounds, SSE splitting, ephemeral port/token, `0600` secret fallback, capture `0700`/`0600` staging, picker allowlists (`allowed_dropped_paths`, `allowed_vault_folders`), shortcut idempotency, and live sidecar lifecycle test. |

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
│   ├── desktop_api/                     # app.py, common.py, chat.py, approvals.py, adapters.py, settings.py, attachments.py, voice.py, mcp_hub.py, vault.py, sync.py
│   ├── actions/                         # core.py (queue/expiry/HMAC/kill-switch), calendar.py, homelab.py, voice.py, temu_borg.py, email.py, mcp_external.py
│   ├── mcp_host/                        # manager.py, transports.py, sandbox.py, models.py (MCP 2026-07-28 Host)
│   ├── vault/                           # store.py, indexer.py, retriever.py (allowlisted FTS5 + vector RAG)
│   ├── sync/                            # snapshot.py (Argon2id + AES-256-GCM), peer_sync.py (Tailscale CGNAT/private)
│   ├── conversations.py                 # Persistent SQLite + FTS5 chat threads & search
│   ├── telemetry_usage.py               # Asynchronous SQLite WAL token/latency/cost telemetry
│   ├── proactive.py                     # Read-only alert checks & daily briefing builder
│   ├── policy.py & policy_patterns.py   # URL/host/IP allowlists, path validation, bounded HTTP, secret redaction
│   ├── audit.py                         # Redacted stderr + 0600 audit.jsonl logger
│   ├── settings_store.py                # 0600 non-secret settings & allowlist persistence
│   ├── memory.py & memory_admin.py      # SQLite WAL shared memory & operator CLI
│   ├── dashboard.py                     # Standalone loopback read-only web UI
│   ├── attachments.py                   # Bounded multi-format chat attachment staging and provider formatting
│   ├── adapters/                        # lm_studio.py, temu_borg.py, homelab.py, calendar_tasks.py, voice.py, kayock_voice.py, email_triage.py, registry.py
│   ├── orchestrator/                    # router.py, gemini_provider.py, lm_studio_provider.py, temu_borg_provider.py, openai_chat.py, tools.py, secrets.py
│   └── voice/                           # audio.py (RMS VAD), stt.py (Whisper), tts.py (Piper/spd-say)
├── desktop/
│   ├── package.json & vite.config.ts    # React 19, TypeScript, Vitest, Lucide, Marked, Highlight.js
│   ├── src/
│   │   ├── App.tsx & windowChrome.ts    # Thin shell, global hotkeys, Tauri window chrome wrapper
│   │   ├── stores/                      # layoutStore, telemetryStore, approvalStore, chatStore, threadStore, alertStore, settingsStore, kayockVoiceStore
│   │   ├── styles/tokens.css & styles.css # 3 themes, 4 UI scales, class-based hljs tokens, tactile UI
│   │   ├── components/                  # TitleBar, TelemetryHeader, NavRail, ResizeHandle, InspectorPane,
│   │   │                                # ChatWorkspace, ThreadsSidebar, QuickSummonBar, MessageList, MessageItem, ChatComposer, AttachmentPreviewModal, MarkdownContent,
│   │   │                                # ToolCallCard, VoiceBar, ApprovalQueue, ExpiryCountdown, DailyBriefingCard,
│   │   │                                # CalendarTasksView, HomelabView, MemoryView, VaultView, ObservabilityView, SettingsView, settings/*, KayockVoiceMenu, CommandPalette, MechanicalSwitch
│   │   └── __tests__/                   # App.test.tsx, Overhaul.test.tsx, Upgrade.test.tsx, Expansion.test.tsx (23 Vitest tests)
│   └── src-tauri/
│       ├── tauri.conf.json              # Strict CSP, frameless defaults, MSI/NSIS/deb/AppImage bundling
│       ├── capabilities/default.json    # Scoped window, tray, global-shortcut, dialog & notification permissions
│       └── src/                         # lib.rs, bridge.rs, commands.rs, secrets.rs, shortcuts.rs, tray.rs, hotkey.rs, capture.rs
├── tests/{unit,fault,integration}/      # 140 Python tests (139 passed, 1 skipped)
├── scripts/                             # build_release.py, create_shortcut.py, rehearse_lifecycle.py, security_audit.py
├── docs/                                # architecture.md, operations.md, permissions.md & docs/images/*
└── evidence/                            # Audit ledger, live verification, qualification & deployment reports
```
