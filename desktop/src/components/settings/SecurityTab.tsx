import React from "react";
import type { SafetyState } from "../../types";
import { MechanicalSwitch } from "../MechanicalSwitch";
import type { SettingsDraftProps } from "./types";

interface SecurityTabProps extends SettingsDraftProps {
  safety: SafetyState;
  onToggleSafety: (patch: {
    readOnlyMode?: boolean;
    actionsEnabled?: boolean;
    killSwitch?: boolean;
  }) => Promise<void>;
}

export const SecurityTab: React.FC<SecurityTabProps> = ({
  current,
  setDraft,
  busy,
  runAction,
  onSaveSettings,
  safety,
  onToggleSafety
}) => {
  return (
    <div className="card" data-testid="settings-section-security">
      <h3>Runtime Security Boundaries</h3>
      <div className="settings-toggle-list">
        <MechanicalSwitch
          label={`Read-Only Mode (${safety.read_only_mode ? "ON" : "OFF"})`}
          description="Blocks all state-changing tool proposals and actions"
          checked={safety.read_only_mode}
          spread
          variant="accent"
          onChange={() =>
            void runAction(async () => {
              await onToggleSafety({ readOnlyMode: !safety.read_only_mode });
            })
          }
        />
        <MechanicalSwitch
          label={`Controlled Actions (${safety.actions_enabled ? "ENABLED" : "DISABLED"})`}
          description="Requires Read-Only Mode OFF plus explicit operator approval per action"
          checked={safety.actions_enabled}
          spread
          onChange={() =>
            void runAction(async () => {
              await onToggleSafety({ actionsEnabled: !safety.actions_enabled });
            })
          }
        />
        <MechanicalSwitch
          label={`Kill Switch (${safety.kill_switch ? "ENGAGED" : "Ready"})`}
          description="Immediately halts assistant execution and controlled actions"
          checked={safety.kill_switch}
          spread
          variant="danger"
          onChange={() =>
            void runAction(async () => {
              await onToggleSafety({ killSwitch: !safety.kill_switch });
            })
          }
        />
      </div>

      <hr className="settings-divider" />

      <h3>Approval Expiry &amp; Audit Retention</h3>
      {current ? (
        <div className="settings-grid">
          <label className="settings-field">
            <span>Approval Timeout (seconds, 30–600)</span>
            <input
              type="number"
              min={30}
              max={600}
              className="text-input"
              value={current.approval_ttl_seconds}
              onChange={(e) =>
                setDraft({
                  ...current,
                  approval_ttl_seconds: Number(e.target.value) || 120
                })
              }
              data-testid="setting-approval-ttl"
            />
          </label>
          <label className="settings-field">
            <span>Audit Log Retention (days, 1–365)</span>
            <input
              type="number"
              min={1}
              max={365}
              className="text-input"
              value={current.audit_retention_days}
              onChange={(e) =>
                setDraft({
                  ...current,
                  audit_retention_days: Number(e.target.value) || 30
                })
              }
            />
          </label>
          <label className="settings-field">
            <span>Dashboard Audit Buffer Size (50–5000)</span>
            <input
              type="number"
              min={50}
              max={5000}
              className="text-input"
              value={current.audit_max_events}
              onChange={(e) =>
                setDraft({
                  ...current,
                  audit_max_events: Number(e.target.value) || 200
                })
              }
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
                    approval_ttl_seconds: current.approval_ttl_seconds,
                    audit_retention_days: current.audit_retention_days,
                    audit_max_events: current.audit_max_events
                  });
                }, "Approval & audit settings saved.")
              }
              data-testid="save-security-settings-btn"
            >
              Save Security Settings
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
};
