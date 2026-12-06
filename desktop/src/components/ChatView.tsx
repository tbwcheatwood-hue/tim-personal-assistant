import React, { useState } from "react";
import type { ChatMessage, ModelsResponse, ProviderId } from "../types";

interface ChatViewProps {
  models: ModelsResponse | null;
  provider: ProviderId;
  model: string;
  messages: ChatMessage[];
  streaming: boolean;
  onSelectModel: (provider: ProviderId, model: string) => void;
  onRefreshModels: () => void;
  onSend: (text: string) => void;
  onNewSession: () => void;
}

export const ChatView: React.FC<ChatViewProps> = ({
  models,
  provider,
  model,
  messages,
  streaming,
  onSelectModel,
  onRefreshModels,
  onSend,
  onNewSession
}) => {
  const [draft, setDraft] = useState("");

  const selectedValue = `${provider}::${model}`;

  const handleModelChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const [nextProvider, ...rest] = e.target.value.split("::");
    const nextModel = rest.join("::");
    if (nextProvider === "gemini" || nextProvider === "lm-studio") {
      onSelectModel(nextProvider, nextModel);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed || streaming) return;
    setDraft("");
    onSend(trimmed);
  };

  const geminiConfigured = models?.gemini.configured ?? false;
  const loadedLocal = models?.lm_studio.loaded_models ?? [];

  return (
    <section className="chat-layout" aria-label="Assistant Chat">
      <div className="card chat-toolbar">
        <div className="safety-left">
          <label htmlFor="model-select" className="muted-note">
            Model
          </label>
          <select
            id="model-select"
            className="select-input"
            value={selectedValue}
            onChange={handleModelChange}
            disabled={streaming}
          >
            <optgroup label={`Gemini API (${geminiConfigured ? "Key Configured" : "Key Unset"})`}>
              {(models?.gemini.models ?? [
                { id: "gemini-4-hydrogen", provider: "gemini", default: true, configured: false }
              ]).map((m) => (
                <option key={`gemini:${m.id}`} value={`gemini::${m.id}`}>
                  Gemini: {m.id}
                </option>
              ))}
            </optgroup>
            <optgroup
              label={`LM Studio Local (${models?.lm_studio.status ?? "unknown"})`}
            >
              {loadedLocal.length === 0 ? (
                <option value="lm-studio::" disabled>
                  No local model currently loaded
                </option>
              ) : (
                loadedLocal.map((m) => (
                  <option key={`lm-studio:${m.id}`} value={`lm-studio::${m.id}`}>
                    LM Studio: {m.id}
                  </option>
                ))
              )}
            </optgroup>
          </select>
          <button
            type="button"
            className="btn"
            onClick={onRefreshModels}
            disabled={streaming}
          >
            Refresh Models
          </button>
        </div>

        <div className="safety-right">
          <button
            type="button"
            className="btn"
            disabled
            title="Local STT/TTS pipeline scheduled for Phase 4"
          >
            Voice (Phase 4)
          </button>
          <button type="button" className="btn" onClick={onNewSession} disabled={streaming}>
            New Session
          </button>
        </div>
      </div>

      <div className="chat-messages" data-testid="chat-timeline">
        {messages.length === 0 ? (
          <p className="muted-note">
            Start a conversation. Tool calls and untrusted outputs are displayed transparently
            below each assistant turn; memory writes and controlled actions wait in the Approval
            Queue.
          </p>
        ) : (
          messages.map((msg) => (
            <article
              key={msg.id}
              className={`msg-bubble ${msg.role === "user" ? "msg-user" : "msg-assistant"}`}
            >
              <div className="msg-header">
                <strong>{msg.role === "user" ? "You" : "Assistant"}</strong>
                {msg.model ? <code>{msg.model}</code> : null}
                {msg.streaming ? <span className="badge badge-simulated">streaming</span> : null}
              </div>

              {msg.tools.map((tool) => (
                <details key={tool.call_id} className="tool-card" open>
                  <summary>
                    <span>Tool: <code>{tool.name}</code></span>
                    {tool.untrusted_data ? (
                      <span className="badge badge-stale">untrusted_data</span>
                    ) : null}
                  </summary>
                  <div className="muted-note">Input arguments:</div>
                  <pre className="code-block">{JSON.stringify(tool.arguments, null, 2)}</pre>
                  {tool.result !== undefined ? (
                    <>
                      <div className="muted-note">Output:</div>
                      <pre className="code-block">{JSON.stringify(tool.result, null, 2)}</pre>
                    </>
                  ) : null}
                </details>
              ))}

              {msg.content ? <div className="msg-text">{msg.content}</div> : null}
              {msg.error ? <div className="error-banner">{msg.error}</div> : null}
            </article>
          ))
        )}
      </div>

      <form className="chat-composer" onSubmit={handleSubmit}>
        <textarea
          className="textarea-input"
          placeholder="Ask about local services, approved memory, or propose a record..."
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          disabled={streaming}
          aria-label="Message input"
        />
        <button type="submit" className="btn btn-primary" disabled={streaming || !draft.trim()}>
          {streaming ? "Streaming..." : "Send"}
        </button>
      </form>
    </section>
  );
};
