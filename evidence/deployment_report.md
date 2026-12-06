# Stage 12 Deployment Verification Report (`tim-mcp-bridge` / `tim-personal-assistant 0.2.0`)

- **Deployment Timestamp (UTC):** `2026-12-06T03:08:04Z` – `2026-12-06T03:09:17Z`
- **Target Host & OS:** `livingroom-MS-7E51` (`Ubuntu 26.04.1 LTS x86_64`)
- **Service Account:** Unprivileged user `livingroom` (loopback `127.0.0.1` only; no `sudo`, no systemd units)
- **GitHub Repository:** `https://github.com/tbwcheatwood-hue/tim-personal-assistant` (tag `v0.2.0`, source commit `a4dd9bbdbddedb3a330f1c95a2966701a82c44d0`)
- **Python Archive Path:** `/home/livingroom/JAWBS/tim-personal-assistant/dist/tim-mcp-bridge-0.2.0.tar.gz`
- **Archive SHA-256:** `b59ce17977c1232bc37e28493607f1910ee14f89495b44274df5cf051872671c` (`sha256sum -c SHA256SUMS`: `OK`)
- **Desktop `.deb` Path (staged for `dpkg -i`):** `/home/livingroom/JAWBS/tim-personal-assistant/dist/Tim Personal Assistant_0.2.0_amd64.deb` (`09722997ada104ea33cf2d78d517e751afd496dc9888e3064d9eca95c313f624`)
- **Pre-Install Backup Snapshot:** `/home/livingroom/backups/tim-mcp-bridge-20261206T030804Z` (`prev_release_path.txt`: `/home/livingroom/apps/tim-mcp-bridge/releases/0.1.0`; SQLite backup: `memory.db.bak`)
- **Installed Release Path:** `/home/livingroom/apps/tim-mcp-bridge/releases/0.2.0` (`62/62` `MANIFEST.json` SHA-256 digests verified; `uv sync --frozen --offline --no-dev --extra voice --python /usr/bin/python3` installed `69` runtime + voice packages in-place)
- **Active Symlink:** `/home/livingroom/apps/tim-mcp-bridge/current -> /home/livingroom/apps/tim-mcp-bridge/releases/0.2.0`
- **Persistent State Directory:** `/home/livingroom/apps/tim-mcp-bridge/data/` (`0700`; `memory.db`, `audit.jsonl`)

## Post-Install Verification Results
1. **Console Scripts & Production Dependency Isolation:**
   - `/home/livingroom/apps/tim-mcp-bridge/current/.venv/bin/tim-mcp-memory-admin --help` exited `0`.
   - `/home/livingroom/apps/tim-mcp-bridge/current/.venv/bin/tim-mcp-desktop-api --help` exited `0`.
   - Verified dev tools (`pytest`, `ruff`, `bandit`, `mypy`) are absent from `/home/livingroom/apps/tim-mcp-bridge/current/.venv` (`DEV_DEPS_ABSENT=ok`).
2. **Live Deployed `stdio` MCP + Direct `curl` Cross-Check:**
   - `bridge_capabilities()`: `version: "0.2.0"`, `mode: "live"`, `read_only_mode: true`, `actions_enabled: false`, `kill_switch_active: false`, adapters `["calendar-tasks", "homelab", "lm-studio", "voice"]`.
   - `service_status("lm-studio")` & `lm_studio_models()`: `status: "healthy"`, `total_count: 15`, `loaded_models: ["qwen3.5-9b", "xlam-1b-fc-r"]` (cross-checked against `curl -sS http://127.0.0.1:1234/v1/models` returning `15` models).
   - `homelab_host_metrics()`: `status: "healthy"`, `untrusted_data: true`, `2` GPUs detected.
   - `calendar_upcoming_events()`: `status: "healthy"`, `untrusted_data: true`.
   - `voice_capabilities()`: `stt_engine: "faster-whisper"`, `tts_engine: "spd-say"`, `capture: "pipewire"`, `playback: "pipewire"`, `preview_first_required: true`, `untrusted_data: true`.
   - `service_status("http://evil.local")`: `status: "rejected"`.
3. **Production Memory Persistence Across Restart & Cleanup:**
   - Session 1 (`stdio`): proposed `install_verify/release_probe` (`prop_3362db72b6984899`); confirmed pre-approval search `count: 0`.
   - Approved via `/home/livingroom/apps/tim-mcp-bridge/current/.venv/bin/tim-mcp-memory-admin approve ... --by operator` (`mem_847bdc80d23e4fa3`).
   - Session 2 (`stdio` restart): verified `memory_get` `found: true`, `value: "v0.2.0-ok"`, `untrusted_data: true`; proposed deletion (`prop_360beb01af234cc4`).
   - Approved deletion via `tim-mcp-memory-admin`; Session 3 (`stdio` restart) verified `memory_get` `found: false` (active production records left clean).
4. **Deployed Dashboard & Authenticated Desktop API Loopback Checks:**
   - Dashboard `GET /`: HTTP `200` with `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Content-Security-Policy`; `GET /api/status`: HTTP `200`, `version: "0.2.0"`, `mode: "live"`.
   - Deployed `bridge.desktop_api --host 127.0.0.1 --token-stdin`: `GET /api/status` without bearer returned HTTP `401`; with ephemeral bearer token returned HTTP `200` and `version: "0.2.0"`.
5. **Host Config Preservation:**
   - `~/.lmstudio/mcp.json` preserved untouched (`{"mcpServers": {}}`).
   - `/home/livingroom/apps/tim-mcp-bridge/releases/0.2.0/.gemini/settings.json` configured with `"trust": false`.
   - Note: `gemini` CLI binary was not present on default non-interactive `PATH` (`gemini: command not found`) during this shell verification; `.gemini/settings.json` was inspected and verified directly on disk.

## Stage 12 Handoff Summary
- **Release/version:** `0.2.0` (`tim-personal-assistant` / `tim-mcp-bridge`)
- **Repository:** `https://github.com/tbwcheatwood-hue/tim-personal-assistant` (`main`, tag `v0.2.0`)
- **Deployed bridge path:** `/home/livingroom/apps/tim-mcp-bridge/current` -> `releases/0.2.0`
- **Backup snapshot:** `/home/livingroom/backups/tim-mcp-bridge-20261206T030804Z` (`0.1.0` preserved for atomic symlink rollback)
- **Desktop `.deb` status:** Built & checksum-verified at `/home/livingroom/JAWBS/tim-personal-assistant/dist/Tim Personal Assistant_0.2.0_amd64.deb`; awaiting Tim's `sudo dpkg -i` install
- **Verdict:** **`PASS`** (Deployed `0.2.0` Bridge Live-Verified; `.deb` Staged)
