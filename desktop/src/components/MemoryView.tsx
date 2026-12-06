import React, { useCallback, useEffect, useState } from "react";
import { Database, Edit3, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { bridgeApi } from "../api";
import { approvalStore } from "../stores/approvalStore";
import { layoutStore } from "../stores/layoutStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import type { MemoryRecordItem } from "../types";

export const MemoryView: React.FC = React.memo(() => {
  const killSwitch = useTelemetrySelector((s) => s.safety.kill_switch);
  const [records, setRecords] = useState<MemoryRecordItem[]>([]);
  const [namespaces, setNamespaces] = useState<string[]>([]);
  const [namespaceFilter, setNamespaceFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queuedNotice, setQueuedNotice] = useState<string | null>(null);

  // Proposal composer state (create / update / delete)
  const [proposalMode, setProposalMode] = useState<"create" | "update" | "delete" | null>(null);
  const [targetRecord, setTargetRecord] = useState<MemoryRecordItem | null>(null);
  const [propNs, setPropNs] = useState("lab");
  const [propKey, setPropKey] = useState("");
  const [propValue, setPropValue] = useState("");
  const [propReason, setPropReason] = useState("");

  const loadRecords = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await bridgeApi.getMemoryRecords({
        namespace: namespaceFilter,
        query,
        limit: 100
      });
      setRecords(res.records ?? []);
      setNamespaces(res.namespaces ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [namespaceFilter, query]);

  useEffect(() => {
    void loadRecords();
  }, [loadRecords]);

  const openCreate = () => {
    setProposalMode("create");
    setTargetRecord(null);
    setPropNs(namespaceFilter !== "all" ? namespaceFilter : namespaces[0] ?? "lab");
    setPropKey("");
    setPropValue("");
    setPropReason("");
  };

  const openEdit = (rec: MemoryRecordItem) => {
    setProposalMode("update");
    setTargetRecord(rec);
    setPropNs(rec.namespace);
    setPropKey(rec.key);
    setPropValue(rec.value);
    setPropReason("");
  };

  const openDelete = (rec: MemoryRecordItem) => {
    setProposalMode("delete");
    setTargetRecord(rec);
    setPropNs(rec.namespace);
    setPropKey(rec.key);
    setPropValue(rec.value);
    setPropReason("");
  };

  const submitProposal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!proposalMode) return;
    setError(null);
    setQueuedNotice(null);
    try {
      const res = await bridgeApi.proposeMemory({
        namespace: propNs.trim(),
        operation: proposalMode,
        key: propKey.trim(),
        value: proposalMode === "delete" ? null : propValue,
        record_id: targetRecord?.id ?? null,
        reason: propReason.trim()
      });
      const pid = typeof res.proposal_id === "string" ? res.proposal_id : "pending";
      setQueuedNotice(
        `Memory ${proposalMode} proposal queued for operator approval (${pid}).`
      );
      setProposalMode(null);
      setTargetRecord(null);
      void approvalStore.refreshQueue();
      void telemetryStore.refreshStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <section className="view-stack" aria-label="Shared Memory Explorer" data-testid="memory-view">
      <div className="card">
        <div className="card-header">
          <div className="safety-left">
            <Database size={16} aria-hidden="true" />
            <h2>Shared Memory Facts ({records.length})</h2>
            <span className="badge badge-neutral">All edits require Approval Queue</span>
          </div>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={killSwitch}
              onClick={openCreate}
              data-testid="memory-propose-new-btn"
            >
              <Plus size={12} aria-hidden="true" />
              <span>Propose New Fact</span>
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={loading}
              onClick={() => void loadRecords()}
              data-testid="memory-refresh-btn"
            >
              <RefreshCw size={12} aria-hidden="true" />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        <div className="action-row">
          <select
            className="select-input"
            aria-label="Filter by namespace"
            value={namespaceFilter}
            onChange={(e) => setNamespaceFilter(e.target.value)}
            data-testid="memory-namespace-filter"
          >
            <option value="all">All Namespaces</option>
            {namespaces.map((ns) => (
              <option key={ns} value={ns}>
                {ns}
              </option>
            ))}
          </select>
          <input
            type="search"
            className="text-input settings-wide-input"
            placeholder="Search keys, values, or namespaces..."
            aria-label="Search memory facts"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            data-testid="memory-search-input"
          />
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {queuedNotice ? (
          <div className="notice-banner" data-testid="memory-queued-banner">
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

        {proposalMode ? (
          <form
            className="proposal-drawer"
            onSubmit={(e) => void submitProposal(e)}
            data-testid="memory-proposal-form"
          >
            <div className="card-header">
              <strong>
                Propose Memory{" "}
                {proposalMode === "create"
                  ? "Create"
                  : proposalMode === "update"
                    ? `Update (${targetRecord?.key})`
                    : `Delete (${targetRecord?.key})`}
              </strong>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setProposalMode(null);
                  setTargetRecord(null);
                }}
              >
                Cancel
              </button>
            </div>
            <div className="settings-grid">
              <label className="settings-field">
                <span>Namespace</span>
                <input
                  type="text"
                  className="text-input"
                  value={propNs}
                  disabled={proposalMode !== "create"}
                  onChange={(e) => setPropNs(e.target.value)}
                />
              </label>
              <label className="settings-field">
                <span>Key</span>
                <input
                  type="text"
                  className="text-input"
                  value={propKey}
                  disabled={proposalMode !== "create"}
                  onChange={(e) => setPropKey(e.target.value)}
                />
              </label>
              {proposalMode !== "delete" ? (
                <label className="settings-field">
                  <span>Value</span>
                  <input
                    type="text"
                    className="text-input"
                    value={propValue}
                    onChange={(e) => setPropValue(e.target.value)}
                    data-testid="memory-proposal-value-input"
                  />
                </label>
              ) : null}
              <label className="settings-field">
                <span>Reason / Audit Note</span>
                <input
                  type="text"
                  className="text-input"
                  placeholder="Why should this memory change be approved?"
                  value={propReason}
                  onChange={(e) => setPropReason(e.target.value)}
                  data-testid="memory-proposal-reason-input"
                />
              </label>
            </div>
            <div className="action-row">
              <button
                type="submit"
                className={`btn btn-sm ${
                  proposalMode === "delete" ? "btn-danger" : "btn-primary"
                }`}
                disabled={killSwitch || !propNs.trim() || !propKey.trim()}
                data-testid="memory-submit-proposal-btn"
              >
                Submit Pending Proposal
              </button>
            </div>
          </form>
        ) : null}

        <table className="data-table">
          <thead>
            <tr>
              <th>Namespace</th>
              <th>Key</th>
              <th>Value</th>
              <th>Provenance</th>
              <th>Updated</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {records.length === 0 ? (
              <tr>
                <td colSpan={6} className="muted-note">
                  {loading ? "Loading memory records..." : "No matching memory records."}
                </td>
              </tr>
            ) : (
              records.map((rec) => (
                <tr key={rec.id} data-testid={`memory-row-${rec.id}`}>
                  <td>
                    <span className="badge badge-neutral">{rec.namespace}</span>
                  </td>
                  <td>
                    <code>{rec.key}</code>
                  </td>
                  <td>{rec.value}</td>
                  <td>
                    <span className="muted-note">
                      {rec.source} (v{rec.version})
                    </span>
                  </td>
                  <td>
                    <span className="muted-note">{rec.updated_at}</span>
                  </td>
                  <td>
                    <div className="action-row">
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={killSwitch}
                        onClick={() => openEdit(rec)}
                        data-testid={`memory-edit-${rec.id}`}
                      >
                        <Edit3 size={11} aria-hidden="true" />
                        <span>Propose Edit</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={killSwitch}
                        onClick={() => openDelete(rec)}
                        data-testid={`memory-delete-${rec.id}`}
                      >
                        <Trash2 size={11} aria-hidden="true" />
                        <span>Propose Delete</span>
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
});

MemoryView.displayName = "MemoryView";
