import React from "react";
import { Activity, Bell, Cpu, RefreshCw, ShieldAlert } from "lucide-react";
import { bridgeApi } from "../api";
import { approvalStore } from "../stores/approvalStore";
import { chatStore, useChatSelector } from "../stores/chatStore";
import { layoutStore } from "../stores/layoutStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import { MechanicalSwitch } from "./MechanicalSwitch";

function badgeClass(state: string): string {
  if (state === "connected" || state === "live") return "badge badge-live";
  if (state === "stale" || state === "restarting") return "badge badge-stale";
  if (state === "simulated") return "badge badge-simulated";
  return "badge badge-unavailable";
}

export const TelemetryHeader: React.FC = React.memo(() => {
  const status = useTelemetrySelector((s) => s.status);
  const lifecycle = useTelemetrySelector((s) => s.lifecycle);
  const safety = useTelemetrySelector((s) => s.safety);
  const safetyBusy = useTelemetrySelector((s) => s.safetyBusy);
  const temuBorg = useTelemetrySelector((s) => s.temuBorgAdapter);
  const pendingTotal = useTelemetrySelector((s) => s.pendingTotal);
  const provider = useChatSelector((s) => s.provider);
  const model = useChatSelector((s) => s.model);

  const handleRestart = async () => {
    try {
      await bridgeApi.restartBridge();
      await Promise.all([
        telemetryStore.refreshStatus(),
        chatStore.refreshModels(),
        approvalStore.refreshQueue()
      ]);
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const borgIndicator = temuBorg?.indicator ?? "unavailable";
  const borgLabel = temuBorg
    ? `Temu Borg ${borgIndicator.toUpperCase()} (${temuBorg.latency_ms} ms)`
    : "Temu Borg UNAVAILABLE";

  return (
    <header className="telemetry-header" data-testid="telemetry-header" aria-label="Telemetry Header">
      <div className="telemetry-left">
        <span className="brand-title">TIM // WORKSTATION</span>
        <span className="badge badge-neutral">v{status?.version ?? "0.2.0"}</span>

        <span
          className={badgeClass(lifecycle.state)}
          data-testid="bridge-health-badge"
          title={lifecycle.detail ?? undefined}
        >
          <Activity size={11} aria-hidden="true" />
          Bridge: {lifecycle.state}
        </span>

        {lifecycle.state === "disconnected" ? (
          <button
            type="button"
            className="btn btn-sm"
            disabled={safetyBusy}
            onClick={() => void handleRestart()}
          >
            <RefreshCw size={12} aria-hidden="true" />
            Restart Bridge
          </button>
        ) : null}

        <button
          type="button"
          className="telemetry-pill-btn"
          data-testid="active-model-pill"
          onClick={() => layoutStore.setCommandPaletteOpen(true)}
          title="Switch model via Command Palette (Ctrl+K)"
        >
          <Cpu size={12} aria-hidden="true" />
          <span>{provider === "gemini" ? "Gemini" : "LM Studio"}:</span>
          <code>{model}</code>
        </button>

        <span
          className={badgeClass(borgIndicator)}
          data-testid="temu-borg-pill"
          title={temuBorg?.last_error ?? temuBorg?.source ?? "http://127.0.0.1:8080"}
        >
          {borgLabel}
        </span>

        <button
          type="button"
          className="telemetry-pill-btn"
          data-testid="header-pending-badge"
          onClick={() => {
            layoutStore.setActiveTab("approvals");
            void approvalStore.refreshQueue();
          }}
        >
          <Bell size={12} aria-hidden="true" />
          <span>Pending</span>
          <span className={`badge ${pendingTotal > 0 ? "badge-stale" : "badge-neutral"}`}>
            {pendingTotal}
          </span>
        </button>
      </div>

      <div className="telemetry-right">
        <MechanicalSwitch
          label={`Read-Only: ${safety.read_only_mode ? "ON" : "OFF"}`}
          checked={safety.read_only_mode}
          disabled={safetyBusy}
          variant="accent"
          testId="toggle-read-only"
          onChange={() => void telemetryStore.toggleReadOnly()}
        />

        <button
          type="button"
          className={`btn btn-sm ${safety.actions_enabled ? "btn-success" : ""}`}
          disabled={safetyBusy || safety.read_only_mode || safety.kill_switch}
          onClick={() => void telemetryStore.toggleActions()}
          data-testid="toggle-actions"
        >
          Actions: {safety.actions_enabled ? "ENABLED" : "OFF"}
        </button>

        <MechanicalSwitch
          label={safety.kill_switch ? "KILL-SWITCH ACTIVE" : "Kill-Switch"}
          checked={safety.kill_switch}
          disabled={safetyBusy}
          variant="danger"
          testId="toggle-kill-switch"
          onChange={() => void telemetryStore.toggleKillSwitch()}
        />

        {safety.kill_switch ? (
          <span className="badge badge-danger">
            <ShieldAlert size={11} aria-hidden="true" />
            HALTED
          </span>
        ) : null}
      </div>
    </header>
  );
});

TelemetryHeader.displayName = "TelemetryHeader";
