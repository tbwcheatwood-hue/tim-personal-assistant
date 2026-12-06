import React, { useState } from "react";
import type { ActionApproval, MemoryProposal, SafetyState } from "../types";

interface ApprovalQueueProps {
  proposals: MemoryProposal[];
  actions: ActionApproval[];
  safety: SafetyState;
  onRefresh: () => void;
  onDecideMemory: (proposalId: string, decision: "approve" | "reject", note: string) => void;
  onApproveExecuteAction: (approvalId: string) => void;
  onRejectAction: (approvalId: string) => void;
  onCancelAction: (approvalId: string, actorId: string) => void;
}

export const ApprovalQueue: React.FC<ApprovalQueueProps> = ({
  proposals,
  actions,
  safety,
  onRefresh,
  onDecideMemory,
  onApproveExecuteAction,
  onRejectAction,
  onCancelAction
}) => {
  const [notes, setNotes] = useState<Record<string, string>>({});

  const executionBlockedReason = safety.kill_switch
    ? "Kill-switch is active"
    : safety.read_only_mode
      ? "Read-only mode is active"
      : !safety.actions_enabled
        ? "Controlled actions are disabled"
        : null;

  return (
    <section aria-label="Approval Queue">
      <div className="card chat-toolbar">
        <div>
          <strong>Approval Queue</strong>
          <span className="muted-note">
            {" "}
            — Human operator review required before any memory commit or controlled action.
          </span>
        </div>
        <button type="button" className="btn" onClick={onRefresh}>
          Refresh Queue
        </button>
      </div>

      <div className="card">
        <h2>Pending Memory Proposals ({proposals.length})</h2>
        {proposals.length === 0 ? (
          <p className="muted-note">No pending memory proposals.</p>
        ) : (
          proposals.map((p) => (
            <div key={p.proposal_id} className="card" data-testid={`memory-proposal-${p.proposal_id}`}>
              <div className="safety-left">
                <span className="badge badge-simulated">{p.operation}</span>
                <code>{p.namespace}</code>
                <strong>{p.key}</strong>
                <span className="muted-note">({p.proposal_id})</span>
              </div>
              <p className="muted-note">
                Source: <code>{p.source}</code> | Reason: {p.reason || "none"} | Proposed:{" "}
                <code>{p.proposed_at}</code>
              </p>

              <div className="diff-grid">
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
                  className="btn btn-success"
                  onClick={() => onDecideMemory(p.proposal_id, "approve", notes[p.proposal_id] ?? "")}
                >
                  Approve Write
                </button>
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() => onDecideMemory(p.proposal_id, "reject", notes[p.proposal_id] ?? "")}
                >
                  Reject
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
            Action execution locked: {executionBlockedReason}. Use the Safety Bar above to unlock
            only when ready.
          </div>
        ) : null}

        {actions.length === 0 ? (
          <p className="muted-note">No controlled action requests recorded.</p>
        ) : (
          actions.map((a) => {
            const canApproveExecute = a.status === "pending" && !a.is_expired;
            const canDismiss =
              (a.status === "pending" || a.status === "approved") && !a.is_expired;
            return (
              <div key={a.approval_id} className="card" data-testid={`action-approval-${a.approval_id}`}>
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
                  <span className="muted-note">({a.approval_id})</span>
                </div>
                <p className="muted-note">
                  Actor: <code>{a.actor_id}</code> | Digest: <code>{a.args_hash.slice(0, 16)}...</code>{" "}
                  | Expires: <code>{a.expires_at}</code>
                </p>
                <pre className="code-block">{JSON.stringify(a.args, null, 2)}</pre>

                {canDismiss ? (
                  <div className="action-row">
                    {canApproveExecute ? (
                      <button
                        type="button"
                        className="btn btn-success"
                        disabled={Boolean(executionBlockedReason)}
                        onClick={() => onApproveExecuteAction(a.approval_id)}
                      >
                        Approve &amp; Execute
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="btn btn-danger"
                      onClick={() => onRejectAction(a.approval_id)}
                    >
                      Reject
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => onCancelAction(a.approval_id, a.actor_id)}
                    >
                      Cancel
                    </button>
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </div>
    </section>
  );
};
