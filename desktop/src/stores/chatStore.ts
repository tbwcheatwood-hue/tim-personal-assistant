import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type {
  ChatMessage,
  ChatStreamEvent,
  ChatToolTrace,
  ModelsResponse,
  ProviderId,
  VoiceStatus,
  VoiceTTSPreview
} from "../types";
import { approvalStore } from "./approvalStore";
import { settingsStore } from "./settingsStore";
import { telemetryStore } from "./telemetryStore";

export interface DraftInjection {
  seq: number;
  text: string;
}

export interface ChatState {
  models: ModelsResponse | null;
  modelsError: string | null;
  provider: ProviderId;
  model: string;
  sessionId: string | null;
  messages: ChatMessage[];
  streaming: boolean;
  voiceStatus: VoiceStatus | null;
  recording: boolean;
  ttsPreview: VoiceTTSPreview | null;
  ttsPlaying: boolean;
  lastTranscript: string;
  draftInjection: DraftInjection | null;
}

function createDefaultState(): ChatState {
  return {
    models: null,
    modelsError: null,
    provider: "gemini",
    model: "gemini-4-hydrogen",
    sessionId: null,
    messages: [],
    streaming: false,
    voiceStatus: null,
    recording: false,
    ttsPreview: null,
    ttsPlaying: false,
    lastTranscript: "",
    draftInjection: null
  };
}

let state: ChatState = createDefaultState();
let draftSeq = 0;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<ChatState>): void {
  state = { ...state, ...patch };
  emit();
}

export function inferToolAdapter(toolName: string): string {
  const name = toolName.toLowerCase();
  if (name.startsWith("temu_borg")) return "temu-borg";
  if (name.includes("lm_studio") || name.includes("lmstudio")) return "lm-studio";
  if (name.startsWith("homelab")) return "homelab";
  if (name.startsWith("calendar") || name.startsWith("task")) return "calendar-tasks";
  if (name.startsWith("voice") || name.includes("stt") || name.includes("tts")) return "voice";
  return "bridge";
}

export function inferToolIndicator(
  result: Record<string, unknown> | undefined
): "live" | "stale" | "simulated" | "unavailable" {
  if (!result) return "live";
  const indicator = typeof result.indicator === "string" ? result.indicator.toLowerCase() : "";
  if (
    indicator === "live" ||
    indicator === "stale" ||
    indicator === "simulated" ||
    indicator === "unavailable"
  ) {
    return indicator;
  }
  const status = typeof result.status === "string" ? result.status.toLowerCase() : "";
  if (status === "unavailable" || status === "offline" || status === "error" || result.error) {
    return "unavailable";
  }
  if (status === "stale") return "stale";
  if (status === "simulated") return "simulated";
  return "live";
}

