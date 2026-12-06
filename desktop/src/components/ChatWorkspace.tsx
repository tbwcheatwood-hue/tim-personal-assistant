import React, { useEffect, useState } from "react";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { PanelLeftClose, PanelLeftOpen, Plus, RefreshCw, UploadCloud } from "lucide-react";
import { chatStore, useChatSelector } from "../stores/chatStore";
import { layoutStore, useLayoutSelector } from "../stores/layoutStore";
import { useSettingsSelector } from "../stores/settingsStore";
import { threadStore } from "../stores/threadStore";
import { AttachmentPreviewModal } from "./AttachmentPreviewModal";
import { ChatComposer } from "./ChatComposer";
import { MessageList } from "./MessageList";
import { ThreadsSidebar } from "./ThreadsSidebar";
import { VoiceBar } from "./VoiceBar";

export const ChatWorkspace: React.FC = React.memo(() => {
  const models = useChatSelector((s) => s.models);
  const modelsError = useChatSelector((s) => s.modelsError);
  const provider = useChatSelector((s) => s.provider);
  const model = useChatSelector((s) => s.model);
  const sttHotkey = useSettingsSelector((s) => s.settingsData?.settings.stt_hotkey);
  const threadsCollapsed = useLayoutSelector((s) => s.threadsSidebarCollapsed);
  const [dragActive, setDragActive] = useState(false);

  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    try {
      void getCurrentWebview()
        .onDragDropEvent((event) => {
          const payload = event.payload;
          if (payload.type === "enter" || payload.type === "over") {
            setDragActive(true);
          } else if (payload.type === "drop") {
            setDragActive(false);
            if (payload.paths.length > 0) {
              void chatStore.handleDroppedPaths(payload.paths);
            }
          } else {
            setDragActive(false);
          }
        })
        .then((fn) => {
          if (disposed) fn();
          else unlisten = fn;
        })
        .catch(() => {
          // Safe fallback when Tauri webview IPC is absent (unit tests)
        });
    } catch {
      // Safe fallback when Tauri webview IPC is absent (unit tests)
    }
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  const selectedValue = `${provider}::${model}`;
  const geminiConfigured = models?.gemini.configured ?? false;
  const loadedLocal = models?.lm_studio.loaded_models ?? [];
  const lmStudioOffline = Boolean(models && models.lm_studio.status !== "healthy");
  const temuLoaded = models?.temu_borg?.loaded_models ?? [];
  const temuAvailable = models?.temu_borg?.available_models ?? [];
  const temuHasModels = temuLoaded.length + temuAvailable.length > 0;
  const temuOffline = Boolean(
    provider === "temu-borg" && models?.temu_borg && models.temu_borg.status !== "healthy" && !temuHasModels
  );

  const handleModelChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const [nextProvider, ...rest] = e.target.value.split("::");
    const nextModel = rest.join("::");
    if (nextProvider === "gemini" || nextProvider === "lm-studio" || nextProvider === "temu-borg") {
      chatStore.selectModel(nextProvider, nextModel);
    }
  };

  return (
    <section
      className={`chat-shell ${threadsCollapsed ? "threads-collapsed" : ""}`}
      aria-label="Assistant Chat"
      data-testid="chat-workspace"
    >
      {!threadsCollapsed ? <ThreadsSidebar /> : null}

      <div className="chat-layout">
        <div className="card chat-toolbar">
          <div className="safety-left">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => layoutStore.toggleThreadsSidebar()}
              data-testid="toggle-threads-btn"
              title="Toggle Threads Sidebar (Ctrl+Shift+T)"
            >
              {threadsCollapsed ? (
                <PanelLeftOpen size={13} aria-hidden="true" />
              ) : (
                <PanelLeftClose size={13} aria-hidden="true" />
              )}
              <span>Threads</span>
            </button>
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

            <optgroup label={`Temu Borg (${models?.temu_borg?.status ?? "unknown"})`}>
              {!temuHasModels ? (
                <option value="temu-borg::unavailable" disabled>
                  Temu Borg UNAVAILABLE — no swarm model
                </option>
              ) : (
                <>
                  {temuLoaded.map((m) => (
                    <option key={`temu-${m.id}`} value={`temu-borg::${m.id}`}>
                      {m.id}
                    </option>
                  ))}
                  {temuAvailable.map((m) => (
                    <option key={`temu-avail-${m.id}`} value={`temu-borg::${m.id}`}>
                      {m.id} (not loaded)
                    </option>
                  ))}
                </>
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
          onClick={() => void threadStore.createNewThread()}
          data-testid="new-session-btn"
        >
          <Plus size={12} aria-hidden="true" />
          <span>New Session</span>
        </button>
      </div>

      {temuOffline ? (
        <div className="unavailable-card" data-testid="temu-borg-unavailable-banner">
          <div>
            <strong>
              <span className="badge badge-unavailable">UNAVAILABLE</span>{" "}
              {`Temu Borg offline (${models?.temu_borg?.error ?? models?.temu_borg?.status ?? "unreachable"})`}
            </strong>
          </div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void chatStore.refreshModels()}
            data-testid="retry-temu-models-btn"
          >
            <RefreshCw size={12} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      ) : null}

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

      {dragActive ? (
        <div className="drop-overlay" data-testid="chat-drop-overlay" aria-live="polite">
          <div className="drop-overlay-card">
            <UploadCloud size={28} aria-hidden="true" />
            <strong>Drop files to attach to chat</strong>
            <span className="muted-note">
              Text, code, PDF, DOCX, XLSX, images, audio, and archives (max 20 MiB per file)
            </span>
          </div>
        </div>
      ) : null}

      <AttachmentPreviewModal />
      </div>
    </section>
  );
});

ChatWorkspace.displayName = "ChatWorkspace";
