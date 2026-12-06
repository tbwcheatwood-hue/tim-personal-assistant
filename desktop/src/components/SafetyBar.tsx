import React from "react";
import type { BridgeLifecycleEvent, SafetyState } from "../types";

interface SafetyBarProps {
  version: string;
  lifecycle: BridgeLifecycleEvent;
  safety: SafetyState;
  busy: boolean;
  onToggleReadOnly: () => void;
  onToggleActions: () => void;
  onToggleKillSwitch: () => void;
  onRestart: () => void;
}

export const SafetyBar: React.FC<SafetyBarProps> = ({
  version,
  lifecycle,
  safety,
  busy,
  onToggleReadOnly,
  onToggleActions,
  onToggleKillSwitch,
  onRestart
}) => {
  const statusClass =
    lifecycle.state === "connected"
      ? "badge-live"
      : lifecycle.state === "restarting" || lifecycle.state === "stale"
        ? "badge-stale"
        : "badge-unavailable";

  return (
    <header className="safety-bar">
      <div className="safety-left">
        <span className="brand-title">Tim Personal Assistant</span>
        <span className="badge badge-neutral">v{version || "0.1.0"}</span>
        <span className={`badge ${statusClass}`} data-testid="bridge-lifecycle-badge">
          {lifecycle.state}
        </span>
        {lifecycle.detail ? <span className="muted-note">{lifecycle.detail}</span> : null}
        {lifecycle.state === "disconnected" ? (
          <button type="button" className="btn btn-primary" disabled={busy} onClick={onRestart}>
            Reconnect Bridge
          </button>
        ) : null}
      </div>

      <div className="safety-right">
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={onToggleReadOnly}
          data-testid="toggle-read-only"
        >
          Read-Only: {safety.read_only_mode ? "ON" : "OFF"}
        </button>
        <button
          type="button"
          className="btn"
          disabled={busy || safety.read_only_mode}
          onClick={onToggleActions}
          data-testid="toggle-actions"
        >
          Actions: {safety.actions_enabled ? "ENABLED" : "DISABLED"}
        </button>
        <button
          type="button"
          className={safety.kill_switch ? "btn btn-kill-active" : "btn btn-danger"}
          disabled={busy}
          onClick={onToggleKillSwitch}
          data-testid="toggle-kill-switch"
        >
          {safety.kill_switch ? "KILL-SWITCH ACTIVE (RESUME)" : "KILL-SWITCH"}
        </button>
      </div>
    </header>
  );
};
