import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { bridgeApi } from "../api";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import type { UsageTelemetryResponse } from "../types";

const UsageTelemetryPanel: React.FC = React.memo(() => {
  const [usage, setUsage] = useState<UsageTelemetryResponse | null>(null);
  const [loading, setLoading] = useState(false);

  const loadUsage = useCallback(async () => {
    setLoading(true);
    try {
      const res = await bridgeApi.getUsageTelemetry?.(30);
      if (res) setUsage(res);
    } catch {
      // Optional telemetry ledger
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadUsage();
  }, [loadUsage]);

  const maxLatencyMs = Math.max(
    1,
    ...(usage?.latency_trend.map((pt) => pt.first_token_latency_ms) ?? [1])
  );

  return (
    <div className="card" data-testid="usage-telemetry-panel">
      <div className="chat-toolbar">
        <h2>Model Routing &amp; Usage Telemetry (30d)</h2>
        <button
          type="button"
          className="btn btn-sm"
          disabled={loading}
          onClick={() => void loadUsage()}
        >
          <RefreshCw size={12} aria-hidden="true" />
          <span>Refresh Usage</span>
        </button>
      </div>
      {!usage ? (
        <p className="muted-note">No routed usage turns recorded yet.</p>
      ) : (
        <>
          <div className="kpi-row">
            <div className="subcard">
              <span className="muted-note">Turns</span>
              <strong>{usage.total_turns}</strong>
            </div>
            <div className="subcard">
              <span className="muted-note">Total Tokens</span>
              <strong>{usage.total_tokens.toLocaleString()}</strong>
            </div>
            <div className="subcard">
              <span className="muted-note">Avg Throughput</span>
              <strong>{usage.avg_tokens_per_sec} tok/s</strong>
            </div>
            <div className="subcard">
              <span className="muted-note">Avg First Token</span>
              <strong>{usage.avg_first_token_latency_ms} ms</strong>
            </div>
            <div className="subcard">
              <span className="muted-note">Est. Gemini Spend</span>
              <strong>${usage.estimated_gemini_spend_usd.toFixed(4)}</strong>
            </div>
          </div>

          {usage.by_provider.length > 0 ? (
            <table className="data-table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Turns</th>
                  <th>Prompt / Completion</th>
                  <th>Avg tok/s</th>
                  <th>Avg TTFT</th>
                  <th>Est. Cost</th>
                </tr>
              </thead>
              <tbody>
                {usage.by_provider.map((row) => (
                  <tr key={row.provider}>
                    <td>
                      <code>{row.provider}</code>
                    </td>
                    <td>{row.turns}</td>
                    <td className="mono">
                      {row.prompt_tokens} / {row.completion_tokens}
                    </td>
                    <td className="mono">{row.avg_tokens_per_sec}</td>
                    <td className="mono">{row.avg_first_token_latency_ms} ms</td>
                    <td className="mono">${row.estimated_cost_usd.toFixed(4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}

          {usage.latency_trend.length > 0 ? (
            <div className="stack-list">
              <h4>Recent Turn Latency Trend</h4>
              {usage.latency_trend.slice(-8).map((pt) => (
                <div key={pt.turn_id} className="chat-toolbar">
                  <span className="mono">
                    {pt.provider}/{pt.model} ({pt.routing_mode})
                  </span>
                  <progress
                    className="progress-bar"
                    value={Math.round((pt.first_token_latency_ms / maxLatencyMs) * 100)}
                    max={100}
                  />
                  <span className="mono">{pt.first_token_latency_ms} ms</span>
                </div>
              ))}
            </div>
          ) : null}
        </>
      )}
    </div>
  );
});

UsageTelemetryPanel.displayName = "UsageTelemetryPanel";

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

      <UsageTelemetryPanel />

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
