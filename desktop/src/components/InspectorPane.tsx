import React from "react";
import { RefreshCw } from "lucide-react";
import { approvalStore, useApprovalSelector } from "../stores/approvalStore";
import { useChatSelector } from "../stores/chatStore";
import { layoutStore, useLayoutSelector } from "../stores/layoutStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import { ExpiryCountdown } from "./ExpiryCountdown";
import { ToolCallCard } from "./ToolCallCard";

function indicatorBadge(indicator: string): string {
  if (indicator === "live") return "badge badge-live";
  if (indicator === "stale") return "badge badge-stale";
  if (indicator === "simulated") return "badge badge-simulated";
  return "badge badge-unavailable";
}

export const InspectorPane: React.FC = React.memo(() => {
  const inspectorTab = useLayoutSelector((s) => s.inspectorTab);
  const status = useTelemetrySelector((s) => s.status);
  const proposals = useApprovalSelector((s) => s.proposals);
  const actions = useApprovalSelector((s) => s.actions);
  const messages = useChatSelector((s) => s.messages);

  const pendingActions = actions.filter((a) => a.status === "pending" && !a.is_expired);
  const allTraces = messages.flatMap((m) => m.tools);

  return (
    <aside className="inspector-pane" aria-label="Live Inspector" data-testid="inspector-pane">
      <div className="inspector-tablist" role="tablist" aria-label="Inspector views">
        <button
          type="button"
          role="tab"
          aria-selected={inspectorTab === "telemetry"}
          className="inspector-tab"
          onClick={() => layoutStore.setInspectorTab("telemetry")}
        >
          Telemetry
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={inspectorTab === "traces"}
          className="inspector-tab"
          onClick={() => layoutStore.setInspectorTab("traces")}
        >
          Traces ({allTraces.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={inspectorTab === "approvals"}
          className="inspector-tab"
          onClick={() => layoutStore.setInspectorTab("approvals")}
        >
          Queue ({proposals.length + pendingActions.length})
        </button>
      </div>

      <div className="inspector-body">
        {inspectorTab === "telemetry" ? (
          <>
            <div className="chat-toolbar">
              <strong className="muted-note">Homelab &amp; Temu Borg Telemetry</strong>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void telemetryStore.refreshStatus()}
                data-testid="inspector-retry-telemetry-btn"
              >
                <RefreshCw size={12} aria-hidden="true" />
                <span>Retry</span>
              </button>
            </div>

            {!status ? (
              <div className="unavailable-card" data-testid="inspector-telemetry-unavailable">
                <span>
                  <span className="badge badge-unavailable">UNAVAILABLE</span> Bridge telemetry not
                  loaded
                </span>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void telemetryStore.refreshStatus()}
                >
                  Retry
                </button>
              </div>
            ) : (
              status.adapters.map((adapter) => (
                <div
                  key={adapter.service_id}
                  className="inspector-card"
                  data-testid={`inspector-adapter-${adapter.service_id}`}
                >
                  <div className="inspector-card-head">
                    <code>{adapter.service_id}</code>
                    <span className={indicatorBadge(adapter.indicator)}>
                      {adapter.indicator}
                    </span>
                  </div>
                  <div className="muted-note">
                    Status: <strong>{adapter.status}</strong> | Latency:{" "}
                    <span className="mono">{adapter.latency_ms} ms</span>
                  </div>
                  <div className="muted-note mono">{adapter.source}</div>
                  {adapter.indicator === "unavailable" || adapter.last_error ? (
                    <div className="action-row">
                      <span className="muted-note">
                        {adapter.last_error ?? "Service unreachable"}
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void telemetryStore.refreshStatus()}
                        data-testid={`retry-adapter-${adapter.service_id}`}
                      >
                        Retry
                      </button>
                    </div>
                  ) : null}
                </div>
              ))
            )}
          </>
        ) : null}

        {inspectorTab === "traces" ? (
          allTraces.length === 0 ? (
            <p className="muted-note">No tool calls executed in this chat session yet.</p>
          ) : (
            allTraces.map((trace) => <ToolCallCard key={trace.call_id} tool={trace} />)
          )
        ) : null}

        {inspectorTab === "approvals" ? (
          <>
            <div className="chat-toolbar">
              <strong className="muted-note">Live Pending Queue</strong>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => layoutStore.setActiveTab("approvals")}
              >
                Open Full Queue
              </button>
            </div>

            {proposals.length === 0 && pendingActions.length === 0 ? (
              <p className="muted-note">No pending approvals.</p>
            ) : null}

            {proposals.map((p) => (
              <div key={p.proposal_id} className="inspector-card">
                <div className="inspector-card-head">
                  <span className="badge badge-simulated">Memory {p.operation}</span>
                  <code>{p.key}</code>
                </div>
                <div className="muted-note">{p.reason || p.namespace}</div>
                <div className="action-row">
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() => void approvalStore.decideMemory(p.proposal_id, "reject", "")}
                  >
                    Reject
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => layoutStore.setActiveTab("approvals")}
                  >
                    Review
                  </button>
                </div>
              </div>
            ))}

            {pendingActions.map((a) => (
              <div key={a.approval_id} className="inspector-card">
                <div className="inspector-card-head">
                  <code>{a.action_name}</code>
                  <ExpiryCountdown expiresAt={a.expires_at} isExpired={a.is_expired} />
                </div>
                <pre className="code-block">{JSON.stringify(a.args, null, 2)}</pre>
                <div className="action-row">
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() => void approvalStore.rejectAction(a.approval_id)}
                  >
                    Reject
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => layoutStore.setActiveTab("approvals")}
                  >
                    Review
                  </button>
                </div>
              </div>
            ))}
          </>
        ) : null}
      </div>
    </aside>
  );
});

InspectorPane.displayName = "InspectorPane";
