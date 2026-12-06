import React, { useState } from "react";
import { Check, Copy, Volume2 } from "lucide-react";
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
          {msg.streaming ? <span className="badge badge-simulated">streaming</span> : null}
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
                onClick={() => void chatStore.previewSpeech(msg.content)}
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
