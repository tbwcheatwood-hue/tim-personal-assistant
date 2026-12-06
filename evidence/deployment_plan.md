# Stage 12 Production Deployment Plan (`tim-mcp-bridge` / `tim-personal-assistant 0.2.0`)

**Status:** **Approved & Executed** (`CONDITIONAL PASS` on Linux `0.2.0` bridge & `.deb` bundle per `evidence/qualification_report.md`; see `evidence/deployment_report.md` for live verification results).

## 1. Qualified Release Artifacts
- **Repository:** `https://github.com/tbwcheatwood-hue/tim-personal-assistant` (branch `main`, tag `v0.2.0`)
- **Local Workspace:** `/home/livingroom/JAWBS/tim-personal-assistant`
- **Python Release Archive:** `/home/livingroom/JAWBS/tim-personal-assistant/dist/tim-mcp-bridge-0.2.0.tar.gz` (`62` tracked files)
- **Archive SHA-256:** `b59ce17977c1232bc37e28493607f1910ee14f89495b44274df5cf051872671c`
- **Linux Desktop Package (`.deb`):** `/home/livingroom/JAWBS/tim-personal-assistant/dist/Tim Personal Assistant_0.2.0_amd64.deb` (`4856868` bytes)
- **Linux `.deb` SHA-256:** `09722997ada104ea33cf2d78d517e751afd496dc9888e3064d9eca95c313f624`
- **Target Host & OS:** `livingroom-MS-7E51` (`Ubuntu 26.04.1 LTS x86_64`)

## 2. Least-Privilege & Atomic Release Layout
- **Service Account:** Unprivileged user `livingroom` (loopback `127.0.0.1` only; zero `sudo` usage for bridge deployment).
- **Persistent Runtime Data (`0700`):** `$HOME/apps/tim-mcp-bridge/data/` (`memory.db`, `audit.jsonl`, `calendar_tasks.db`).
- **Versioned Release Root:** `$HOME/apps/tim-mcp-bridge/releases/0.2.0/` (`.venv` synced offline in-place with `/usr/bin/python3` (`3.14.4`) `--no-dev --extra voice`).
- **Active Release Symlink:** `$HOME/apps/tim-mcp-bridge/current -> $HOME/apps/tim-mcp-bridge/releases/0.2.0` (`0.1.0` preserved at `releases/0.1.0` for instant rollback).
- **Config Preservation:**
  - `~/.lmstudio/mcp.json` preserved untouched (`{"mcpServers": {}}`).
  - Deployed `.gemini/settings.json` configured at `/home/livingroom/apps/tim-mcp-bridge/releases/0.2.0/.gemini/settings.json` with `"trust": false`, `includeTools` limited to the 14 safe/read-only/proposal MCP tools, and `env` pointing to `$HOME/apps/tim-mcp-bridge/data/`.

## 3. Desktop `.deb` Installation (Operator Interactive Command)
System package installation requires `sudo` and is left to Tim's interactive terminal:
```bash
sudo dpkg -i "/home/livingroom/JAWBS/tim-personal-assistant/dist/Tim Personal Assistant_0.2.0_amd64.deb"
BRIDGE_REPO_ROOT=/home/livingroom/apps/tim-mcp-bridge/current tim-personal-assistant
```

## 4. Rollback Procedure
```bash
BACKUP_DIR="/home/livingroom/backups/tim-mcp-bridge-20261206T030804Z"
PREV_REL=$(cat "$BACKUP_DIR/prev_release_path.txt")
ln -sfn "$PREV_REL" "$HOME/apps/tim-mcp-bridge/current"
"$HOME/apps/tim-mcp-bridge/current/.venv/bin/python" -m bridge.memory_admin \
  --db "$HOME/apps/tim-mcp-bridge/data/memory.db" \
  restore "$BACKUP_DIR/memory.db.bak"
```
