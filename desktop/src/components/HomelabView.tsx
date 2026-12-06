import React, { useCallback, useEffect, useState } from "react";
import { Cpu, HardDrive, Play, RefreshCw, RotateCw, Server, ShieldCheck } from "lucide-react";
import { bridgeApi } from "../api";
import { approvalStore } from "../stores/approvalStore";
import { layoutStore } from "../stores/layoutStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import type { HomelabOverviewResponse } from "../types";

function formatGiB(bytes?: number): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes)) return "-";
  return `${(bytes / 1024 ** 3).toFixed(1)} GiB`;
}

function statusBadge(status: string): string {
  const s = status.toLowerCase();
  if (s === "healthy" || s === "live" || s === "online") return "badge badge-live";
  if (s === "simulated") return "badge badge-simulated";
  if (s === "degraded" || s === "stale") return "badge badge-stale";
  return "badge badge-unavailable";
}

export const HomelabView: React.FC = React.memo(() => {
  const killSwitch = useTelemetrySelector((s) => s.safety.kill_switch);
  const [data, setData] = useState<HomelabOverviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queuedNotice, setQueuedNotice] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await bridgeApi.getHomelabOverview();
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const queueMaintenance = async (
    actionName: string,
    args: Record<string, unknown>,
    label: string
  ) => {
    setError(null);
    setQueuedNotice(null);
    try {
      const res = await bridgeApi.previewAction({
        action_name: actionName,
        args,
        actor_id: "operator-ui"
      });
      const aid = typeof res.approval_id === "string" ? res.approval_id : "pending";
      setQueuedNotice(`${label} queued for operator approval (${aid}).`);
      void approvalStore.refreshQueue();
      void telemetryStore.refreshStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const metrics = data?.homelab.metrics;
  const borgHealth = data?.temu_borg.health;
  const borgModels = Array.isArray(borgHealth?.loaded_models)
    ? (borgHealth?.loaded_models as unknown[]).map(String)
    : [];

  return (
    <section className="view-stack" aria-label="Homelab and Nodes" data-testid="homelab-view">
      <div className="card">
        <div className="card-header">
          <div className="safety-left">
            <Server size={16} aria-hidden="true" />
            <h2>Homelab Nodes &amp; Local Hardware</h2>
            {data ? <span className="badge badge-neutral">Observed: {data.observed_at}</span> : null}
          </div>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={loading}
            onClick={() => void loadOverview()}
            data-testid="homelab-refresh-btn"
          >
            <RefreshCw size={12} aria-hidden="true" />
            <span>{loading ? "Refreshing..." : "Refresh"}</span>
          </button>
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {data?.homelab.allowlist_error ? (
          <div className="error-banner">Allowlist: {data.homelab.allowlist_error}</div>
        ) : null}
        {queuedNotice ? (
          <div className="notice-banner" data-testid="homelab-queued-banner">
            <span>{queuedNotice}</span>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => {
                layoutStore.setActiveTab("approvals");
                void approvalStore.refreshQueue();
              }}
            >
              <ShieldCheck size={12} aria-hidden="true" />
              <span>Review in Approvals</span>
            </button>
          </div>
        ) : null}

        <div className="two-col-grid">
          <div className="subpanel" data-testid="homelab-local-node">
            <div className="card-header">
              <div className="safety-left">
                <Cpu size={15} aria-hidden="true" />
                <h3>Local Workstation</h3>
              </div>
              <span className={statusBadge(data?.homelab.status ?? "unavailable")}>
                {data?.homelab.status ?? "loading"}
              </span>
            </div>

            {metrics ? (
              <>
                <div className="briefing-metrics-grid">
                  <div className="briefing-stat">
                    <span className="muted-note">CPU</span>
                    <strong>{metrics.cpu?.percent?.toFixed(1) ?? "-"}%</strong>
                    <span className="muted-note">
                      {metrics.cpu?.logical_cores ?? "?"} threads
                    </span>
                  </div>
                  <div className="briefing-stat">
                    <span className="muted-note">RAM</span>
                    <strong>{metrics.memory?.percent?.toFixed(1) ?? "-"}%</strong>
                    <span className="muted-note">
                      {formatGiB(metrics.memory?.used_bytes)} /{" "}
                      {formatGiB(metrics.memory?.total_bytes)}
                    </span>
                  </div>
                  <div className="briefing-stat">
                    <span className="muted-note">Disk ({metrics.disk?.mount ?? "/"})</span>
                    <strong>{metrics.disk?.percent?.toFixed(1) ?? "-"}%</strong>
                    <span className="muted-note">
                      {formatGiB(metrics.disk?.used_bytes)} /{" "}
                      {formatGiB(metrics.disk?.total_bytes)}
                    </span>
                  </div>
                </div>

                {metrics.gpus && metrics.gpus.length > 0 ? (
                  <div className="gpu-list">
                    {metrics.gpus.map((g, idx) => (
                      <div key={`${g.name}-${idx}`} className="gpu-card">
                        <strong>{g.name}</strong>
                        <span className="muted-note">
                          Util {g.utilization_percent ?? "-"}% · VRAM{" "}
                          {g.memory_used_mib ?? "-"}/{g.memory_total_mib ?? "-"} MiB ·{" "}
                          {g.temperature_c ?? "-"}°C
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="muted-note">No NVIDIA GPU telemetry reported.</p>
                )}

                {metrics.temperatures && metrics.temperatures.length > 0 ? (
                  <div className="pill-wrap">
                    {metrics.temperatures.slice(0, 8).map((t) => (
                      <span key={t.sensor} className="badge badge-neutral">
                        {t.sensor}: {t.current_c.toFixed(1)}°C
                      </span>
                    ))}
                  </div>
                ) : null}
              </>
            ) : (
              <p className="muted-note">Host metrics unavailable.</p>
            )}
          </div>

          <div className="subpanel" data-testid="homelab-temu-borg-card">
            <div className="card-header">
              <div className="safety-left">
                <HardDrive size={15} aria-hidden="true" />
                <h3>Temu Borg (127.0.0.1:8080)</h3>
              </div>
              <span className={statusBadge(data?.temu_borg.status ?? "unavailable")}>
                {data?.temu_borg.status ?? "unavailable"}
              </span>
            </div>

            {borgHealth ? (
              <div className="stack-sm">
                <p className="muted-note">
                  Source: <code>{String(borgHealth.source ?? "http://127.0.0.1:8080/health")}</code>{" "}
                  · Latency: <code>{String(borgHealth.latency_ms ?? 0)} ms</code>
                </p>
                {borgHealth.error ? (
                  <div className="unavailable-card">
                    <span>{String(borgHealth.error)}</span>
                  </div>
                ) : (
                  <>
                    <p className="muted-note">
                      Hostname: <code>{String(borgHealth.hostname ?? "-")}</code> · State:{" "}
                      <code>{String(borgHealth.state ?? borgHealth.status)}</code> · MCP Tools:{" "}
                      <code>{String(borgHealth.mcp_tool_count ?? 0)}</code>
                    </p>
                    {borgModels.length > 0 ? (
                      <div className="pill-wrap">
                        {borgModels.map((m) => (
                          <span key={m} className="badge badge-live">
                            {m}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <p className="muted-note">No loaded swarm models reported.</p>
                    )}
                  </>
                )}
              </div>
            ) : (
              <p className="muted-note">Temu Borg adapter is disabled or unavailable.</p>
            )}
          </div>
        </div>
      </div>

      <div className="card">
        <h3>Allowlisted Services &amp; Remote Nodes</h3>
        <div className="two-col-grid">
          <div className="subpanel">
            <h4>Services ({data?.homelab.services.length ?? 0})</h4>
            {data?.homelab.services.length ? (
              <div className="pill-wrap">
                {data.homelab.services.map((svc) => (
                  <div
                    key={svc.service_name}
                    className="service-pill-card"
                    data-testid={`homelab-service-${svc.service_name}`}
                  >
                    <div className="safety-left">
                      <strong>{svc.service_name}</strong>
                      <span className={statusBadge(svc.status)}>{svc.status}</span>
                    </div>
                    <span className="muted-note">
                      {svc.kind ?? "service"}
                      {typeof svc.latency_ms === "number" ? ` · ${svc.latency_ms} ms` : ""}
                    </span>
                    {svc.allow_restart ? (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={killSwitch}
                        onClick={() =>
                          void queueMaintenance(
                            "homelab_restart_service",
                            { service_name: svc.service_name },
                            `Restart ${svc.service_name}`
                          )
                        }
                        data-testid={`restart-service-${svc.service_name}`}
                      >
                        <RotateCw size={11} aria-hidden="true" />
                        <span>Queue Restart</span>
                      </button>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : (
              <p className="muted-note">
                No allowlisted services configured. Add them in Settings → Adapters &amp; Homelab.
              </p>
            )}
          </div>

          <div className="subpanel">
            <h4>Allowlisted Nodes ({data?.homelab.nodes.length ?? 0})</h4>
            {data?.homelab.nodes.length ? (
              <div className="pill-wrap">
                {data.homelab.nodes.map((node) => (
                  <div
                    key={node.node_id}
                    className="service-pill-card"
                    data-testid={`homelab-node-${node.node_id}`}
                  >
                    <div className="safety-left">
                      <strong>{node.node_id}</strong>
                      <span className={statusBadge(node.status)}>{node.status}</span>
                    </div>
                    <span className="muted-note">
                      {node.error ? node.error : `${node.kind ?? "node"} (${node.latency_ms ?? 0} ms)`}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="muted-note">No allowlisted remote nodes configured.</p>
            )}

            {data?.homelab.maintenance_scripts.length ? (
              <>
                <h4>Pinned Maintenance Scripts</h4>
                <div className="pill-wrap">
                  {data.homelab.maintenance_scripts.map((sc) => (
                    <div key={sc.script_id} className="service-pill-card">
                      <div>
                        <strong>{sc.script_id}</strong>
                        <p className="muted-note">{sc.description || "SHA-256 pinned script"}</p>
                      </div>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={killSwitch}
                        onClick={() =>
                          void queueMaintenance(
                            "homelab_run_maintenance_script",
                            { script_id: sc.script_id },
                            `Maintenance script ${sc.script_id}`
                          )
                        }
                      >
                        <Play size={11} aria-hidden="true" />
                        <span>Queue Run</span>
                      </button>
                    </div>
                  ))}
                </div>
              </>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  );
});

HomelabView.displayName = "HomelabView";
