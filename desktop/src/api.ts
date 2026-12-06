import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  ActionApproval,
  BridgeLifecycleEvent,
  BridgeStatus,
  ChatStreamEvent,
  MemoryProposal,
  ModelsResponse,
  ProviderId,
  SafetyState,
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
  }): Promise<void> =>
    invoke("send_chat_message", {
      requestId: params.requestId,
      provider: params.provider,
      model: params.model,
      message: params.message,
      sessionId: params.sessionId
    }),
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
    listen<BridgeLifecycleEvent>("bridge-lifecycle", (ev) => cb(ev.payload))
};
