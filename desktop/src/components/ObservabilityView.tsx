import React, { useState } from "react";
import { RefreshCw } from "lucide-react";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";

export const ObservabilityView: React.FC = React.memo(() => {
  const status = useTelemetrySelector((s) => s.status);
  const [auditFilter, setAuditFilter] = useState("");

  if (!status) {
    return (
      <section className="card unavailable-card" data-testid="observability-unavailable">
        <span>
          <span className="badge badge-unavailable">UNAVAILABLE</span> Bridge telemetry not yet
          available.
        </span>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void telemetryStore.refreshStatus()}
        >
          <RefreshCw size={12} aria-hidden="true" />
          <span>Retry</span>
        </button>
      </section>
    );
  }

  const needle = auditFilter.trim().toLowerCase();
  const filteredEvents = status.audit_events.filter((ev) => {
    if (!needle) return true;
    return (
      ev.event_type.toLowerCase().includes(needle) ||
      ev.outcome.toLowerCase().includes(needle) ||
      ev.actor.toLowerCase().includes(needle)
    );
  });

  return (
    <section aria-label="Observability Dashboard" data-testid="observability-view">
      <div className="card chat-toolbar">
        <div>
          <strong>Bridge Telemetry</strong>{" "}
          <span className="muted-note">
            Mode: <code>{status.mode}</code> | Observed: <code>{status.observed_at}</code>
          </span>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void telemetryStore.refreshStatus()}
        >
          <RefreshCw size={12} aria-hidden="true" />
          <span>Refresh Telemetry</span>
        </button>
      </div>

      <div className="card">
        <h2>Adapters</h2>
        <table className="data-table">
          <thead>
            <tr>
              <th>Service</th>
              <th>Indicator</th>
              <th>Status</th>
              <th>Latency</th>
              <th>Loaded Models</th>
              <th>Last Error</th>
            </tr>
          </thead>
          <tbody>
            {status.adapters.map((a) => (
              <tr key={a.service_id}>
                <td>
                  <code>{a.service_id}</code>
                </td>
                <td>
                  <span className={`badge badge-${a.indicator}`}>{a.indicator}</span>
                </td>
                <td>{a.status}</td>
                <td className="mono">{a.latency_ms} ms</td>
                <td>
                  {a.loaded_count} / {a.total_models}{" "}
                  {a.loaded_models.length ? `(${a.loaded_models.join(", ")})` : ""}
                </td>
                <td>
                  {a.indicator === "unavailable" || a.last_error ? (
                    <span className="safety-left">
                      <span>{a.last_error || "unavailable"}</span>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void telemetryStore.refreshStatus()}
                      >
                        Retry
                      </button>
                    </span>
                  ) : (
                    "none"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h2>Effective Tool Permissions</h2>
        <table className="data-table">
          <thead>
            <tr>
              <th>Tool</th>
              <th>Scope</th>
              <th>Enabled</th>
            </tr>
          </thead>
          <tbody>
            {status.tool_permissions.map((p) => (
              <tr key={p.tool}>
                <td>
                  <code>{p.tool}</code>
                </td>
                <td>{p.scope}</td>
                <td>
                  <span className={`badge ${p.enabled ? "badge-live" : "badge-unavailable"}`}>
                    {String(p.enabled)}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <div className="chat-toolbar">
          <h2>Recent Redacted Audit Events</h2>
          <input
            type="text"
            className="text-input"
            placeholder="Filter event, outcome, actor..."
            value={auditFilter}
            onChange={(e) => setAuditFilter(e.target.value)}
          />
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Event</th>
              <th>Outcome</th>
              <th>Actor</th>
            </tr>
          </thead>
          <tbody>
            {filteredEvents.map((ev, idx) => (
              <tr key={`${ev.timestamp}-${idx}`}>
                <td>
                  <code>{ev.timestamp}</code>
                </td>
                <td>
                  <code>{ev.event_type}</code>
                </td>
                <td>{ev.outcome}</td>
                <td>{ev.actor}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
});

ObservabilityView.displayName = "ObservabilityView";
