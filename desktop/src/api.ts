import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  ActionApproval,
  AttachmentMeta,
  AttachmentPreview,
  BridgeLifecycleEvent,
  BridgeStatus,
  ChatStreamEvent,
  GeminiTestResult,
  HomelabAllowlistResponse,
  KayockVoiceMode,
  KayockVoiceStatus,
  KayockVoicesResponse,
  MemoryProposal,
  ModelsResponse,
  ProviderId,
  SafetyState,
  SecretStatus,
  SettingsResponse,
  ShortcutCreateResult,
  ShortcutStatus,
  UserSettings,
  VoiceInputDevice,
  VoiceOutputDevice,
  VoiceSTTResult,
  VoiceStatus,
  VoiceTTSPlayResult,
  VoiceTTSPreview
} from "./types";

export const bridgeApi = {
  getStatus: (): Promise<BridgeStatus> => invoke("get_bridge_status"),
  getModels: (): Promise<ModelsResponse> => invoke("get_models"),
  sendChatMessage: (params: {
    requestId: string;
    provider: ProviderId;
    model: string;
    message: string;
    sessionId: string | null;
    attachmentIds?: string[];
  }): Promise<void> =>
    invoke("send_chat_message", {
      requestId: params.requestId,
      provider: params.provider,
      model: params.model,
      message: params.message,
      sessionId: params.sessionId,
      attachmentIds: params.attachmentIds ?? []
    }),
  stopChatStream: (requestId?: string | null): Promise<boolean> =>
    invoke("stop_chat_stream", { requestId: requestId ?? null }),
  pickAndStageAttachments: (): Promise<AttachmentMeta[]> =>
    invoke("pick_and_stage_attachments"),
  stageDroppedAttachments: (paths: string[]): Promise<AttachmentMeta[]> =>
    invoke("stage_dropped_attachments", { paths }),
  stagePastedAttachment: (params: {
    filename: string;
    mimeType?: string | null;
    dataBase64: string;
  }): Promise<AttachmentMeta> =>
    invoke("stage_pasted_attachment", {
      filename: params.filename,
      mimeType: params.mimeType ?? null,
      dataBase64: params.dataBase64
    }),
  getAttachmentPreview: (attachmentId: string): Promise<AttachmentPreview> =>
    invoke("get_attachment_preview", { attachmentId }),
  removeAttachment: (attachmentId: string): Promise<{ removed: boolean }> =>
    invoke("remove_attachment", { attachmentId }),
  clearAttachments: (): Promise<{ cleared_count: number }> =>
    invoke("clear_attachments"),
  getMemoryProposals: (
    status = "pending"
  ): Promise<{ proposals: MemoryProposal[]; count: number }> =>
    invoke("get_memory_proposals", { status }),
  decideMemoryProposal: (params: {
    proposalId: string;
    decision: "approve" | "reject";
    decidedBy?: string;
    decisionNote?: string;
  }): Promise<Record<string, unknown>> =>
    invoke("decide_memory_proposal", {
      proposalId: params.proposalId,
      decision: params.decision,
      decidedBy: params.decidedBy ?? "operator",
      decisionNote: params.decisionNote ?? ""
    }),
  getActionApprovals: (
    status = "all"
  ): Promise<{ approvals: ActionApproval[]; count: number }> =>
    invoke("get_action_approvals", { status }),
  approveAndExecuteAction: (
    approvalId: string,
    approvedBy = "operator"
  ): Promise<Record<string, unknown>> =>
    invoke("approve_and_execute_action", { approvalId, approvedBy }),
  rejectAction: (
    approvalId: string,
    actorId = "operator"
  ): Promise<Record<string, unknown>> => invoke("reject_action", { approvalId, actorId }),
  cancelAction: (
    approvalId: string,
    actorId = "operator"
  ): Promise<Record<string, unknown>> => invoke("cancel_action", { approvalId, actorId }),
  getSafetyState: (): Promise<SafetyState> => invoke("get_safety_state"),
  updateSafetyState: (patch: {
    readOnlyMode?: boolean;
    actionsEnabled?: boolean;
    killSwitch?: boolean;
  }): Promise<SafetyState> =>
    invoke("update_safety_state", {
      readOnlyMode: patch.readOnlyMode ?? null,
      actionsEnabled: patch.actionsEnabled ?? null,
      killSwitch: patch.killSwitch ?? null
    }),
  restartBridge: (): Promise<void> => invoke("restart_bridge"),
  getVoiceStatus: (): Promise<VoiceStatus> => invoke("get_voice_status"),
  voiceSttStart: (): Promise<Record<string, unknown>> => invoke("voice_stt_start"),
  voiceSttStop: (): Promise<VoiceSTTResult> => invoke("voice_stt_stop"),
  voiceTtsPreview: (text: string): Promise<VoiceTTSPreview> =>
    invoke("voice_tts_preview", { text }),
  voiceTtsPlay: (previewId: string, consentGranted: boolean): Promise<VoiceTTSPlayResult> =>
    invoke("voice_tts_play", { previewId, consentGranted }),
  voiceTtsStop: (mute = false): Promise<Record<string, unknown>> =>
    invoke("voice_tts_stop", { mute }),
  updateVoiceSettings: (patch: {
    muted?: boolean;
    ttsConsent?: boolean;
  }): Promise<{ muted: boolean; tts_consent: boolean }> =>
    invoke("update_voice_settings", {
      muted: patch.muted ?? null,
      ttsConsent: patch.ttsConsent ?? null
    }),
  onChatEvent: (cb: (event: ChatStreamEvent) => void): Promise<UnlistenFn> =>
    listen<ChatStreamEvent>("chat-event", (ev) => cb(ev.payload)),
  onLifecycleEvent: (cb: (event: BridgeLifecycleEvent) => void): Promise<UnlistenFn> =>
    listen<BridgeLifecycleEvent>("bridge-lifecycle", (ev) => cb(ev.payload)),
  getSettings: (): Promise<SettingsResponse> => invoke("get_settings"),
  updateSettings: (patch: Partial<UserSettings>): Promise<SettingsResponse> =>
    invoke("update_settings", { patch }),
  getApiKeyStatus: (name: "gemini_api_key" | "temu_borg_api_key"): Promise<SecretStatus> =>
    invoke("get_api_key_status", { name }),
  setApiKey: (
    name: "gemini_api_key" | "temu_borg_api_key",
    value: string
  ): Promise<SecretStatus> => invoke("set_api_key", { name, value }),
  clearApiKey: (name: "gemini_api_key" | "temu_borg_api_key"): Promise<SecretStatus> =>
    invoke("clear_api_key", { name }),
  testGeminiConnection: (apiKey?: string): Promise<GeminiTestResult> =>
    invoke("test_gemini_connection", { apiKey: apiKey ?? null }),
  getHomelabAllowlist: (): Promise<HomelabAllowlistResponse> => invoke("get_homelab_allowlist"),
  saveHomelabAllowlist: (payload: {
    services: HomelabAllowlistResponse["services"];
    nodes: HomelabAllowlistResponse["nodes"];
  }): Promise<HomelabAllowlistResponse> => invoke("save_homelab_allowlist", { allowlist: payload }),
  getVoiceDevices: (): Promise<{
    devices: VoiceInputDevice[];
    selected: string | null;
    output_devices?: VoiceOutputDevice[];
    selected_output?: string | null;
  }> => invoke("get_voice_devices"),
  getKayockVoiceStatus: (): Promise<KayockVoiceStatus> => invoke("get_kayock_voice_status"),
  listKayockVoices: (): Promise<KayockVoicesResponse> => invoke("list_kayock_voices"),
  testKayockVoiceConnection: (params?: {
    mode?: KayockVoiceMode;
    baseUrl?: string;
  }): Promise<KayockVoiceStatus> =>
    invoke("test_kayock_voice_connection", {
      mode: params?.mode ?? null,
      baseUrl: params?.baseUrl ?? null
    }),
  kayockVoicePreviewSpeak: (params: {
    text: string;
    voice?: string | null;
    speed?: number | null;
    consentGranted?: boolean;
  }): Promise<VoiceTTSPreview | VoiceTTSPlayResult> =>
    invoke("kayock_voice_preview_speak", {
      text: params.text,
      voice: params.voice ?? null,
      speed: params.speed ?? null,
      consentGranted: params.consentGranted ?? null
    }),
  checkShortcutStatus: (): Promise<ShortcutStatus> => invoke("check_shortcut_status"),
  createDesktopShortcut: (params: {
    includeDesktop: boolean;
    overwrite: boolean;
  }): Promise<ShortcutCreateResult> =>
    invoke("create_desktop_shortcut", {
      includeDesktop: params.includeDesktop,
      overwrite: params.overwrite
    }),
  setLaunchOnStartup: (enabled: boolean): Promise<{ enabled: boolean; detail: string }> =>
    invoke("set_launch_on_startup", { enabled })
};
