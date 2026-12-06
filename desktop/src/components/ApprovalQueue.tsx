import React, { useEffect, useRef, useState } from "react";
import { RefreshCw, ShieldAlert } from "lucide-react";
import { approvalStore, useApprovalSelector } from "../stores/approvalStore";
import { useTelemetrySelector } from "../stores/telemetryStore";
import { ExpiryCountdown } from "./ExpiryCountdown";

export const ApprovalQueue: React.FC = React.memo(() => {
  const proposals = useApprovalSelector((s) => s.proposals);
  const actions = useApprovalSelector((s) => s.actions);
  const safety = useTelemetrySelector((s) => s.safety);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const headingRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    // Explicitly focus neutral header container rather than any Approve button.
    headingRef.current?.focus();
  }, []);

  const executionBlockedReason = safety.kill_switch
    ? "Kill-switch is active"
    : safety.read_only_mode
      ? "Read-only mode is active"
      : !safety.actions_enabled
        ? "Controlled actions are disabled"
        : null;

  return (
    <section aria-label="Approval Queue" data-testid="approval-queue">
      <div
        ref={headingRef}
        tabIndex={-1}
        className="card chat-toolbar"
        data-testid="approval-queue-header"
      >
        <div>
          <strong>Approval Queue</strong>
          <span className="muted-note">
            {" "}
            — Explicit human operator review required before any memory commit or action.
          </span>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void approvalStore.refreshQueue()}
        >
          <RefreshCw size={12} aria-hidden="true" />
          <span>Refresh Queue</span>
        </button>
      </div>

      <div className="card">
        <h2>Pending Memory Proposals ({proposals.length})</h2>
        {proposals.length === 0 ? (
          <p className="muted-note">No pending memory proposals.</p>
        ) : (
          proposals.map((p) => (
            <div
              key={p.proposal_id}
              className="approval-card"
              data-testid={`memory-proposal-${p.proposal_id}`}
            >
              <div className="safety-left">
                <span className="badge badge-simulated">{p.operation}</span>
                <code>{p.namespace}</code>
                <strong>{p.key}</strong>
                <span className="muted-note mono">({p.proposal_id})</span>
              </div>
              <p className="muted-note">
                Source: <code>{p.source}</code> | Reason: {p.reason || "none"} | Proposed:{" "}
                <code>{p.proposed_at}</code>
              </p>

              <div className="approval-diff-grid">
                <div>
                  <div className="muted-note">Current Value</div>
                  <pre className="code-block">{p.current_value ?? "(none — new record)"}</pre>
                </div>
                <div>
                  <div className="muted-note">Proposed Value</div>
                  <pre className="code-block">
                    {p.operation === "delete" ? "(DELETE RECORD)" : (p.value ?? "")}
                  </pre>
                </div>
              </div>

              <div className="action-row">
                <input
                  type="text"
                  className="text-input"
                  placeholder="Optional operator note"
                  value={notes[p.proposal_id] ?? ""}
                  onChange={(e) =>
                    setNotes((prev) => ({ ...prev, [p.proposal_id]: e.target.value }))
                  }
                />
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() =>
                    void approvalStore.decideMemory(
                      p.proposal_id,
                      "reject",
                      notes[p.proposal_id] ?? ""
                    )
                  }
                >
                  Reject
                </button>
                <button
                  type="button"
                  className="btn btn-success"
                  disabled={safety.kill_switch}
                  onClick={() =>
                    void approvalStore.decideMemory(
                      p.proposal_id,
                      "approve",
                      notes[p.proposal_id] ?? ""
                    )
                  }
                >
                  Approve Write
                </button>
              </div>
            </div>
          ))
        )}
      </div>

      <div className="card">
        <h2>Controlled Action Previews ({actions.length})</h2>
        {executionBlockedReason ? (
          <div className="error-banner" data-testid="actions-locked-banner">
            <ShieldAlert size={14} aria-hidden="true" /> Action execution locked:{" "}
            {executionBlockedReason}. Unlock in the Telemetry Header only when ready.
          </div>
        ) : null}

        {actions.length === 0 ? (
          <p className="muted-note">No controlled action requests recorded.</p>
        ) : (
          actions.map((a) => {
            const parsedExpiry = Date.parse(a.expires_at);
            const clockExpired = Number.isFinite(parsedExpiry) && parsedExpiry <= Date.now();
            const expired = a.is_expired || clockExpired;
            const canApproveOnce = a.status === "pending" && !expired;
            const canDismiss = (a.status === "pending" || a.status === "approved") && !expired;
            return (
              <div
                key={a.approval_id}
                className={`approval-card ${expired ? "expired" : ""}`}
                data-testid={`action-approval-${a.approval_id}`}
              >
                <div className="chat-toolbar">
                  <div className="safety-left">
                    <span
                      className={`badge ${
                        a.status === "consumed"
                          ? "badge-live"
                          : a.status === "pending"
                            ? "badge-stale"
                            : "badge-unavailable"
                      }`}
                    >
                      {a.status}
                    </span>
                    <code>{a.action_name}</code>
                    <span className="muted-note mono">({a.approval_id})</span>
                  </div>
                  <ExpiryCountdown expiresAt={a.expires_at} isExpired={a.is_expired} />
                </div>

                <div className="approval-diff-grid">
                  <div>
                    <div className="muted-note">Execution Envelope</div>
                    <pre className="code-block">
                      {JSON.stringify(
                        {
                          actor_id: a.actor_id,
                          args_hash: a.args_hash,
                          created_at: a.created_at,
                          expires_at: a.expires_at
                        },
                        null,
                        2
                      )}
                    </pre>
                  </div>
                  <div>
                    <div className="muted-note">Arguments Preview</div>
                    <pre className="code-block">{JSON.stringify(a.args, null, 2)}</pre>
                  </div>
                </div>

                {canDismiss ? (
                  <div className="action-row">
                    <button
                      type="button"
                      className="btn btn-danger"
                      onClick={() => void approvalStore.rejectAction(a.approval_id)}
                      data-testid={`reject-action-${a.approval_id}`}
                    >
                      Reject
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => void approvalStore.cancelAction(a.approval_id, a.actor_id)}
                      data-testid={`cancel-action-${a.approval_id}`}
                    >
                      Cancel
                    </button>
                    {canApproveOnce ? (
                      <button
                        type="button"
                        className="btn btn-success"
                        disabled={Boolean(executionBlockedReason) || expired}
                        onClick={() => void approvalStore.approveAndExecuteAction(a.approval_id)}
                        data-testid={`approve-action-${a.approval_id}`}
                      >
                        Approve Once
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </div>
    </section>
  );
});

ApprovalQueue.displayName = "ApprovalQueue";
