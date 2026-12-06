import React, { useState } from "react";
import { bridgeApi } from "../../api";
import type { HotkeyStatus, ShortcutCreateResult, ShortcutStatus } from "../../types";
import { MechanicalSwitch } from "../MechanicalSwitch";
import type { SettingsDraftProps } from "./types";

interface SystemTabProps extends SettingsDraftProps {
  shortcutStatus: ShortcutStatus | null;
  hotkeyStatus?: HotkeyStatus | null;
  onSetLaunchOnStartup: (enabled: boolean) => Promise<void>;
  onCheckShortcut: () => Promise<ShortcutStatus>;
  onCreateShortcut: (includeDesktop: boolean, overwrite: boolean) => Promise<ShortcutCreateResult>;
  onApplyGlobalHotkey?: (hotkey: string) => Promise<HotkeyStatus>;
  onSetMinimizeToTray?: (enabled: boolean) => Promise<boolean>;
  onRunAlertCheck?: () => Promise<void>;
  onNotice: (message: string) => void;
}

export const SystemTab: React.FC<SystemTabProps> = ({
  current,
  setDraft,
  busy,
  runAction,
  onSaveSettings,
  shortcutStatus,
  hotkeyStatus,
  onSetLaunchOnStartup,
  onCheckShortcut,
  onCreateShortcut,
  onApplyGlobalHotkey,
  onSetMinimizeToTray,
  onRunAlertCheck,
  onNotice
}) => {
  const [includeDesktopShortcut, setIncludeDesktopShortcut] = useState(true);
  const [confirmOverwritePaths, setConfirmOverwritePaths] = useState<string[] | null>(null);
  const [snapHotkeyNote, setSnapHotkeyNote] = useState<string | null>(null);
  const [snapshotPath, setSnapshotPath] = useState("");
  const [snapshotPassphrase, setSnapshotPassphrase] = useState("");
  const [snapshotStatus, setSnapshotStatus] = useState<string | null>(null);
  const [peerTokenInput, setPeerTokenInput] = useState("");
  const [peerPassphrase, setPeerPassphrase] = useState("");
  const [peerSyncMsg, setPeerSyncMsg] = useState<string | null>(null);

  const handleShortcutClick = async () => {
    await runAction(async () => {
      const res = await onCreateShortcut(includeDesktopShortcut, false);
      if (res.needs_confirmation) {
        setConfirmOverwritePaths(res.existing_paths);
        return;
      }
      setConfirmOverwritePaths(null);
      onNotice(res.message);
      await onCheckShortcut();
    });
  };

  const handleConfirmShortcutOverwrite = async () => {
    await runAction(async () => {
      const res = await onCreateShortcut(includeDesktopShortcut, true);
      setConfirmOverwritePaths(null);
      onNotice(res.message);
      await onCheckShortcut();
    });
  };

  return (
    <>
      <h3>System Tray &amp; Quick-Summon Hotkey</h3>
      {current ? (
        <div className="settings-grid">
          <MechanicalSwitch
            label="Minimize to System Tray on Close"
            description="Closing the main window hides it to the tray instead of quitting"
            checked={Boolean(current.minimize_to_tray)}
            spread
            variant="accent"
            testId="setting-minimize-to-tray"
            onChange={(next) => {
              setDraft({ ...current, minimize_to_tray: next });
              void runAction(async () => {
                await onSetMinimizeToTray?.(next);
                await onSaveSettings({ minimize_to_tray: next });
              }, `Minimize to tray ${next ? "enabled" : "disabled"}.`);
            }}
          />

          <div className="settings-field">
            <span>Global Quick-Summon Hotkey</span>
            <div className="action-row">
              <input
                type="text"
                className="text-input"
                value={current.quick_summon_hotkey ?? "Alt+Space"}
                onChange={(e) =>
                  setDraft({ ...current, quick_summon_hotkey: e.target.value })
                }
                data-testid="setting-quick-summon-hotkey"
              />
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() =>
                  void runAction(async () => {
                    const hk = (current.quick_summon_hotkey ?? "Alt+Space").trim();
                    await onSaveSettings({ quick_summon_hotkey: hk });
                    if (onApplyGlobalHotkey) {
                      const st = await onApplyGlobalHotkey(hk);
                      if (st.error) {
                        throw new Error(st.error);
                      }
                    }
                  }, "Quick-Summon global hotkey updated.")
                }
                data-testid="save-quick-summon-hotkey-btn"
              >
                Apply Hotkey
              </button>
            </div>
            {hotkeyStatus ? (
              <span className="muted-note" data-testid="hotkey-status-note">
                Status:{" "}
                <span
                  className={`badge ${
                    hotkeyStatus.registered ? "badge-live" : "badge-stale"
                  }`}
                >
                  {hotkeyStatus.registered ? "Registered" : "Not Registered"}
                </span>{" "}
                {hotkeyStatus.wayland_warning ? "(Wayland session detected)" : ""}
                {hotkeyStatus.error ? ` — ${hotkeyStatus.error}` : ""}
              </span>
            ) : null}
          </div>
        </div>
      ) : null}

      <hr className="settings-divider" />

      <h3>Proactive Read-Only Alerts &amp; Daily Briefing</h3>
      {current ? (
        <div className="settings-grid">
          <MechanicalSwitch
            label="Proactive Read-Only Alerts"
            description="Background notifications for upcoming events and homelab thresholds (never mutates state)"
            checked={current.alerts_enabled ?? true}
            spread
            variant="accent"
            testId="setting-alerts-enabled"
            onChange={(next) => setDraft({ ...current, alerts_enabled: next })}
          />
          <MechanicalSwitch
            label="Calendar &amp; Task Reminders"
            description="Alert before upcoming events and overdue open tasks"
            checked={current.alert_calendar_enabled ?? true}
            spread
            onChange={(next) => setDraft({ ...current, alert_calendar_enabled: next })}
          />
          <label className="settings-field">
            <span>Calendar Lead Time (minutes, 1–120)</span>
            <input
              type="number"
              min={1}
              max={120}
              className="text-input"
              value={current.alert_calendar_lead_minutes ?? 15}
              onChange={(e) =>
                setDraft({
                  ...current,
                  alert_calendar_lead_minutes: Number(e.target.value) || 15
                })
              }
            />
          </label>
          <MechanicalSwitch
            label="CPU Temperature Alert"
            checked={current.alert_cpu_temp_enabled ?? true}
            spread
            onChange={(next) => setDraft({ ...current, alert_cpu_temp_enabled: next })}
          />
          <label className="settings-field">
            <span>CPU Temp Threshold (°C)</span>
            <input
              type="number"
              min={40}
              max={115}
              className="text-input"
              value={current.alert_cpu_temp_c ?? 85}
              onChange={(e) =>
                setDraft({ ...current, alert_cpu_temp_c: Number(e.target.value) || 85 })
              }
            />
          </label>
          <MechanicalSwitch
            label="GPU Temperature Alert"
            checked={current.alert_gpu_temp_enabled ?? true}
            spread
            onChange={(next) => setDraft({ ...current, alert_gpu_temp_enabled: next })}
          />
          <label className="settings-field">
            <span>GPU Temp Threshold (°C)</span>
            <input
              type="number"
              min={40}
              max={115}
              className="text-input"
              value={current.alert_gpu_temp_c ?? 85}
              onChange={(e) =>
                setDraft({ ...current, alert_gpu_temp_c: Number(e.target.value) || 85 })
              }
            />
          </label>
          <MechanicalSwitch
            label="Disk Usage Alert"
            checked={current.alert_disk_enabled ?? true}
            spread
            onChange={(next) => setDraft({ ...current, alert_disk_enabled: next })}
          />
          <label className="settings-field">
            <span>Disk Threshold (%)</span>
            <input
              type="number"
              min={50}
              max={99}
              className="text-input"
              value={current.alert_disk_percent ?? 90}
              onChange={(e) =>
                setDraft({ ...current, alert_disk_percent: Number(e.target.value) || 90 })
              }
            />
          </label>
          <MechanicalSwitch
            label="Unreachable Allowlisted Node Alert"
            checked={current.alert_node_unreachable_enabled ?? true}
            spread
            onChange={(next) => setDraft({ ...current, alert_node_unreachable_enabled: next })}
          />
          <label className="settings-field">
            <span>Alert Cooldown (minutes, 1–1440)</span>
            <input
              type="number"
              min={1}
              max={1440}
              className="text-input"
              value={current.alert_cooldown_minutes ?? 30}
              onChange={(e) =>
                setDraft({
                  ...current,
                  alert_cooldown_minutes: Number(e.target.value) || 30
                })
              }
            />
          </label>
          <MechanicalSwitch
            label="Quiet Hours"
            description="Suppress desktop notifications during configured hours"
            checked={current.alert_quiet_hours_enabled ?? false}
            spread
            onChange={(next) => setDraft({ ...current, alert_quiet_hours_enabled: next })}
          />
          <div className="form-row">
            <label className="settings-field">
              <span>Quiet Start (HH:MM)</span>
              <input
                type="text"
                className="text-input"
                value={current.alert_quiet_start ?? "22:00"}
                onChange={(e) => setDraft({ ...current, alert_quiet_start: e.target.value })}
              />
            </label>
            <label className="settings-field">
              <span>Quiet End (HH:MM)</span>
              <input
                type="text"
                className="text-input"
                value={current.alert_quiet_end ?? "07:00"}
                onChange={(e) => setDraft({ ...current, alert_quiet_end: e.target.value })}
              />
            </label>
          </div>

          <MechanicalSwitch
            label="Scheduled Daily Briefing"
            description="Automatically trigger daily briefing notification at the scheduled time"
            checked={current.daily_briefing_enabled ?? false}
            spread
            variant="accent"
            testId="setting-daily-briefing-enabled"
            onChange={(next) => setDraft({ ...current, daily_briefing_enabled: next })}
          />
          <label className="settings-field">
            <span>Daily Briefing Time (24h HH:MM)</span>
            <input
              type="text"
              className="text-input"
              value={current.daily_briefing_time ?? "08:30"}
              onChange={(e) => setDraft({ ...current, daily_briefing_time: e.target.value })}
            />
          </label>

          <div className="action-row">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  await onSaveSettings({
                    alerts_enabled: current.alerts_enabled,
                    alert_calendar_enabled: current.alert_calendar_enabled,
                    alert_calendar_lead_minutes: current.alert_calendar_lead_minutes,
                    alert_cpu_temp_enabled: current.alert_cpu_temp_enabled,
                    alert_cpu_temp_c: current.alert_cpu_temp_c,
                    alert_gpu_temp_enabled: current.alert_gpu_temp_enabled,
                    alert_gpu_temp_c: current.alert_gpu_temp_c,
                    alert_disk_enabled: current.alert_disk_enabled,
                    alert_disk_percent: current.alert_disk_percent,
                    alert_node_unreachable_enabled: current.alert_node_unreachable_enabled,
                    alert_cooldown_minutes: current.alert_cooldown_minutes,
                    alert_quiet_hours_enabled: current.alert_quiet_hours_enabled,
                    alert_quiet_start: current.alert_quiet_start,
                    alert_quiet_end: current.alert_quiet_end,
                    daily_briefing_enabled: current.daily_briefing_enabled,
                    daily_briefing_time: current.daily_briefing_time
                  });
                }, "Proactive alert and Daily Briefing settings saved.")
              }
              data-testid="save-alerts-settings-btn"
            >
              Save Alert &amp; Briefing Settings
            </button>
            {onRunAlertCheck ? (
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() =>
                  void runAction(async () => {
                    await onRunAlertCheck();
                  }, "Proactive read-only alert check completed.")
                }
                data-testid="run-alert-check-btn"
              >
                Run Alert Check Now
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      <hr className="settings-divider" />

      <h3>System Startup &amp; Bridge Preferences</h3>
      {current ? (
        <div className="settings-grid">
          <label className="settings-check-row">
            <input
              type="checkbox"
              checked={current.launch_on_startup}
              onChange={(e) =>
                setDraft({ ...current, launch_on_startup: e.target.checked })
              }
            />
            <span>Launch assistant automatically on desktop login</span>
          </label>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  await onSetLaunchOnStartup(current.launch_on_startup);
                  await onSaveSettings({
                    theme: current.theme,
                    font_scale: current.font_scale,
                    launch_on_startup: current.launch_on_startup
                  });
                }, "Appearance and startup preferences saved.")
              }
            >
              Save Appearance &amp; Startup
            </button>
          </div>
        </div>
      ) : null}

      <label className="settings-field">
        <span>Snap-to-Chat Screen Hotkey (e.g., Alt+Shift+S)</span>
        <div className="action-row">
          <input
            type="text"
            className="text-input"
            value={current?.snap_to_chat_hotkey ?? "Alt+Shift+S"}
            onChange={(e) =>
              current && setDraft({ ...current, snap_to_chat_hotkey: e.target.value })
            }
            data-testid="setting-snap-hotkey"
          />
          <button
            type="button"
            className="btn btn-sm"
            disabled={busy || !current}
            onClick={() =>
              current &&
              void runAction(async () => {
                const hk = (current.snap_to_chat_hotkey ?? "Alt+Shift+S").trim();
                await onSaveSettings({ snap_to_chat_hotkey: hk });
                const res = await bridgeApi.updateSnapHotkey(hk);
                setSnapHotkeyNote(
                  res.registered ? `Registered (${res.hotkey})` : (res.error ?? "Not registered")
                );
              }, "Snap-to-Chat hotkey updated.")
            }
          >
            Apply Snap Hotkey
          </button>
        </div>
        {snapHotkeyNote ? <span className="muted-note">{snapHotkeyNote}</span> : null}
      </label>

      <hr className="settings-divider" />

      <h3>Desktop Shortcut</h3>
      <p className="muted-note">
        App Menu: <code>{shortcutStatus?.app_menu_path ?? "Not checked"}</code> (
        {shortcutStatus?.app_menu_exists ? "exists" : "missing"})
        {shortcutStatus?.desktop_path ? (
          <>
            {" "}
            | Desktop: <code>{shortcutStatus.desktop_path}</code> (
            {shortcutStatus?.desktop_exists ? "exists" : "missing"})
          </>
        ) : null}
      </p>
      <label className="settings-check-row">
        <input
          type="checkbox"
          checked={includeDesktopShortcut}
          onChange={(e) => setIncludeDesktopShortcut(e.target.checked)}
        />
        <span>Also place shortcut on Desktop</span>
      </label>
      <div className="action-row">
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={() => void runAction(async () => void (await onCheckShortcut()))}
        >
          Check Shortcut Status
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => void handleShortcutClick()}
          data-testid="create-shortcut-btn"
        >
          Create / Repair Desktop Shortcut
        </button>
      </div>
      {confirmOverwritePaths && confirmOverwritePaths.length > 0 ? (
        <div className="error-banner" data-testid="shortcut-overwrite-confirm">
          <p>
            Existing shortcut(s) found at{" "}
            <code>{confirmOverwritePaths.join(", ")}</code>. Overwrite cleanly?
          </p>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => void handleConfirmShortcutOverwrite()}
              data-testid="confirm-overwrite-shortcut-btn"
            >
              Confirm Overwrite
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => setConfirmOverwritePaths(null)}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      <hr className="settings-divider" />

      <div data-testid="encrypted-snapshots-section">
        <h3>Encrypted Backup Snapshots (AES-256-GCM + Argon2id)</h3>
        <p className="muted-note">
          Exports databases &amp; settings with SHA-256 verification and atomic restore rollback.
          Secrets, keyring items, and tokens are strictly excluded.
        </p>
        <div className="settings-grid">
          <label className="settings-field">
            <span>Snapshot Archive Path (.timsnap)</span>
            <div className="action-row">
              <input
                type="text"
                className="text-input"
                value={snapshotPath}
                onChange={(e) => setSnapshotPath(e.target.value)}
                placeholder="/home/user/tim-assistant-backup.timsnap"
                data-testid="snapshot-path-input"
              />
              <button
                type="button"
                className="btn btn-sm"
                onClick={() =>
                  void bridgeApi
                    .pickSnapshotSavePath()
                    .then((p) => p && setSnapshotPath(p))
                    .catch(() => {})
                }
              >
                Choose Export File
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() =>
                  void bridgeApi
                    .pickSnapshotOpenPath()
                    .then((p) => p && setSnapshotPath(p))
                    .catch(() => {})
                }
              >
                Choose Restore File
              </button>
            </div>
          </label>
          <label className="settings-field">
            <span>Encryption Passphrase (Min 8 chars, never stored)</span>
            <input
              type="password"
              className="text-input"
              value={snapshotPassphrase}
              onChange={(e) => setSnapshotPassphrase(e.target.value)}
              placeholder="Snapshot passphrase"
              autoComplete="off"
              data-testid="snapshot-passphrase-input"
            />
          </label>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={busy || !snapshotPath.trim() || snapshotPassphrase.length < 8}
              onClick={() =>
                void runAction(async () => {
                  const res = await bridgeApi.exportEncryptedSnapshot(
                    snapshotPath.trim(),
                    snapshotPassphrase
                  );
                  setSnapshotPassphrase("");
                  setSnapshotStatus(
                    `Exported ${res.file_count} files (${res.archive_bytes} B, secrets_excluded=${String(res.secrets_excluded)})`
                  );
                }, "Encrypted snapshot exported.")
              }
              data-testid="export-snapshot-btn"
            >
              Export Encrypted Snapshot
            </button>
            <button
              type="button"
              className="btn btn-danger btn-sm"
              disabled={busy || !snapshotPath.trim() || snapshotPassphrase.length < 8}
              onClick={() =>
                void runAction(async () => {
                  const res = await bridgeApi.restoreEncryptedSnapshot(
                    snapshotPath.trim(),
                    snapshotPassphrase
                  );
                  setSnapshotPassphrase("");
                  setSnapshotStatus(`Restored ${res.file_count} files atomically.`);
                }, "Encrypted snapshot restored.")
              }
              data-testid="restore-snapshot-btn"
            >
              Restore Snapshot
            </button>
          </div>
          {snapshotStatus ? (
            <p className="muted-note" data-testid="snapshot-status-msg">
              {snapshotStatus}
            </p>
          ) : null}
        </div>
      </div>

      <hr className="settings-divider" />

      {current ? (
        <div data-testid="peer-sync-section">
          <h3>Tailscale / Private Peer Sync (Disabled by Default)</h3>
          <p className="muted-note">
            Restricted strictly to loopback, RFC1918, or Tailscale CGNAT (<code>100.64.0.0/10</code>).
            Peers authenticate with an OS keyring token, a one-time replay nonce, and an explicit
            allowlist. The snapshot passphrase stays in the keyring and is never sent to a peer.
          </p>
          <div className="settings-grid">
            <MechanicalSwitch
              label="Enable Tailscale Peer Sync"
              description="Off by default"
              checked={current.peer_sync_enabled ?? false}
              spread
              testId="setting-peer-sync-enabled"
              onChange={(next) => setDraft({ ...current, peer_sync_enabled: next })}
            />
            <label className="settings-field">
              <span>Local Bind Host (Loopback / RFC1918 / 100.64.x.y)</span>
              <input
                type="text"
                className="text-input"
                value={current.peer_sync_bind_host ?? "127.0.0.1"}
                onChange={(e) =>
                  setDraft({ ...current, peer_sync_bind_host: e.target.value })
                }
              />
            </label>
            <label className="settings-field">
              <span>Peer Target URL (e.g., http://100.64.0.2:8770)</span>
              <input
                type="text"
                className="text-input"
                value={current.peer_sync_target_url ?? ""}
                onChange={(e) =>
                  setDraft({ ...current, peer_sync_target_url: e.target.value })
                }
              />
            </label>
            <label className="settings-field">
              <span>Allowed Peer IPs (comma-separated)</span>
              <input
                type="text"
                className="text-input"
                value={(current.peer_sync_allowed_peers ?? []).join(", ")}
                onChange={(e) =>
                  setDraft({
                    ...current,
                    peer_sync_allowed_peers: e.target.value
                      .split(",")
                      .map((item) => item.trim())
                      .filter((item) => item.length > 0)
                  })
                }
                placeholder="100.64.0.2"
              />
            </label>
            <label className="settings-field">
              <span>Pre-Shared Peer Token (OS Keyring)</span>
              <div className="action-row">
                <input
                  type="password"
                  className="text-input"
                  value={peerTokenInput}
                  onChange={(e) => setPeerTokenInput(e.target.value)}
                  placeholder="Min 16 chars stored in OS Keyring"
                  autoComplete="off"
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy || peerTokenInput.trim().length < 16}
                  onClick={() =>
                    void runAction(async () => {
                      await bridgeApi.setApiKey("peer_sync_token", peerTokenInput.trim());
                      setPeerTokenInput("");
                    }, "Peer sync token saved in OS keyring.")
                  }
                >
                  Save Peer Token
                </button>
              </div>
            </label>
            <label className="settings-field">
              <span>Sync Passphrase (OS Keyring, never transmitted)</span>
              <div className="action-row">
                <input
                  type="password"
                  className="text-input"
                  value={peerPassphrase}
                  onChange={(e) => setPeerPassphrase(e.target.value)}
                  placeholder="Shared sync passphrase (min 8 chars)"
                  autoComplete="off"
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy || peerPassphrase.length < 8}
                  onClick={() =>
                    void runAction(async () => {
                      await bridgeApi.setApiKey("peer_sync_passphrase", peerPassphrase);
                      setPeerPassphrase("");
                    }, "Peer sync passphrase saved in OS keyring.")
                  }
                >
                  Save Passphrase
                </button>
              </div>
            </label>
            <div className="action-row">
              <button
                type="button"
                className="btn btn-sm"
                disabled={busy}
                onClick={() =>
                  void runAction(async () => {
                    await onSaveSettings({
                      peer_sync_enabled: current.peer_sync_enabled ?? false,
                      peer_sync_bind_host: current.peer_sync_bind_host ?? "127.0.0.1",
                      peer_sync_port: current.peer_sync_port ?? 8770,
                      peer_sync_target_url: current.peer_sync_target_url ?? "",
                      peer_sync_node_name: current.peer_sync_node_name ?? "",
                      peer_sync_allowed_peers: current.peer_sync_allowed_peers ?? []
                    });
                  }, "Peer sync preferences saved.")
                }
              >
                Save Peer Settings
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={busy || peerPassphrase.length < 8}
                onClick={() =>
                  void runAction(async () => {
                    await bridgeApi.peerSyncPush(peerPassphrase);
                    setPeerPassphrase("");
                    setPeerSyncMsg("Pushed encrypted snapshot to peer.");
                  })
                }
              >
                Push to Peer
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={busy || peerPassphrase.length < 8}
                onClick={() =>
                  void runAction(async () => {
                    await bridgeApi.peerSyncPull(peerPassphrase);
                    setPeerPassphrase("");
                    setPeerSyncMsg("Pulled & restored snapshot from peer.");
                  })
                }
              >
                Pull from Peer
              </button>
            </div>
            {peerSyncMsg ? <p className="muted-note">{peerSyncMsg}</p> : null}
          </div>
        </div>
      ) : null}
    </>
  );
};
