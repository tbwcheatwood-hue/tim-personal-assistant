import React, { useEffect, useRef, useState } from "react";
import { ArrowDown } from "lucide-react";
import { useChatSelector } from "../stores/chatStore";
import { MessageItem } from "./MessageItem";

export const MessageList: React.FC = React.memo(() => {
  const messages = useChatSelector((s) => s.messages);
  const streaming = useChatSelector((s) => s.streaming);

  const listRef = useRef<HTMLDivElement | null>(null);
  const [autoScrollLocked, setAutoScrollLocked] = useState(true);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setAutoScrollLocked(distanceFromBottom < 64);
  };

  useEffect(() => {
    if (!autoScrollLocked) return;
    const el = listRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [autoScrollLocked, messages, streaming]);

  const jumpToLatest = () => {
    const el = listRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    setAutoScrollLocked(true);
  };

  return (
    <div className="message-list-shell">
      <div
        ref={listRef}
        className="chat-messages"
        onScroll={handleScroll}
        data-testid="chat-message-list"
      >
        {messages.length === 0 ? (
          <p className="muted-note">
            Send a prompt to start. Local tool outputs are tagged as untrusted data and require
            human review for writes or actions.
          </p>
        ) : (
          messages.map((m) => <MessageItem key={m.id} msg={m} />)
        )}
      </div>

      {!autoScrollLocked && messages.length > 0 ? (
        <button
          type="button"
          className="jump-latest-pill"
          data-testid="jump-to-latest-btn"
          onClick={jumpToLatest}
        >
          <ArrowDown size={13} aria-hidden="true" />
          <span>Jump to Latest</span>
        </button>
      ) : null}
    </div>
  );
});

MessageList.displayName = "MessageList";
