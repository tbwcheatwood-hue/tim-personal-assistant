import React, { useCallback, useEffect, useState } from "react";
import { BookOpen, FolderPlus, RefreshCw, Search, Trash2 } from "lucide-react";
import { bridgeApi } from "../api";
import type { VaultFolder, VaultSearchHit, VaultStatus } from "../types";

export const VaultView: React.FC = () => {
  const [folders, setFolders] = useState<VaultFolder[]>([]);
  const [status, setStatus] = useState<VaultStatus | null>(null);
  const [namespaceInput, setNamespaceInput] = useState("projects");
  const [folderPathInput, setFolderPathInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchNs, setSearchNs] = useState("");
  const [hits, setHits] = useState<VaultSearchHit[]>([]);
  const [retrievalMode, setRetrievalMode] = useState<"hybrid" | "fts5_only" | null>(null);
  const [retrievalNote, setRetrievalNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadVault = useCallback(async () => {
    try {
      const res = await bridgeApi.vaultListFolders();
      setFolders(res.folders ?? []);
      setStatus(res.status ?? null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void loadVault();
  }, [loadVault]);

  const handlePickFolder = async () => {
    setErrorMsg(null);
    try {
      const picked = await bridgeApi.pickVaultFolder();
      if (picked) {
        setFolderPathInput(picked);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleAddFolder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!folderPathInput.trim() || !namespaceInput.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      await bridgeApi.vaultAddFolder(folderPathInput.trim(), namespaceInput.trim().toLowerCase());
      setFolderPathInput("");
      await loadVault();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveFolder = async (folderId: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await bridgeApi.vaultRemoveFolder(folderId);
      await loadVault();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleReindex = async (folderId?: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await bridgeApi.vaultIndex(folderId ?? null);
      setStatus(res.status);
      await loadVault();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await bridgeApi.vaultSearch({
        query: searchQuery.trim(),
        namespace: searchNs || null,
        limit: 10
      });
      setHits(res.results ?? []);
      setRetrievalMode(res.retrieval_mode);
      setRetrievalNote(res.embeddings_note ?? null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const totalFiles = status?.total_files ?? 0;
  const processedFiles = status?.processed_files ?? 0;
  const progressPct = totalFiles > 0 ? Math.round((processedFiles / totalFiles) * 100) : 0;

  return (
    <section className="stack-list" data-testid="vault-view">
      <div className="card">
        <div className="card-header">
          <h2>
            <BookOpen size={16} aria-hidden="true" /> Local Knowledge Vault (Offline Hybrid RAG)
          </h2>
          <span className="btn-row">
            <span
              className={`badge ${
                status?.embeddings_status === "hybrid_ready" ? "badge-live" : "badge-stale"
              }`}
              data-testid="vault-embeddings-badge"
            >
              {status?.embeddings_status === "hybrid_ready"
                ? "HYBRID READY"
                : status?.embeddings_status === "offline_fts_only"
                  ? "FTS5-ONLY (EMBEDDINGS OFFLINE)"
                  : "IDLE"}
            </span>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={busy || folders.length === 0}
              onClick={() => void handleReindex()}
              data-testid="vault-reindex-all"
            >
              <RefreshCw size={12} aria-hidden="true" /> Re-Index Vault
            </button>
          </span>
        </div>

        <p className="muted-note">
          Indexes only folders you explicitly approve using SHA-256 change detection, SQLite FTS5,
          and optional local LM Studio embeddings. Never crawls system or credential folders.
        </p>

        {errorMsg ? <div className="error-banner">{errorMsg}</div> : null}

        <div className="kpi-row">
          <div className="subcard">
            <span className="muted-note">Folders</span>
            <strong>{status?.folder_count ?? folders.length}</strong>
          </div>
          <div className="subcard">
            <span className="muted-note">Indexed Files</span>
            <strong>{status?.file_count ?? 0}</strong>
          </div>
          <div className="subcard">
            <span className="muted-note">Text Chunks</span>
            <strong>{status?.chunk_count ?? 0}</strong>
          </div>
          <div className="subcard">
            <span className="muted-note">Embedded Chunks</span>
            <strong>{status?.embedded_chunk_count ?? 0}</strong>
          </div>
        </div>

        {status?.running || totalFiles > 0 ? (
          <div className="field-row">
            <label>
              Indexing progress: {processedFiles}/{totalFiles} files
            </label>
            <progress className="progress-bar" value={progressPct} max={100} />
          </div>
        ) : null}

        <form className="mcp-add-form" onSubmit={handleAddFolder}>
          <div className="form-grid-two">
            <div className="field-row">
              <label htmlFor="vault-folder-path">Allowlisted Folder Path</label>
              <div className="btn-row">
                <input
                  id="vault-folder-path"
                  value={folderPathInput}
                  readOnly
                  placeholder="Use Pick Folder to select an approved directory"
                  required
                />
                <button type="button" className="btn btn-sm" onClick={() => void handlePickFolder()}>
                  <FolderPlus size={12} aria-hidden="true" /> Pick Folder
                </button>
              </div>
            </div>
            <div className="field-row">
              <label htmlFor="vault-namespace">Namespace Collection</label>
              <input
                id="vault-namespace"
                value={namespaceInput}
                onChange={(e) => setNamespaceInput(e.target.value)}
                placeholder="homelab / projects / home-maintenance"
                required
              />
            </div>
          </div>
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
            Add Approved Folder
          </button>
        </form>
      </div>

      <div className="card">
        <h3>Approved Vault Folders ({folders.length})</h3>
        {folders.length === 0 ? (
          <p className="muted-note">No folders added to Knowledge Vault yet.</p>
        ) : (
          <div className="stack-list">
            {folders.map((folder) => (
              <div key={folder.folder_id} className="chat-toolbar subcard">
                <span>
                  <span className="badge badge-neutral">{folder.namespace}</span>{" "}
                  <code>{folder.path}</code>{" "}
                  <span className="muted-note">
                    ({folder.file_count} files · {folder.chunk_count} chunks)
                  </span>
                </span>
                <span className="btn-row">
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => void handleReindex(folder.folder_id)}
                  >
                    Index Folder
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={busy}
                    onClick={() => void handleRemoveFolder(folder.folder_id)}
                  >
                    <Trash2 size={12} aria-hidden="true" /> Remove
                  </button>
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h3>
            <Search size={14} aria-hidden="true" /> Test Vault Retrieval
          </h3>
          {retrievalMode ? (
            <span className={`badge ${retrievalMode === "hybrid" ? "badge-live" : "badge-stale"}`}>
              {retrievalMode === "hybrid" ? "HYBRID VECTOR + FTS5" : "FTS5-ONLY"}
            </span>
          ) : null}
        </div>
        {retrievalNote ? <p className="muted-note">{retrievalNote}</p> : null}

        <form className="btn-row" onSubmit={handleSearch}>
          <input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search local documents..."
            aria-label="Search Knowledge Vault"
          />
          <select
            value={searchNs}
            onChange={(e) => setSearchNs(e.target.value)}
            aria-label="Filter Vault Namespace"
          >
            <option value="">All namespaces</option>
            {(status?.namespaces ?? []).map((ns) => (
              <option key={ns} value={ns}>
                {ns}
              </option>
            ))}
          </select>
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
            Search
          </button>
        </form>

        <div className="stack-list">
          {hits.map((hit) => (
            <div key={hit.chunk_id} className="subcard">
              <div className="chat-toolbar">
                <span>
                  <span className="badge badge-neutral">{hit.namespace}</span>{" "}
                  <code>
                    {hit.file_path}:L{hit.start_line}-L{hit.end_line}
                  </code>
                  {hit.page_number ? <span className="muted-note"> (p.{hit.page_number})</span> : null}
                </span>
                <span className="badge badge-neutral">score {hit.score.toFixed(3)}</span>
              </div>
              <pre className="code-block">{hit.excerpt}</pre>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
};
