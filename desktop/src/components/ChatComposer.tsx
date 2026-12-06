import React, { useEffect, useState } from "react";
import { Send } from "lucide-react";
import { chatStore, useChatSelector } from "../stores/chatStore";

export const ChatComposer: React.FC = React.memo(() => {
  const [draft, setDraft] = useState("");
  const streaming = useChatSelector((s) => s.streaming);
  const draftInjection = useChatSelector((s) => s.draftInjection);

  useEffect(() => {
    if (!draftInjection || !draftInjection.text) return;
    setDraft((prev) =>
      prev.trim() ? `${prev.trim()} ${draftInjection.text}` : draftInjection.text
    );
  }, [draftInjection]);

  const submit = () => {
    const trimmed = draft.trim();
    if (!trimmed || streaming) return;
    setDraft("");
    void chatStore.sendMessage(trimmed);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submit();
  };

  return (
    <form className="chat-composer" onSubmit={handleSubmit} data-testid="chat-composer">
      <textarea
        className="textarea-input"
        placeholder="Ask the assistant to inspect bridge status, homelab telemetry, Temu Borg, or propose memory/actions..."
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        }}
        aria-label="Message input"
      />
      <button type="submit" className="btn btn-primary" disabled={streaming || !draft.trim()}>
        <Send size={14} aria-hidden="true" />
        <span>{streaming ? "Streaming..." : "Send"}</span>
      </button>
    </form>
  );
});

ChatComposer.displayName = "ChatComposer";
