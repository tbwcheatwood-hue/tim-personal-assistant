import React, { useState } from "react";
import { Check, Copy, FileText, Volume2 } from "lucide-react";
import { chatStore } from "../stores/chatStore";
import type { ChatMessage } from "../types";
import { MarkdownContent } from "./MarkdownContent";
import { ToolCallCard } from "./ToolCallCard";

export const MessageItem: React.FC<{ msg: ChatMessage }> = React.memo(({ msg }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    void navigator.clipboard?.writeText?.(msg.content);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1400);
  };

  return (
    <article
      className={`msg-bubble ${msg.role === "user" ? "msg-user" : "msg-assistant"}`}
      data-testid={`message-item-${msg.id}`}
    >
      <div className="msg-header">
        <span className="msg-header-meta">
          <strong>{msg.role === "user" ? "Operator" : "Assistant"}</strong>
          {msg.provider && msg.model ? (
            <code>
              {msg.provider}/{msg.model}
            </code>
          ) : null}
          {msg.routing_mode ? (
            <span className="badge badge-neutral" data-testid="message-routing-badge">
              {msg.routing_mode}
              {msg.routing_reason ? ` · ${msg.routing_reason}` : ""}
            </span>
          ) : null}
          {msg.usage ? (
            <span className="muted-note mono">
              {msg.usage.total_tokens} tok
              {msg.usage.tokens_per_sec > 0 ? ` · ${msg.usage.tokens_per_sec} t/s` : ""}
              {msg.usage.estimated_cost_usd > 0
                ? ` · $${msg.usage.estimated_cost_usd.toFixed(4)}`
                : ""}
            </span>
          ) : null}
          {msg.streaming ? <span className="badge badge-simulated">streaming</span> : null}
          {msg.stopped ? (
            <span className="badge badge-stale" data-testid="message-stopped-badge">
              stopped
            </span>
          ) : null}
        </span>

        {msg.role === "assistant" && msg.content ? (
          <span className="msg-header-meta">
            <button
              type="button"
              className="btn btn-sm"
              onClick={handleCopy}
              aria-label="Copy message"
            >
              {copied ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
              <span>{copied ? "Copied" : "Copy"}</span>
            </button>
            {!msg.streaming ? (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void chatStore.previewSpeech(msg.content.trim().slice(0, 1000))}
              >
                <Volume2 size={12} aria-hidden="true" />
                <span>Preview Speech</span>
              </button>
            ) : null}
          </span>
        ) : null}
      </div>

      {msg.tools.map((t) => (
        <ToolCallCard key={t.call_id} tool={t} />
      ))}

      {msg.attachments && msg.attachments.length > 0 ? (
        <div className="attachment-strip attachment-strip-msg" data-testid="message-attachments">
          {msg.attachments.map((att) => (
            <button
              key={att.id}
              type="button"
              className="attachment-chip attachment-chip-main"
              onClick={() => void chatStore.openAttachmentPreview(att.id)}
            >
              {att.thumbnail_data_url ? (
                <img
                  src={att.thumbnail_data_url}
                  alt={att.filename}
                  className="attachment-thumb"
                />
              ) : (
                <FileText size={13} aria-hidden="true" />
              )}
              <span className="attachment-chip-name">{att.filename}</span>
              <span className="badge badge-neutral">{att.category}</span>
            </button>
          ))}
        </div>
      ) : null}

      {msg.warnings && msg.warnings.length > 0
        ? msg.warnings.map((w, idx) => (
            <div key={idx} className="warning-banner" data-testid="message-warning-banner">
              {w}
            </div>
          ))
        : null}

      {msg.role === "assistant" ? (
        msg.content ? (
          <MarkdownContent content={msg.content} />
        ) : (
          <div className="msg-text">{msg.streaming ? "..." : ""}</div>
        )
      ) : (
        <div className="msg-text">{msg.content}</div>
      )}

      {msg.error ? <div className="error-banner">{msg.error}</div> : null}
    </article>
  );
});

MessageItem.displayName = "MessageItem";
