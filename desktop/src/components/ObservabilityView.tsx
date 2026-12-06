import React, { useState } from "react";
import type { BridgeStatus } from "../types";

interface ObservabilityViewProps {
  status: BridgeStatus | null;
  onRefresh: () => void;
}

export const ObservabilityView: React.FC<ObservabilityViewProps> = ({ status, onRefresh }) => {
  const [auditFilter, setAuditFilter] = useState("");

  if (!status) {
    return (
      <section className="card">
        <p className="muted-note">Waiting for bridge status telemetry...</p>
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
    <section aria-label="Observability Dashboard">
      <div className="card chat-toolbar">
        <div>
          <strong>Bridge Telemetry</strong>{" "}
          <span className="muted-note">
            Mode: <code>{status.mode}</code> | Observed: <code>{status.observed_at}</code>
          </span>
        </div>
        <button type="button" className="btn" onClick={onRefresh}>
          Refresh Telemetry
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
                <td><code>{a.service_id}</code></td>
                <td>
                  <span className={`badge badge-${a.indicator}`}>{a.indicator}</span>
                </td>
                <td>{a.status}</td>
                <td>{a.latency_ms} ms</td>
                <td>
                  {a.loaded_count} / {a.total_models}{" "}
                  {a.loaded_models.length ? `(${a.loaded_models.join(", ")})` : ""}
                </td>
                <td>{a.last_error || "none"}</td>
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
                <td><code>{p.tool}</code></td>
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
                <td><code>{ev.timestamp}</code></td>
                <td><code>{ev.event_type}</code></td>
                <td>{ev.outcome}</td>
                <td>{ev.actor}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
};
