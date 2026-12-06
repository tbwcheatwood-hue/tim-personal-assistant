import React, { useEffect, useRef, useState } from "react";
import { Camera, Clipboard, Maximize2, Mic, MicOff, Send, Square, X } from "lucide-react";
import { bridgeApi } from "../api";
import { UI_PREFS_STORAGE_KEY } from "../stores/layoutStore";
import type { ProviderId } from "../types";

function syncThemeFromPrefs(): void {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  try {
    const raw = window.localStorage?.getItem(UI_PREFS_STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw) as { theme?: string; uiScale?: number };
    if (parsed.theme) {
      document.documentElement.dataset.theme = parsed.theme;
    }
    if (parsed.uiScale) {
      document.documentElement.dataset.scale = String(parsed.uiScale);
    }
  } catch {
    // Ignore storage errors
  }
}

export const QuickSummonBar: React.FC = () => {
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [recording, setRecording] = useState(false);
  const [attachmentIds, setAttachmentIds] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [provider, setProvider] = useState<ProviderId>("gemini");
  const [model, setModel] = useState("gemini-4-hydrogen");

  const activeReqRef = useRef<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    syncThemeFromPrefs();
    const onStorage = (ev: StorageEvent) => {
      if (ev.key === UI_PREFS_STORAGE_KEY) {
        syncThemeFromPrefs();
      }
    };
    window.addEventListener("storage", onStorage);

    void bridgeApi
      .getSettings?.()
      .then((res) => {
        if (res?.settings) {
          setProvider(res.settings.default_provider);
          if (res.settings.default_provider === "gemini") {
            setModel(res.settings.default_gemini_model);
          }
        }
      })
      .catch(() => {});

    let disposed = false;
    let unlistenChat: (() => void) | undefined;
    let unlistenFocus: (() => void) | undefined;

    void bridgeApi
      .onChatEvent?.((ev) => {
        if (!activeReqRef.current || ev.request_id !== activeReqRef.current) return;
        if (ev.session_id) setSessionId(ev.session_id);
        if (ev.type === "text_delta" && ev.text) {
          setReply((prev) => prev + ev.text);
        } else if (ev.type === "error") {
          setError(ev.error ?? "Stream failed");
          setStreaming(false);
        } else if (ev.type === "done" || ev.type === "stopped") {
          setStreaming(false);
        }
      })
      .then((fn) => {
        if (disposed) fn();
        else unlistenChat = fn;
      });

    void bridgeApi
      .onQuickSummonFocus?.(() => {
        window.setTimeout(() => inputRef.current?.focus(), 10);
      })
      .then((fn) => {
        if (disposed) fn();
        else unlistenFocus = fn;
      });

    return () => {
      disposed = true;
      window.removeEventListener("storage", onStorage);
      unlistenChat?.();
      unlistenFocus?.();
    };
  }, []);

  const handleSend = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = prompt.trim();
    if (!text || streaming) return;
    const reqId = `qs_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    activeReqRef.current = reqId;
    setError(null);
    setReply("");
    setStreaming(true);
    try {
      await bridgeApi.sendChatMessage({
        requestId: reqId,
        provider,
        model,
        message: text,
        sessionId,
        attachmentIds
      });
      setAttachmentIds([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setStreaming(false);
    }
  };

  const handleStop = async () => {
    const reqId = activeReqRef.current;
    setStreaming(false);
    try {
      await bridgeApi.stopChatStream(reqId);
    } catch {
      // Ignore
    }
  };

  const handleTogglePtt = async () => {
    setError(null);
    try {
      if (!recording) {
        await bridgeApi.voiceSttStart();
        setRecording(true);
      } else {
        const res = await bridgeApi.voiceSttStop();
        setRecording(false);
        const text = (res.text || "").trim();
        if (text) {
          setPrompt((prev) => (prev ? `${prev} ${text}` : text));
        }
      }
    } catch (err) {
      setRecording(false);
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleSnapScreen = async () => {
    setError(null);
    try {
      const staged = await bridgeApi.captureScreenRegion();
      setAttachmentIds((prev) => [...prev, staged.id].slice(0, 10));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleAttachClipboard = async () => {
    setError(null);
    try {
      const staged = await bridgeApi.captureClipboardContext();
      setAttachmentIds((prev) => [...prev, staged.id].slice(0, 10));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleExpand = async () => {
    await bridgeApi.expandQuickSummonToMain({
      sessionId,
      draftText: prompt.trim() || null
    });
  };

  return (
    <div
      className="quick-summon-shell"
      data-testid="quick-summon-bar"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          void bridgeApi.hideQuickSummon();
        }
      }}
    >
      <div className="quick-summon-header" data-tauri-drag-region>
        <span className="brand-title" data-tauri-drag-region>
          TIM // QUICK-SUMMON
        </span>
        <div className="action-row">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void handleExpand()}
            data-testid="quick-summon-expand-btn"
          >
            <Maximize2 size={12} aria-hidden="true" />
            <span>Expand to Full Window</span>
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Hide Quick-Summon"
            onClick={() => void bridgeApi.hideQuickSummon()}
          >
            <X size={13} />
          </button>
        </div>
      </div>

      <form className="quick-summon-form" onSubmit={(e) => void handleSend(e)}>
        <input
          ref={inputRef}
          type="text"
          className="text-input quick-summon-input"
          placeholder="Ask Tim or press mic for Kayock Voice STT..."
          aria-label="Quick-Summon input"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          data-testid="quick-summon-input"
        />
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void handleSnapScreen()}
          data-testid="quick-summon-snap-btn"
          title="Capture screen region"
        >
          <Camera size={13} />
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void handleAttachClipboard()}
          data-testid="quick-summon-clip-btn"
          title="Attach clipboard context"
        >
          <Clipboard size={13} />
        </button>
        <button
          type="button"
          className={`btn btn-sm ${recording ? "btn-danger" : ""}`}
          onClick={() => void handleTogglePtt()}
          data-testid="quick-summon-ptt-btn"
          title="Push-to-talk (Kayock Voice / STT)"
        >
          {recording ? <MicOff size={13} /> : <Mic size={13} />}
          <span>{recording ? "Stop Mic" : "PTT"}</span>
        </button>
        {streaming ? (
          <button
            type="button"
            className="btn btn-sm btn-danger"
            onClick={() => void handleStop()}
          >
            <Square size={12} />
            <span>Stop</span>
          </button>
        ) : (
          <button
            type="submit"
            className="btn btn-sm btn-primary"
            disabled={!prompt.trim()}
            data-testid="quick-summon-send-btn"
          >
            <Send size={12} />
            <span>Send</span>
          </button>
        )}
      </form>

      {error ? <div className="error-banner">{error}</div> : null}
      {reply ? (
        <div className="quick-summon-reply" data-testid="quick-summon-reply">
          {reply}
        </div>
      ) : null}
    </div>
  );
};
