import React, { useEffect, useState } from "react";
import { Camera, Clipboard, FileText, Paperclip, Send, Square, X } from "lucide-react";
import { bridgeApi } from "../api";
import { chatStore, useChatSelector } from "../stores/chatStore";

function formatShortBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export const ChatComposer: React.FC = React.memo(() => {
  const [draft, setDraft] = useState("");
  const [vaultNamespaces, setVaultNamespaces] = useState<string[]>([]);
  const streaming = useChatSelector((s) => s.streaming);
  const draftInjection = useChatSelector((s) => s.draftInjection);
  const pendingAttachments = useChatSelector((s) => s.pendingAttachments);
  const vaultNamespace = useChatSelector((s) => s.vaultNamespace);

  useEffect(() => {
    let active = true;
    void bridgeApi
      .vaultListFolders?.()
      .then((res) => {
        if (!active) return;
        const list = res?.status?.namespaces ?? [];
        if (list.length > 0) setVaultNamespaces(list);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const readyCount = pendingAttachments.filter(
    (a) => a.status !== "parsing" && a.status !== "error"
  ).length;
  const canSubmit = !streaming && (draft.trim().length > 0 || readyCount > 0);

  useEffect(() => {
    if (!draftInjection || !draftInjection.text) return;
    setDraft((prev) =>
      prev.trim() ? `${prev.trim()} ${draftInjection.text}` : draftInjection.text
    );
  }, [draftInjection]);

  const submit = () => {
    const trimmed = draft.trim();
    if ((!trimmed && readyCount === 0) || streaming) return;
    setDraft("");
    void chatStore.sendMessage(trimmed);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submit();
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const files = Array.from(e.clipboardData?.files ?? []);
    if (files.length === 0) return;
    e.preventDefault();
    for (const file of files.slice(0, 10)) {
      void chatStore.pasteFile(file);
    }
  };

  return (
    <div className="chat-composer-wrap">
      {pendingAttachments.length > 0 ? (
        <div className="attachment-strip" data-testid="attachment-chip-strip">
          {pendingAttachments.map((att) => (
            <div key={att.id} className="attachment-chip" data-testid={`attachment-chip-${att.id}`}>
              <button
                type="button"
                className="attachment-chip-main"
                onClick={() => void chatStore.openAttachmentPreview(att.id)}
                title={`Preview ${att.filename} (~${att.estimated_tokens} tokens)`}
              >
                {att.thumbnail_data_url ? (
                  <img
                    src={att.thumbnail_data_url}
                    alt={att.filename}
                    className="attachment-thumb"
                  />
                ) : (
                  <FileText size={14} aria-hidden="true" />
                )}
                <span className="attachment-chip-name">{att.filename}</span>
                <span className="muted-note">{formatShortBytes(att.size_bytes)}</span>
                <span
                  className={`badge badge-${
                    att.status === "ready"
                      ? "live"
                      : att.status === "truncated" || att.status === "parsing"
                      ? "stale"
                      : "unavailable"
                  }`}
                >
                  {att.status.toUpperCase()}
                </span>
              </button>
              <button
                type="button"
                className="attachment-chip-remove"
                onClick={() => chatStore.removePendingAttachment(att.id)}
                data-testid={`remove-attachment-${att.id}`}
                aria-label={`Remove ${att.filename}`}
              >
                <X size={12} aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      ) : null}

      <form className="chat-composer" onSubmit={handleSubmit} data-testid="chat-composer">
        <button
          type="button"
          className="btn btn-sm composer-attach-btn"
          onClick={() => void chatStore.pickAttachments()}
          disabled={streaming}
          data-testid="attach-files-btn"
          aria-label="Attach files"
          title="Attach files (or drag & drop / Ctrl+V paste)"
        >
          <Paperclip size={15} aria-hidden="true" />
        </button>

        <button
          type="button"
          className="btn btn-sm composer-attach-btn"
          onClick={() => void chatStore.captureScreenRegion()}
          disabled={streaming}
          data-testid="capture-screen-btn"
          aria-label="Capture screen region"
          title="Capture screen region into chat"
        >
          <Camera size={15} aria-hidden="true" />
        </button>

        <button
          type="button"
          className="btn btn-sm composer-attach-btn"
          onClick={() => void chatStore.captureClipboardContext()}
          disabled={streaming}
          data-testid="attach-clipboard-btn"
          aria-label="Attach clipboard context"
          title="Attach clipboard text or image"
        >
          <Clipboard size={15} aria-hidden="true" />
        </button>

        <select
          className="select-input composer-vault-select"
          value={vaultNamespace ?? ""}
          onChange={(e) => chatStore.setVaultNamespace(e.target.value || null)}
          data-testid="vault-scope-select"
          aria-label="Vault Scope"
          title="Restrict Knowledge Vault RAG scope"
        >
          <option value="">Vault: Off</option>
          {vaultNamespaces.map((ns) => (
            <option key={ns} value={ns}>
              Vault: {ns}
            </option>
          ))}
        </select>

        <textarea
          className="textarea-input"
          placeholder="Ask the assistant, drop files, or paste screenshots (Ctrl+V)..."
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onPaste={handlePaste}
          onKeyDown={(e) => {
            if (e.key === "Escape" && streaming) {
              e.preventDefault();
              void chatStore.stopStreaming();
              return;
            }
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          aria-label="Message input"
        />
        {streaming ? (
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => void chatStore.stopStreaming()}
            data-testid="stop-chat-btn"
            aria-label="Stop response"
          >
            <Square size={14} aria-hidden="true" />
            <span>Stop</span>
          </button>
        ) : (
          <button type="submit" className="btn btn-primary" disabled={!canSubmit}>
            <Send size={14} aria-hidden="true" />
            <span>Send</span>
          </button>
        )}
      </form>
    </div>
  );
});

ChatComposer.displayName = "ChatComposer";
