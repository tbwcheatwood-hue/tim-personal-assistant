import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type {
  AttachmentMeta,
  AttachmentPreview,
  ChatMessage,
  ChatStreamEvent,
  ChatThreadDetail,
  ChatToolTrace,
  ModelsResponse,
  ProviderId,
  RoutingMode,
  VoiceStatus,
  VoiceTTSPlayResult,
  VoiceTTSPreview
} from "../types";
import { approvalStore } from "./approvalStore";
import { settingsStore } from "./settingsStore";
import { telemetryStore } from "./telemetryStore";
import { threadStore } from "./threadStore";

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
  activeRequestId: string | null;
  pendingAttachments: AttachmentMeta[];
  previewAttachment: AttachmentPreview | null;
  previewLoading: boolean;
  voiceStatus: VoiceStatus | null;
  recording: boolean;
  ttsPreview: VoiceTTSPreview | null;
  ttsPlaying: boolean;
  lastTranscript: string;
  draftInjection: DraftInjection | null;
  vaultNamespace: string | null;
  routingModeOverride: RoutingMode | null;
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
    activeRequestId: null,
    pendingAttachments: [],
    previewAttachment: null,
    previewLoading: false,
    voiceStatus: null,
    recording: false,
    ttsPreview: null,
    ttsPlaying: false,
    lastTranscript: "",
    draftInjection: null,
    vaultNamespace: null,
    routingModeOverride: null
  };
}

