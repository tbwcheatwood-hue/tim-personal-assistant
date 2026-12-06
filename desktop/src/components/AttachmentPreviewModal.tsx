import React, { useEffect } from "react";
import { X } from "lucide-react";
import { chatStore, useChatSelector } from "../stores/chatStore";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export const AttachmentPreviewModal: React.FC = React.memo(() => {
  const preview = useChatSelector((s) => s.previewAttachment);
  const loading = useChatSelector((s) => s.previewLoading);

  useEffect(() => {
    if (!preview && !loading) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        chatStore.closeAttachmentPreview();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [preview, loading]);

  if (!preview && !loading) return null;

  return (
    <div
      className="attachment-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Attachment preview"
      data-testid="attachment-preview-modal"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          chatStore.closeAttachmentPreview();
        }
      }}
    >
      <div className="attachment-modal card">
        <div className="attachment-modal-header">
          <div className="attachment-modal-title">
            <strong>{preview ? preview.filename : "Loading attachment preview..."}</strong>
            {preview ? (
              <span className="muted-note">
                {preview.mime_type} &bull; {formatBytes(preview.size_bytes)} &bull; ~
                {preview.estimated_tokens} tokens
                {preview.page_count ? ` • ${preview.page_count} page(s)` : ""}
              </span>
            ) : null}
          </div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => chatStore.closeAttachmentPreview()}
            data-testid="close-attachment-preview-btn"
            aria-label="Close preview"
          >
            <X size={14} aria-hidden="true" />
            <span>Close</span>
          </button>
        </div>

        {preview ? (
          <div className="attachment-modal-body">
            <div className="attachment-modal-meta">
              <span className={`badge badge-${preview.status === "ready" ? "live" : preview.status === "truncated" ? "stale" : "unavailable"}`}>
                {preview.status.toUpperCase()}
              </span>
              <code className="muted-note">SHA-256: {preview.sha256.slice(0, 16)}…</code>
            </div>

            {preview.warning ? (
              <div className="warning-banner">{preview.warning}</div>
            ) : null}
            {preview.error ? (
              <div className="error-banner">{preview.error}</div>
            ) : null}

            {preview.image_data_url ? (
              <div className="attachment-modal-image-wrap">
                <img
                  src={preview.image_data_url}
                  alt={preview.filename}
                  className="attachment-modal-image"
                />
              </div>
            ) : null}

            {preview.text_preview ? (
              <pre className="attachment-modal-pre" data-testid="attachment-preview-text">
                {preview.text_preview}
              </pre>
            ) : !preview.image_data_url ? (
              <div className="muted-note">No inline text preview available for this binary format.</div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
});

AttachmentPreviewModal.displayName = "AttachmentPreviewModal";
