import React, { useState } from "react";
import { Download, Edit3, Pin, PinOff, Plus, Search, Trash2, X } from "lucide-react";
import { threadStore, useThreadSelector } from "../stores/threadStore";

export const ThreadsSidebar: React.FC = React.memo(() => {
  const threads = useThreadSelector((s) => s.threads);
  const searchQuery = useThreadSelector((s) => s.searchQuery);
  const loading = useThreadSelector((s) => s.loading);
  const error = useThreadSelector((s) => s.error);
  const activeThreadId = useThreadSelector((s) => s.activeThreadId);
  const lastExport = useThreadSelector((s) => s.lastExport);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [copiedExport, setCopiedExport] = useState(false);

  const startRename = (threadId: string, currentTitle: string) => {
    setEditingId(threadId);
    setEditTitle(currentTitle);
  };

  const commitRename = async (threadId: string) => {
    const trimmed = editTitle.trim();
    setEditingId(null);
    if (trimmed) {
      await threadStore.renameThread(threadId, trimmed);
    }
  };

  const copyExport = async () => {
    if (!lastExport) return;
    try {
      await navigator.clipboard?.writeText(lastExport.content);
      setCopiedExport(true);
      window.setTimeout(() => setCopiedExport(false), 1500);
    } catch {
      // Clipboard may be unavailable in headless tests
    }
  };

  return (
    <aside
      className="threads-sidebar"
      aria-label="Chat Threads"
      data-testid="threads-sidebar"
    >
      <div className="threads-sidebar-header">
        <strong>Threads</strong>
        <button
          type="button"
          className="btn btn-sm btn-primary"
          onClick={() => void threadStore.createNewThread()}
          data-testid="threads-new-btn"
          title="New Chat (Ctrl+N)"
        >
          <Plus size={12} aria-hidden="true" />
          <span>New Chat</span>
        </button>
      </div>

      <div className="threads-search-wrap">
        <Search size={13} aria-hidden="true" />
        <input
          type="search"
          className="text-input threads-search-input"
          placeholder="Search threads & tools..."
          aria-label="Search chat threads"
          value={searchQuery}
          onChange={(e) => threadStore.setSearchQuery(e.target.value)}
          data-testid="threads-search-input"
        />
      </div>

      {error ? <div className="muted-note text-danger">{error}</div> : null}

      <div className="threads-list" role="list">
        {loading && threads.length === 0 ? (
          <div className="muted-note">Loading threads...</div>
        ) : threads.length === 0 ? (
          <div className="muted-note" data-testid="threads-empty">
            {searchQuery.trim()
              ? "No matching threads found."
              : "No saved threads yet. Start a conversation."}
          </div>
        ) : (
          threads.map((th) => {
            const isActive = activeThreadId === th.thread_id;
            return (
              <div
                key={th.thread_id}
                role="listitem"
                className={`thread-item ${isActive ? "active" : ""}`}
                data-testid={`thread-item-${th.thread_id}`}
              >
                {editingId === th.thread_id ? (
                  <div className="thread-rename-row">
                    <input
                      type="text"
                      className="text-input"
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          void commitRename(th.thread_id);
                        } else if (e.key === "Escape") {
                          setEditingId(null);
                        }
                      }}
                      aria-label="Rename thread"
                      data-testid={`thread-rename-input-${th.thread_id}`}
                    />
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={() => void commitRename(th.thread_id)}
                    >
                      Save
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    className="thread-select-btn"
                    onClick={() => void threadStore.selectThread(th.thread_id)}
                    data-testid={`thread-select-${th.thread_id}`}
                  >
                    <div className="thread-title-row">
                      {th.pinned ? (
                        <Pin size={11} aria-label="Pinned" className="thread-pin-icon" />
                      ) : null}
                      <span className="thread-title">{th.title}</span>
                    </div>
                    <span className="thread-preview">
                      {th.match_snippet || th.last_message_preview || `${th.message_count} messages`}
                    </span>
                  </button>
                )}

                <div className="thread-item-actions">
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={th.pinned ? `Unpin ${th.title}` : `Pin ${th.title}`}
                    title={th.pinned ? "Unpin" : "Pin"}
                    onClick={() => void threadStore.togglePin(th.thread_id, th.pinned)}
                    data-testid={`thread-pin-${th.thread_id}`}
                  >
                    {th.pinned ? <PinOff size={12} /> : <Pin size={12} />}
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Rename ${th.title}`}
                    title="Rename"
                    onClick={() => startRename(th.thread_id, th.title)}
                    data-testid={`thread-rename-${th.thread_id}`}
                  >
                    <Edit3 size={12} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Export ${th.title}`}
                    title="Export Markdown"
                    onClick={() => void threadStore.exportThread(th.thread_id, "markdown")}
                    data-testid={`thread-export-${th.thread_id}`}
                  >
                    <Download size={12} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Delete ${th.title}`}
                    title="Delete"
                    onClick={() => void threadStore.deleteThread(th.thread_id)}
                    data-testid={`thread-delete-${th.thread_id}`}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>

      {lastExport ? (
        <div className="thread-export-card" data-testid="thread-export-preview">
          <div className="card-header">
            <strong>Export: {lastExport.filename}</strong>
            <button
              type="button"
              className="icon-btn"
              aria-label="Close export preview"
              onClick={() => threadStore.dismissExport()}
            >
              <X size={12} />
            </button>
          </div>
          <pre className="thread-export-body">{lastExport.content}</pre>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void copyExport()}
            >
              {copiedExport ? "Copied" : "Copy Markdown"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() =>
                void threadStore.exportThread(
                  lastExport.thread_id,
                  lastExport.format === "markdown" ? "json" : "markdown"
                )
              }
            >
              Switch to {lastExport.format === "markdown" ? "JSON" : "Markdown"}
            </button>
          </div>
        </div>
      ) : null}
    </aside>
  );
});

ThreadsSidebar.displayName = "ThreadsSidebar";