export const chatStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): ChatState {
    return state;
  },

  async refreshModels(): Promise<void> {
    try {
      const res = await bridgeApi.getModels();
      updateState({ models: res, modelsError: null });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({ modelsError: msg });
      telemetryStore.setErrorBanner(msg);
    }
  },

  selectModel(provider: ProviderId, model: string): void {
    if (state.provider === provider && state.model === model) return;
    updateState({ provider, model });
  },

  newSession(): void {
    updateState({ sessionId: null, messages: [] });
  },

  injectDraftText(text: string): void {
    draftSeq += 1;
    updateState({
      draftInjection: { seq: draftSeq, text }
    });
  },

  setLastTranscript(lastTranscript: string): void {
    if (state.lastTranscript === lastTranscript) return;
    updateState({ lastTranscript });
  },

  async sendMessage(text: string): Promise<void> {
    const reqId = `req_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`;
    telemetryStore.setErrorBanner(null);

    const userMsg: ChatMessage = {
      id: `usr_${reqId}`,
      role: "user",
      content: text,
      tools: []
    };
    const assistantMsg: ChatMessage = {
      id: reqId,
      role: "assistant",
      content: "",
      provider: state.provider,
      model: state.model,
      tools: [],
      streaming: true
    };
    updateState({
      streaming: true,
      messages: [...state.messages, userMsg, assistantMsg]
    });

    try {
      await bridgeApi.sendChatMessage({
        requestId: reqId,
        provider: state.provider,
        model: state.model,
        message: text,
        sessionId: state.sessionId
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({
        streaming: false,
        messages: state.messages.map((m) =>
          m.id === reqId ? { ...m, error: msg, streaming: false } : m
        )
      });
    }
  },

  handleChatEvent(ev: ChatStreamEvent): void {
    if (ev.type === "approval_queued") {
      void approvalStore.refreshQueue();
      void telemetryStore.refreshStatus();
    }
    const now = Date.now();
    const nextMessages = state.messages.map((m) => {
      if (m.id !== ev.request_id) return m;
      if (ev.type === "text_delta" && ev.text) {
        return { ...m, content: m.content + ev.text };
      }
      if (ev.type === "tool_call" && ev.call_id && ev.name) {
        const trace: ChatToolTrace = {
          call_id: ev.call_id,
          name: ev.name,
          arguments: ev.arguments ?? {},
          started_at_ms: now,
          adapter: inferToolAdapter(ev.name)
        };
        return {
          ...m,
          tools: [...m.tools, trace]
        };
      }
      if (ev.type === "tool_result" && ev.call_id) {
        return {
          ...m,
          tools: m.tools.map((t) => {
            if (t.call_id !== ev.call_id) return t;
            const latency =
              typeof t.started_at_ms === "number" ? Math.max(0, now - t.started_at_ms) : undefined;
            return {
              ...t,
              result: ev.result,
              untrusted_data: ev.untrusted_data,
              latency_ms: latency,
              status_indicator: inferToolIndicator(ev.result)
            };
          })
        };
      }
      if (ev.type === "error") {
        return { ...m, error: ev.error ?? "Unknown stream error", streaming: false };
      }
      if (ev.type === "done") {
        return { ...m, streaming: false };
      }
      return m;
    });

    const isFinished = ev.type === "done" || ev.type === "error";
    const finishedMsg =
      ev.type === "done"
        ? nextMessages.find((m) => m.id === ev.request_id && m.role === "assistant")
        : undefined;
    updateState({
      sessionId: ev.session_id ?? state.sessionId,
      messages: nextMessages,
      streaming: isFinished ? false : state.streaming
    });

    if (
      finishedMsg &&
      finishedMsg.content.trim() &&
      !state.voiceStatus?.muted &&
      settingsStore.getSnapshot().settingsData?.settings.kayock_voice_auto_speak
    ) {
      const replyText = finishedMsg.content.trim().slice(0, 1000);
      const reqPreview =
        settingsStore.getSnapshot().settingsData?.settings.require_tts_preview ?? true;
      if (reqPreview) {
        void this.previewSpeech(replyText);
      } else if (state.voiceStatus?.tts_consent) {
        void bridgeApi.kayockVoicePreviewSpeak({ text: replyText, consentGranted: true });
      }
    }
  },

  async refreshVoice(): Promise<void> {
    try {
      const vs = await bridgeApi.getVoiceStatus();
      updateState({ voiceStatus: vs, recording: Boolean(vs.recording) });
    } catch {
      // Optional voice status check.
    }
  },

  async toggleMic(autoSubmit: boolean): Promise<string | null> {
    telemetryStore.setErrorBanner(null);
    try {
      if (!state.recording) {
        await bridgeApi.voiceSttStart();
        updateState({ recording: true });
        return null;
      }
      const res = await bridgeApi.voiceSttStop();
      updateState({ recording: false });
      const text = (res.text || "").trim();
      if (!text) return null;
      if (autoSubmit) {
        await this.sendMessage(text);
        return null;
      }
      draftSeq += 1;
      updateState({
        lastTranscript: text,
        draftInjection: { seq: draftSeq, text }
      });
      return text;
    } catch (err) {
      updateState({ recording: false });
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
      return null;
    }
  },

  async previewSpeech(text: string): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      const preview = await bridgeApi.voiceTtsPreview(text);
      updateState({ ttsPreview: preview });
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async playPreview(previewId: string): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      updateState({ ttsPlaying: true });
      await bridgeApi.voiceTtsPlay(previewId, true);
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
      updateState({ ttsPlaying: false });
    }
  },

  dismissPreview(): void {
    updateState({ ttsPreview: null, ttsPlaying: false });
  },

  async stopPlayback(): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      await bridgeApi.voiceTtsStop(false);
      updateState({ ttsPlaying: false });
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async toggleMute(): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      const nextMuted = !state.voiceStatus?.muted;
      const updated = await bridgeApi.updateVoiceSettings({ muted: nextMuted });
      const prev = state.voiceStatus;
      updateState({
        voiceStatus: prev
          ? { ...prev, muted: updated.muted, tts_consent: updated.tts_consent }
          : {
              service_id: "voice",
              status: "healthy",
              recording: state.recording,
              muted: updated.muted,
              tts_consent: updated.tts_consent
            }
      });
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async toggleTtsConsent(): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      const nextConsent = !state.voiceStatus?.tts_consent;
      const updated = await bridgeApi.updateVoiceSettings({ ttsConsent: nextConsent });
      const prev = state.voiceStatus;
      updateState({
        voiceStatus: prev
          ? { ...prev, muted: updated.muted, tts_consent: updated.tts_consent }
          : {
              service_id: "voice",
              status: "healthy",
              recording: state.recording,
              muted: updated.muted,
              tts_consent: updated.tts_consent
            }
      });
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  reset(): void {
    draftSeq = 0;
    state = createDefaultState();
    emit();
  }
};

export function useChatSelector<T>(selector: (s: ChatState) => T): T {
  return useSyncExternalStore(
    chatStore.subscribe,
    () => selector(chatStore.getSnapshot()),
    () => selector(chatStore.getSnapshot())
  );
}
