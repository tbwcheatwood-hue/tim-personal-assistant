import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  ActionApproval,
  AlertsCheckResponse,
  AttachmentMeta,
  AttachmentPreview,
  BridgeLifecycleEvent,
  BridgeStatus,
  CalendarOverviewResponse,
  ChatStreamEvent,
  ChatThreadDetail,
  ChatThreadSummary,
  DailyBriefingResponse,
  EmailTriageResponse,
  GeminiTestResult,
  HomelabAllowlistResponse,
  HomelabOverviewResponse,
  HotkeyStatus,
  KayockVoiceMode,
  KayockVoiceStatus,
  KayockVoicesResponse,
  McpElicitationRequest,
  McpServerStatus,
  McpTaskRecord,
  MemoryProposal,
  MemoryRecordsResponse,
  ModelsResponse,
  PeerSyncStatus,
  ProviderId,
  RoutingMode,
  SafetyState,
  SecretStatus,
  SettingsResponse,
  ShortcutCreateResult,
  ShortcutStatus,
  SnapshotExportResult,
  SnapshotRestoreResult,
  ThreadExportResult,
  UsageTelemetryResponse,
  UserSettings,
  VaultFolder,
  VaultSearchResponse,
  VaultStatus,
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
    routingMode?: RoutingMode | null;
    vaultNamespace?: string | null;
  }): Promise<void> =>
    invoke("send_chat_message", {
      requestId: params.requestId,
      provider: params.provider,
      model: params.model,
      message: params.message,
      sessionId: params.sessionId,
      attachmentIds: params.attachmentIds ?? [],
      routingMode: params.routingMode ?? null,
      vaultNamespace: params.vaultNamespace ?? null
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
  onTrayStateChanged: (cb: (payload: { kind?: string }) => void): Promise<UnlistenFn> =>
    listen<{ kind?: string }>("tray-state-changed", (ev) => cb(ev.payload)),
  onQuickSummonExpand: (
    cb: (payload: { session_id?: string | null; draft_text?: string | null }) => void
  ): Promise<UnlistenFn> =>
    listen<{ session_id?: string | null; draft_text?: string | null }>(
      "quick-summon-expand",
      (ev) => cb(ev.payload)
    ),
  onQuickSummonFocus: (cb: () => void): Promise<UnlistenFn> =>
    listen("quick-summon-focus", () => cb()),
  onSnapToChat: (cb: () => void): Promise<UnlistenFn> =>
    listen("snap-to-chat", () => cb()),
  getSettings: (): Promise<SettingsResponse> => invoke("get_settings"),
  updateSettings: (patch: Partial<UserSettings>): Promise<SettingsResponse> =>
    invoke("update_settings", { patch }),
  getApiKeyStatus: (name: string): Promise<SecretStatus> =>
    invoke("get_api_key_status", { name }),
  setApiKey: (name: string, value: string): Promise<SecretStatus> =>
    invoke("set_api_key", { name, value }),
  clearApiKey: (name: string): Promise<SecretStatus> => invoke("clear_api_key", { name }),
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
    invoke("set_launch_on_startup", { enabled }),

  // Phase 2: Persistent Threads
  listThreads: (params?: {
    query?: string;
    limit?: number;
    pinnedOnly?: boolean;
  }): Promise<{ threads: ChatThreadSummary[]; count: number; query: string }> =>
    invoke("list_threads", {
      query: params?.query ?? null,
      limit: params?.limit ?? null,
      pinnedOnly: params?.pinnedOnly ?? null
    }),
  createThread: (params?: {
    title?: string;
    provider?: ProviderId;
    model?: string;
  }): Promise<ChatThreadSummary> =>
    invoke("create_thread", {
      title: params?.title ?? null,
      provider: params?.provider ?? null,
      model: params?.model ?? null
    }),
  getThread: (threadId: string): Promise<ChatThreadDetail> => invoke("get_thread", { threadId }),
  updateThread: (params: {
    threadId: string;
    title?: string;
    pinned?: boolean;
  }): Promise<ChatThreadSummary> =>
    invoke("update_thread", {
      threadId: params.threadId,
      title: params.title ?? null,
      pinned: params.pinned ?? null
    }),
  deleteThread: (threadId: string): Promise<{ deleted: boolean; thread_id: string }> =>
    invoke("delete_thread", { threadId }),
  exportThread: (
    threadId: string,
    format: "markdown" | "json" = "markdown"
  ): Promise<ThreadExportResult> => invoke("export_thread", { threadId, format }),

  // Phase 3: Dedicated Views
  getCalendarOverview: (params?: {
    days?: number;
    status?: string;
    priority?: string;
    query?: string;
  }): Promise<CalendarOverviewResponse> =>
    invoke("get_calendar_overview", {
      days: params?.days ?? null,
      status: params?.status ?? null,
      priority: params?.priority ?? null,
      query: params?.query ?? null
    }),
  getHomelabOverview: (): Promise<HomelabOverviewResponse> => invoke("get_homelab_overview"),
  getMemoryRecords: (params?: {
    namespace?: string;
    query?: string;
    limit?: number;
  }): Promise<MemoryRecordsResponse> =>
    invoke("get_memory_records", {
      namespace: params?.namespace ?? null,
      query: params?.query ?? null,
      limit: params?.limit ?? null
    }),
  proposeMemory: (payload: {
    namespace: string;
    operation: "create" | "update" | "delete";
    key: string;
    value?: string | null;
    record_id?: string | null;
    reason?: string;
  }): Promise<Record<string, unknown>> => invoke("propose_memory", { payload }),
  previewAction: (payload: {
    action_name: string;
    args: Record<string, unknown>;
    actor_id?: string;
  }): Promise<Record<string, unknown>> => invoke("preview_action", { payload }),

  // Phase 4: Tray, Global Hotkey & Quick-Summon
  getGlobalHotkeyStatus: (): Promise<HotkeyStatus> => invoke("get_global_hotkey_status"),
  updateGlobalHotkey: (hotkey: string): Promise<HotkeyStatus> =>
    invoke("update_global_hotkey", { hotkey }),
  setMinimizeToTray: (enabled: boolean): Promise<boolean> =>
    invoke("set_minimize_to_tray", { enabled }),
  toggleQuickSummon: (): Promise<void> => invoke("toggle_quick_summon"),
  hideQuickSummon: (): Promise<void> => invoke("hide_quick_summon"),
  expandQuickSummonToMain: (params: {
    sessionId?: string | null;
    draftText?: string | null;
  }): Promise<void> =>
    invoke("expand_quick_summon_to_main", {
      sessionId: params.sessionId ?? null,
      draftText: params.draftText ?? null
    }),

  // Phase 5: Proactive Alerts & Daily Briefing
  sendDesktopNotification: (title: string, body: string): Promise<boolean> =>
    invoke("send_desktop_notification", { title, body }),
  checkAlerts: (force = false): Promise<AlertsCheckResponse> => invoke("check_alerts", { force }),
  getDailyBriefing: (date?: string): Promise<DailyBriefingResponse> =>
    invoke("get_daily_briefing", { date: date ?? null }),

  // Expansion Phase 1: External MCP Client Hub
  mcpHubListServers: (): Promise<{ servers: McpServerStatus[] }> => invoke("mcp_hub_list_servers"),
  mcpHubUpsertServer: (payload: Record<string, unknown>): Promise<{ server: McpServerStatus }> =>
    invoke("mcp_hub_upsert_server", { payload }),
  mcpHubDeleteServer: (serverId: string): Promise<{ removed: boolean; server_id: string }> =>
    invoke("mcp_hub_delete_server", { serverId }),
  mcpHubRefreshServer: (serverId: string): Promise<{ server: McpServerStatus }> =>
    invoke("mcp_hub_refresh_server", { serverId }),
  mcpHubSetToolPolicy: (params: {
    serverId: string;
    toolName: string;
    enabled: boolean;
    mode: "read_only" | "approval_gated";
  }): Promise<{ server: McpServerStatus }> => invoke("mcp_hub_set_tool_policy", params),
  mcpHubListTasks: (): Promise<{ tasks: McpTaskRecord[] }> => invoke("mcp_hub_list_tasks"),
  mcpHubGetTask: (serverId: string, taskId: string): Promise<{ task: McpTaskRecord }> =>
    invoke("mcp_hub_get_task", { serverId, taskId }),
  mcpHubUpdateTask: (params: {
    serverId: string;
    taskId: string;
    payload: Record<string, unknown>;
  }): Promise<{ task: McpTaskRecord }> => invoke("mcp_hub_update_task", params),
  mcpHubCancelTask: (serverId: string, taskId: string): Promise<{ task: McpTaskRecord }> =>
    invoke("mcp_hub_cancel_task", { serverId, taskId }),
  mcpHubListElicitations: (): Promise<{ elicitations: McpElicitationRequest[] }> =>
    invoke("mcp_hub_list_elicitations"),
  mcpHubRespondElicitation: (params: {
    elicitationId: string;
    action: "accept" | "decline" | "cancel";
    content?: Record<string, unknown> | null;
    urlConsentGranted?: boolean;
  }): Promise<{ elicitation: McpElicitationRequest }> =>
    invoke("mcp_hub_respond_elicitation", {
      elicitationId: params.elicitationId,
      action: params.action,
      content: params.content ?? null,
      urlConsentGranted: params.urlConsentGranted ?? false
    }),

  // Expansion Phase 2: Local Knowledge Vault
  pickVaultFolder: (): Promise<string | null> => invoke("pick_vault_folder"),
  vaultListFolders: (): Promise<{ folders: VaultFolder[]; status: VaultStatus }> =>
    invoke("vault_list_folders"),
  vaultAddFolder: (path: string, namespace: string): Promise<{ folder: VaultFolder; status: VaultStatus }> =>
    invoke("vault_add_folder", { path, namespace }),
  vaultRemoveFolder: (folderId: string): Promise<{ removed: boolean; status: VaultStatus }> =>
    invoke("vault_remove_folder", { folderId }),
  vaultIndex: (folderId?: string | null): Promise<{ status: VaultStatus }> =>
    invoke("vault_index", { folderId: folderId ?? null }),
  vaultStatus: (): Promise<VaultStatus> => invoke("vault_status"),
  vaultSearch: (params: {
    query: string;
    namespace?: string | null;
    limit?: number;
  }): Promise<VaultSearchResponse> =>
    invoke("vault_search", {
      query: params.query,
      namespace: params.namespace ?? null,
      limit: params.limit ?? 8
    }),

  // Expansion Phase 3: Usage Telemetry
  getUsageTelemetry: (days = 30): Promise<UsageTelemetryResponse> =>
    invoke("get_usage_telemetry", { days }),

  // Expansion Phase 4: User-Initiated Capture & Snap Hotkey
  captureScreenRegion: (): Promise<AttachmentMeta> => invoke("capture_screen_region"),
  captureClipboardContext: (): Promise<AttachmentMeta & { text_preview?: string }> =>
    invoke("capture_clipboard_context"),
  getSnapHotkeyStatus: (): Promise<HotkeyStatus> => invoke("get_snap_hotkey_status"),
  updateSnapHotkey: (hotkey: string): Promise<HotkeyStatus> =>
    invoke("update_snap_hotkey", { hotkey }),

  // Expansion Phase 5: Email Triage
  getEmailTriage: (limit = 10): Promise<EmailTriageResponse> =>
    invoke("get_email_triage", { limit }),
  testEmailConnection: (): Promise<Record<string, unknown>> => invoke("test_email_connection"),

  // Expansion Phase 6: Encrypted Snapshots & Peer Sync
  pickSnapshotSavePath: (): Promise<string | null> => invoke("pick_snapshot_save_path"),
  pickSnapshotOpenPath: (): Promise<string | null> => invoke("pick_snapshot_open_path"),
  exportEncryptedSnapshot: (outputPath: string, passphrase: string): Promise<SnapshotExportResult> =>
    invoke("export_encrypted_snapshot", { outputPath, passphrase }),
  restoreEncryptedSnapshot: (
    archivePath: string,
    passphrase: string
  ): Promise<SnapshotRestoreResult> =>
    invoke("restore_encrypted_snapshot", { archivePath, passphrase }),
  getPeerSyncStatus: (): Promise<PeerSyncStatus> => invoke("get_peer_sync_status"),
  peerSyncPush: (passphrase: string, targetUrl?: string | null): Promise<Record<string, unknown>> =>
    invoke("peer_sync_push", { passphrase, targetUrl: targetUrl ?? null }),
  peerSyncPull: (passphrase: string, targetUrl?: string | null): Promise<Record<string, unknown>> =>
    invoke("peer_sync_pull", { passphrase, targetUrl: targetUrl ?? null })
};
