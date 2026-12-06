import React from "react";
import { Plus, RefreshCw } from "lucide-react";
import { chatStore, useChatSelector } from "../stores/chatStore";
import { useSettingsSelector } from "../stores/settingsStore";
import { ChatComposer } from "./ChatComposer";
import { MessageList } from "./MessageList";
import { VoiceBar } from "./VoiceBar";

export const ChatWorkspace: React.FC = React.memo(() => {
  const models = useChatSelector((s) => s.models);
  const modelsError = useChatSelector((s) => s.modelsError);
  const provider = useChatSelector((s) => s.provider);
  const model = useChatSelector((s) => s.model);
  const sttHotkey = useSettingsSelector((s) => s.settingsData?.settings.stt_hotkey);

  const selectedValue = `${provider}::${model}`;
  const geminiConfigured = models?.gemini.configured ?? false;
  const loadedLocal = models?.lm_studio.loaded_models ?? [];
  const lmStudioOffline = Boolean(models && models.lm_studio.status !== "healthy");

  const handleModelChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const [nextProvider, ...rest] = e.target.value.split("::");
    const nextModel = rest.join("::");
    if (nextProvider === "gemini" || nextProvider === "lm-studio") {
      chatStore.selectModel(nextProvider, nextModel);
    }
  };

  return (
    <section className="chat-layout" aria-label="Assistant Chat" data-testid="chat-workspace">
      <div className="card chat-toolbar">
        <div className="safety-left">
          <label htmlFor="model-select">
            <strong>Model</strong>
          </label>
          <select
            id="model-select"
            className="select-input"
            value={selectedValue}
            onChange={handleModelChange}
          >
            <optgroup label={`Gemini (${geminiConfigured ? "configured" : "UNAVAILABLE"})`}>
              {(models?.gemini.models ?? [
                { id: "gemini-4-hydrogen", provider: "gemini", default: true, configured: false }
              ]).map((m) => (
                <option key={`gemini-${m.id}`} value={`gemini::${m.id}`}>
                  {m.id}
                  {m.configured ? "" : " (needs key)"}
                </option>
              ))}
            </optgroup>

            <optgroup label={`LM Studio (${models?.lm_studio.status ?? "unknown"})`}>
              {loadedLocal.length === 0 ? (
                <option value="lm-studio::unavailable" disabled>
                  LM Studio UNAVAILABLE — no loaded local model
                </option>
              ) : (
                loadedLocal.map((m) => (
                  <option key={`lm-${m.id}`} value={`lm-studio::${m.id}`}>
                    {m.id}
                  </option>
                ))
              )}
            </optgroup>
          </select>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void chatStore.refreshModels()}
            data-testid="refresh-models-btn"
          >
            <RefreshCw size={12} aria-hidden="true" />
            <span>Refresh Models</span>
          </button>
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={() => chatStore.newSession()}
          data-testid="new-session-btn"
        >
          <Plus size={12} aria-hidden="true" />
          <span>New Session</span>
        </button>
      </div>

      {lmStudioOffline || modelsError ? (
        <div className="unavailable-card" data-testid="lm-studio-unavailable-banner">
          <div>
            <strong>
              <span className="badge badge-unavailable">UNAVAILABLE</span>{" "}
              {modelsError
                ? `Model discovery failed: ${modelsError}`
                : `LM Studio offline (${models?.lm_studio.error ?? models?.lm_studio.status ?? "unreachable"})`}
            </strong>
          </div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void chatStore.refreshModels()}
            data-testid="retry-models-btn"
          >
            <RefreshCw size={12} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      ) : null}

      <MessageList />
      <VoiceBar sttHotkey={sttHotkey} />
      <ChatComposer />
    </section>
  );
});

ChatWorkspace.displayName = "ChatWorkspace";