let state: ChatState = createDefaultState();
let draftSeq = 0;
const stoppedRequestIds = new Set<string>();
const listeners = new Set<() => void>();

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 8192;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function mergePendingAttachments(
  existing: AttachmentMeta[],
  incoming: AttachmentMeta[]
): AttachmentMeta[] {
  const map = new Map<string, AttachmentMeta>();
  for (const item of existing) map.set(item.id, item);
  for (const item of incoming) map.set(item.id, item);
  return Array.from(map.values()).slice(0, 10);
}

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
  if (name.startsWith("mcp_")) return "mcp-hub";
  if (name.startsWith("vault_")) return "vault";
  if (name.startsWith("email_triage") || name.startsWith("email_")) return "email-triage";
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
      const patch: Partial<ChatState> = { models: res, modelsError: null };
      if (state.provider === "temu-borg") {
        const loaded = res.temu_borg?.loaded_models ?? [];
        const available = res.temu_borg?.available_models ?? [];
        const known = new Set([...loaded, ...available].map((item) => item.id));
        if (!known.has(state.model)) {
          const nextModel = loaded[0]?.id ?? available[0]?.id;
          if (nextModel) {
            patch.model = nextModel;
          }
        }
      }
      updateState(patch);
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
    if (state.streaming) {
      void this.stopStreaming();
    }
    void bridgeApi.clearAttachments().catch(() => {});
    threadStore.setActiveThreadId(null);
    updateState({
      sessionId: null,
      messages: [],
      pendingAttachments: [],
      previewAttachment: null,
      previewLoading: false
    });
  },

  loadThread(thread: ChatThreadDetail): void {
    if (state.streaming) {
      void this.stopStreaming();
    }
    const nextProvider: ProviderId =
      thread.provider === "lm-studio" || thread.provider === "temu-borg"
        ? thread.provider
        : "gemini";
    const loadedMessages: ChatMessage[] = (thread.messages ?? []).map((m) => ({
      id: m.id,
      role: m.role,
      content: m.content,
      provider:
        m.provider === "lm-studio" || m.provider === "temu-borg" || m.provider === "gemini"
          ? m.provider
          : nextProvider,
      model: m.model ?? thread.model,
      tools: Array.isArray(m.tools) ? m.tools : [],
      attachments: Array.isArray(m.attachments) ? m.attachments : undefined,
      warnings: Array.isArray(m.warnings) && m.warnings.length > 0 ? m.warnings : undefined,
      error: m.error ?? undefined,
      stopped: Boolean(m.stopped),
      streaming: false
    }));
    updateState({
      sessionId: thread.thread_id,
      provider: nextProvider,
      model: thread.model || state.model,
      messages: loadedMessages,
      pendingAttachments: [],
      previewAttachment: null,
      previewLoading: false,
      streaming: false,
      activeRequestId: null
    });
  },

  async pickAttachments(): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      const staged = await bridgeApi.pickAndStageAttachments();
      if (staged.length > 0) {
        updateState({
          pendingAttachments: mergePendingAttachments(state.pendingAttachments, staged)
        });
      }
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async handleDroppedPaths(paths: string[]): Promise<void> {
    if (!paths.length) return;
    telemetryStore.setErrorBanner(null);
    try {
      const staged = await bridgeApi.stageDroppedAttachments(paths);
      if (staged.length > 0) {
        updateState({
          pendingAttachments: mergePendingAttachments(state.pendingAttachments, staged)
        });
      }
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async pasteFile(file: File): Promise<void> {
    telemetryStore.setErrorBanner(null);
    const tmpId = `tmp_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    const placeholder: AttachmentMeta = {
      id: tmpId,
      filename: file.name || "pasted-image.png",
      size_bytes: file.size,
      sha256: "",
      mime_type: file.type || "application/octet-stream",
      category: file.type.startsWith("image/") ? "image" : "binary",
      status: "parsing",
      truncated: false,
      estimated_tokens: 0
    };
    updateState({
      pendingAttachments: [...state.pendingAttachments, placeholder].slice(0, 10)
    });
    try {
      const buf = await file.arrayBuffer();
      const b64 = arrayBufferToBase64(buf);
      const staged = await bridgeApi.stagePastedAttachment({
        filename: placeholder.filename,
        mimeType: placeholder.mime_type,
        dataBase64: b64
      });
      const withoutTmp = state.pendingAttachments.filter((a) => a.id !== tmpId);
      updateState({
        pendingAttachments: mergePendingAttachments(withoutTmp, [staged])
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({
        pendingAttachments: state.pendingAttachments.map((a) =>
          a.id === tmpId ? { ...a, status: "error", error: msg } : a
        )
      });
      telemetryStore.setErrorBanner(msg);
    }
  },

  removePendingAttachment(attachmentId: string): void {
    updateState({
      pendingAttachments: state.pendingAttachments.filter((a) => a.id !== attachmentId)
    });
    if (!attachmentId.startsWith("tmp_")) {
      void bridgeApi.removeAttachment(attachmentId).catch(() => {});
    }
  },

  async openAttachmentPreview(attachmentId: string): Promise<void> {
    updateState({ previewLoading: true, previewAttachment: null });
    try {
      const preview = await bridgeApi.getAttachmentPreview(attachmentId);
      updateState({ previewAttachment: preview, previewLoading: false });
    } catch (err) {
      const fallback = state.pendingAttachments.find((a) => a.id === attachmentId);
      if (fallback) {
        updateState({
          previewAttachment: {
            ...fallback,
            text_preview: fallback.error ?? fallback.warning ?? "",
            image_data_url: fallback.thumbnail_data_url ?? null
          },
          previewLoading: false
        });
      } else {
        updateState({ previewLoading: false });
        telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
      }
    }
  },

  closeAttachmentPreview(): void {
    updateState({ previewAttachment: null, previewLoading: false });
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

  setVaultNamespace(vaultNamespace: string | null): void {
    const cleaned = vaultNamespace?.trim() || null;
    if (state.vaultNamespace === cleaned) return;
    updateState({ vaultNamespace: cleaned });
  },

  setRoutingModeOverride(routingModeOverride: RoutingMode | null): void {
    if (state.routingModeOverride === routingModeOverride) return;
    updateState({ routingModeOverride });
  },

  async captureScreenRegion(): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      const staged = await bridgeApi.captureScreenRegion();
      updateState({
        pendingAttachments: mergePendingAttachments(state.pendingAttachments, [staged])
      });
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async captureClipboardContext(): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      const staged = await bridgeApi.captureClipboardContext();
      updateState({
        pendingAttachments: mergePendingAttachments(state.pendingAttachments, [staged])
      });
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async sendMessage(text: string): Promise<void> {
    const reqId = `req_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`;
    telemetryStore.setErrorBanner(null);

    const attachmentsToSend = state.pendingAttachments.filter(
      (a) => a.status !== "parsing" && a.status !== "error"
    );
    const attachmentIds = attachmentsToSend.map((a) => a.id);

    const userMsg: ChatMessage = {
      id: `usr_${reqId}`,
      role: "user",
      content: text,
      tools: [],
      attachments: attachmentsToSend.length > 0 ? attachmentsToSend : undefined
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
      activeRequestId: reqId,
      pendingAttachments: state.pendingAttachments.filter(
        (a) => a.status === "parsing" || a.status === "error"
      ),
      messages: [...state.messages, userMsg, assistantMsg]
    });

    try {
      await bridgeApi.sendChatMessage({
        requestId: reqId,
        provider: state.provider,
        model: state.model,
        message: text,
        sessionId: state.sessionId,
        attachmentIds,
        routingMode: state.routingModeOverride,
        vaultNamespace: state.vaultNamespace
      });
    } catch (err) {
      if (stoppedRequestIds.has(reqId)) {
        return;
      }
      const msg = err instanceof Error ? err.message : String(err);
      updateState({
        streaming: false,
        activeRequestId: null,
        messages: state.messages.map((m) =>
          m.id === reqId ? { ...m, error: msg, streaming: false } : m
        )
      });
      return;
    }

    if (state.activeRequestId === reqId && state.streaming) {
      updateState({
        streaming: false,
        activeRequestId: null,
        messages: state.messages.map((m) =>
          m.id === reqId ? { ...m, streaming: false } : m
        )
      });
    }
  },

  async stopStreaming(): Promise<void> {
    const reqId = state.activeRequestId;
    if (reqId) {
      stoppedRequestIds.add(reqId);
      while (stoppedRequestIds.size > 50) {
        const oldest = stoppedRequestIds.values().next().value;
        if (oldest === undefined) break;
        stoppedRequestIds.delete(oldest);
      }
    }
    if (state.streaming || state.messages.some((m) => m.streaming)) {
      updateState({
        streaming: false,
        activeRequestId: null,
        messages: state.messages.map((m) =>
          m.streaming ? { ...m, streaming: false, stopped: true } : m
        )
      });
    }
    try {
      await bridgeApi.stopChatStream(reqId);
    } catch {
      // Ignore if backend stream already finished.
    }
  },

  handleChatEvent(ev: ChatStreamEvent): void {
    if (stoppedRequestIds.has(ev.request_id)) {
      return;
    }
    if (ev.type === "approval_queued") {
      void approvalStore.refreshQueue();
      void telemetryStore.refreshStatus();
    }
    const now = Date.now();
    const nextMessages = state.messages.map((m) => {
      if (m.id !== ev.request_id) return m;
      if (ev.type === "session") {
        return {
          ...m,
          provider: ev.provider ?? m.provider,
          model: ev.model ?? m.model,
          routing_mode: ev.routing_mode ?? m.routing_mode,
          routing_reason: ev.routing_reason ?? m.routing_reason
        };
      }
      if (ev.type === "text_delta" && ev.text) {
        return { ...m, content: m.content + ev.text };
      }
      if (ev.type === "tool_call" && ev.call_id && ev.name) {
        const srvId =
          typeof ev.arguments?.server_id === "string" ? ev.arguments.server_id : undefined;
        const trace: ChatToolTrace = {
          call_id: ev.call_id,
          name: ev.name,
          arguments: ev.arguments ?? {},
          started_at_ms: now,
          adapter: inferToolAdapter(ev.name),
          mcp_server_id: srvId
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
            const mcpTask =
              ev.result && typeof ev.result.mcp_task === "object" && ev.result.mcp_task !== null
                ? (ev.result.mcp_task as unknown as ChatToolTrace["mcp_task"])
                : undefined;
            const srvId =
              (typeof ev.result?.server_id === "string" ? ev.result.server_id : undefined) ??
              t.mcp_server_id;
            return {
              ...t,
              result: ev.result,
              untrusted_data: ev.untrusted_data,
              latency_ms: latency,
              status_indicator: inferToolIndicator(ev.result),
              mcp_server_id: srvId,
              mcp_task: mcpTask ?? t.mcp_task
            };
          })
        };
      }
      if (ev.type === "warning" && ev.warning) {
        return {
          ...m,
          warnings: [...(m.warnings ?? []), ev.warning]
        };
      }
      if (ev.type === "error") {
        return { ...m, error: ev.error ?? "Unknown stream error", streaming: false };
      }
      if (ev.type === "stopped") {
        return { ...m, streaming: false, stopped: true };
      }
      if (ev.type === "done") {
        return {
          ...m,
          provider: ev.provider ?? m.provider,
          model: ev.model ?? m.model,
          routing_mode: ev.routing_mode ?? m.routing_mode,
          routing_reason: ev.routing_reason ?? m.routing_reason,
          usage: ev.usage ?? m.usage,
          streaming: false
        };
      }
      return m;
    });

    const isFinished = ev.type === "done" || ev.type === "error" || ev.type === "stopped";
    const finishedMsg =
      ev.type === "done"
        ? nextMessages.find((m) => m.id === ev.request_id && m.role === "assistant")
        : undefined;
    const nextSessionId = ev.session_id ?? state.sessionId;
    updateState({
      sessionId: nextSessionId,
      messages: nextMessages,
      streaming: isFinished ? false : state.streaming,
      activeRequestId: isFinished ? null : state.activeRequestId
    });
    if (ev.session_id) {
      threadStore.setActiveThreadId(ev.session_id);
    }
    if (isFinished) {
      void threadStore.refreshThreads();
    }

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
        void bridgeApi
          .kayockVoicePreviewSpeak({ text: replyText, consentGranted: true })
          .then((res) => {
            if ("played" in res && !res.played) {
              telemetryStore.setErrorBanner(
                res.status === "muted"
                  ? "Audio is muted. Unmute Voice Mute to hear playback."
                  : res.error ?? "Voice playback unavailable."
              );
            }
          })
          .catch((err) => {
            telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
          });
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

  stagePreview(preview: VoiceTTSPreview): void {
    updateState({ ttsPreview: preview });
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

  async playPreview(previewId: string): Promise<VoiceTTSPlayResult | null> {
    telemetryStore.setErrorBanner(null);
    updateState({ ttsPlaying: true });
    try {
      const res = await bridgeApi.voiceTtsPlay(previewId, true);
      if (!res.played) {
        telemetryStore.setErrorBanner(
          res.status === "muted"
            ? "Audio is muted. Unmute Voice Mute to hear playback."
            : res.error ?? "Audio playback unavailable."
        );
      } else {
        updateState({ ttsPreview: null });
      }
      return res;
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
      return null;
    } finally {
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
    stoppedRequestIds.clear();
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
