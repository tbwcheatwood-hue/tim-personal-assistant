export type ProviderId = "gemini" | "lm-studio" | "temu-borg";

export interface AdapterStatus {
  service_id: string;
  owner: string;
  permission_scope: string;
  indicator: "live" | "simulated" | "stale" | "unavailable";
  status: string;
  source: string;
  observed_at: string;
  latency_ms: number;
  last_error: string | null;
  loaded_models: string[];
  loaded_count: number;
  total_models: number;
}

export interface ToolPermission {
  tool: string;
  scope: string;
  enabled: boolean;
}

export interface AuditEvent {
  timestamp: string;
  event_type: string;
  outcome: string;
  actor: string;
  details: Record<string, unknown>;
}

export interface BridgeStatus {
  version: string;
  mode: string;
  read_only_mode: boolean;
  actions_enabled: boolean;
  kill_switch_active: boolean;
  observed_at: string;
  adapters: AdapterStatus[];
  tool_permissions: ToolPermission[];
  audit_events: AuditEvent[];
  pending_memory_count: number;
  pending_action_count: number;
}

export interface SafetyState {
  read_only_mode: boolean;
  actions_enabled: boolean;
  kill_switch: boolean;
}

export interface GeminiModelInfo {
  id: string;
  provider: "gemini";
  default: boolean;
  configured: boolean;
}

export interface LMStudioModelInfo {
  id: string;
  type?: string;
  arch?: string;
  quantization?: string;
  state?: string;
  loaded_context_length?: number | null;
}

export interface TemuBorgModelInfo {
  id: string;
  state?: string;
  owned_by?: string | null;
  tool_calling?: boolean | null;
}

export interface ModelsResponse {
  gemini: {
    configured: boolean;
    source: string;
    default_model: string;
    models: GeminiModelInfo[];
  };
  lm_studio: {
    status: string;
    error: string | null;
    loaded_models: LMStudioModelInfo[];
    available_models: LMStudioModelInfo[];
  };
  temu_borg?: {
    status: string;
    error: string | null;
    key_configured?: boolean;
    loaded_models: TemuBorgModelInfo[];
    available_models: TemuBorgModelInfo[];
  };
}

export interface MemoryProposal {
  proposal_id: string;
  namespace: string;
  operation: "create" | "update" | "delete";
  record_id: string | null;
  key: string;
  value: string | null;
  current_value: string | null;
  source: string;
  reason: string;
  status: string;
  proposed_at: string;
  decided_at: string | null;
  decided_by: string | null;
  decision_note: string | null;
}

export interface ActionApproval {
  approval_id: string;
  action_name: string;
  args_hash: string;
  args: Record<string, unknown>;
  actor_id: string;
  status: string;
  is_expired: boolean;
  created_at: string;
  expires_at: string;
  approved_by: string | null;
  approved_at: string | null;
  consumed_at: string | null;
}

export interface ChatToolTrace {
  call_id: string;
  name: string;
  arguments: Record<string, unknown>;
  result?: Record<string, unknown>;
  untrusted_data?: boolean;
  started_at_ms?: number;
  latency_ms?: number;
  adapter?: string;
  status_indicator?: "live" | "stale" | "simulated" | "unavailable";
  mcp_server_id?: string;
  mcp_task?: McpTaskRecord;
  mcp_elicitation?: McpElicitationRequest;
}

export type AttachmentStatus = "parsing" | "ready" | "truncated" | "unsupported" | "error";

export interface AttachmentMeta {
  id: string;
  filename: string;
  size_bytes: number;
  sha256: string;
  mime_type: string;
  category: "text" | "document" | "image" | "audio" | "archive" | "binary";
  status: AttachmentStatus;
  truncated: boolean;
  estimated_tokens: number;
  page_count?: number | null;
  width?: number | null;
  height?: number | null;
  warning?: string | null;
  error?: string | null;
  thumbnail_data_url?: string | null;
  created_at?: string;
}

export interface AttachmentPreview extends AttachmentMeta {
  text_preview: string;
  image_data_url: string | null;
}

export type RoutingMode = "manual" | "auto_smart" | "local_only_strict";

export interface TurnUsageStats {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  usage_estimated: boolean;
  tokens_per_sec: number;
  first_token_latency_ms: number;
  total_latency_ms: number;
  estimated_cost_usd: number;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  provider?: ProviderId;
  model?: string;
  routing_mode?: RoutingMode | string;
  routing_reason?: string;
  usage?: TurnUsageStats;
  tools: ChatToolTrace[];
  attachments?: AttachmentMeta[];
  warnings?: string[];
  error?: string;
  streaming?: boolean;
  stopped?: boolean;
}

export interface ChatStreamEvent {
  request_id: string;
  type:
    | "session"
    | "text_delta"
    | "tool_call"
    | "tool_result"
    | "approval_queued"
    | "warning"
    | "stopped"
    | "done"
    | "error";
  session_id?: string;
  provider?: ProviderId;
  model?: string;
  routing_mode?: RoutingMode | string;
  routing_reason?: string;
  usage?: TurnUsageStats;
  text?: string;
  warning?: string;
  call_id?: string;
  name?: string;
  arguments?: Record<string, unknown>;
  result?: Record<string, unknown>;
  untrusted_data?: boolean;
  kind?: "memory" | "action";
  id?: string;
  error?: string;
}

export interface BridgeLifecycleEvent {
  state: "connected" | "stale" | "disconnected" | "restarting";
  detail?: string | null;
  restarts: number;
}

export type KayockVoiceMode = "openai_adapter" | "native";

export interface KayockVoiceEntry {
  id: string;
  name: string;
  engine: string;
  category: "piper" | "special_rvc" | "profiles" | "kokoro";
  lang: string;
  is_rvc: boolean;
}

export interface KayockRvcDiagnostics {
  rvc_cuda_graph_disabled: boolean;
  rvc_memory_safe_dropin_path: string;
  rvc_memory_safe_dropin_exists: boolean;
  voice_config_path: string;
  voice_config_exists: boolean;
  special_voices_path: string;
  special_voices_exists: boolean;
  setting_enabled?: boolean;
}

export interface KayockVoiceStatus {
  service_id: string;
  status: string;
  mode: KayockVoiceMode | string;
  source: string;
  observed_at: string;
  latency_ms: number;
  simulated?: boolean;
  untrusted_data?: boolean;
  engines: {
    kokoro: boolean;
    piper: boolean;
    rvc: boolean;
  };
  kokoro_voice_count: number;
  profiles_count: number;
  special_voices_count: number;
  rvc_memory_safe?: KayockRvcDiagnostics;
  error: string | null;
}

export interface KayockVoicesResponse {
  service_id: string;
  status: string;
  mode: KayockVoiceMode | string;
  source: string;
  observed_at: string;
  latency_ms: number;
  simulated?: boolean;
  voices: KayockVoiceEntry[];
  categories: {
    piper: KayockVoiceEntry[];
    special_rvc: KayockVoiceEntry[];
    profiles: KayockVoiceEntry[];
    kokoro: KayockVoiceEntry[];
  };
  total_count: number;
  truncated: boolean;
  error: string | null;
}

export interface VoiceStatus {
  service_id: string;
  status: string;
  stt_engine?: string;
  tts_engine?: string;
  capture_backend?: string;
  playback_backend?: string;
  recording: boolean;
  muted: boolean;
  tts_consent: boolean;
}

export interface VoiceSTTResult {
  status: string;
  text: string;
  language?: string | null;
  duration?: number;
  speech_detected: boolean;
  simulated?: boolean;
  untrusted_data: boolean;
  error?: string | null;
}

export interface VoiceTTSPreview {
  preview_id: string;
  text: string;
  char_count: number;
  engine: string;
  status: string;
  playback_allowed: boolean;
  consent_required: boolean;
  simulated?: boolean;
}

export interface VoiceTTSPlayResult {
  preview_id?: string;
  played: boolean;
  status: string;
  engine?: string;
  voice?: string | null;
  error?: string | null;
}

export interface SecretStatus {
  name?: string;
  configured: boolean;
  source: string;
  masked_hint?: string | null;
}

export interface UserSettings {
  default_provider: ProviderId;
  default_gemini_model: string;
  lm_studio_base_url: string;
  temu_borg_base_url: string;
  disabled_adapters: string[];
  approval_ttl_seconds: number;
  audit_retention_days: number;
  audit_max_events: number;
  voice_input_device: string | null;
  whisper_model: string;
  stt_hotkey: string;
  tts_engine: "auto" | "kayock-voice" | "piper" | "spd-say";
  require_tts_preview: boolean;
  kayock_voice_enabled?: boolean;
  kayock_voice_mode?: KayockVoiceMode;
  kayock_voice_base_url?: string;
  kayock_voice_default_voice?: string;
  kayock_voice_speed?: number;
  kayock_voice_volume?: number;
  kayock_voice_output_device?: string | null;
  kayock_voice_auto_speak?: boolean;
  kayock_voice_rvc_memory_safe?: boolean;
  theme: "dark-high-contrast" | "dark-slate";
  font_scale: "normal" | "large";
  launch_on_startup: boolean;
  minimize_to_tray?: boolean;
  quick_summon_hotkey?: string;
  alerts_enabled?: boolean;
  alert_calendar_enabled?: boolean;
  alert_calendar_lead_minutes?: number;
  alert_cpu_temp_enabled?: boolean;
  alert_cpu_temp_c?: number;
  alert_gpu_temp_enabled?: boolean;
  alert_gpu_temp_c?: number;
  alert_disk_enabled?: boolean;
  alert_disk_percent?: number;
  alert_node_unreachable_enabled?: boolean;
  alert_cooldown_minutes?: number;
  alert_quiet_hours_enabled?: boolean;
  alert_quiet_start?: string;
  alert_quiet_end?: string;
  daily_briefing_enabled?: boolean;
  daily_briefing_time?: string;
  vault_embedding_model?: string;
  vault_chunk_size?: number;
  routing_mode?: RoutingMode;
  routing_fallback_chain?: ProviderId[];
  gemini_input_cost_per_1m?: number;
  gemini_output_cost_per_1m?: number;
  snap_to_chat_hotkey?: string;
  email_triage_enabled?: boolean;
  email_triage_provider?: "imap" | "gmail";
  email_imap_host?: string;
  email_imap_port?: number;
  email_imap_username?: string;
  email_imap_use_ssl?: boolean;
  email_gmail_address?: string;
  email_triage_max_fetch?: number;
  peer_sync_enabled?: boolean;
  peer_sync_bind_host?: string;
  peer_sync_port?: number;
  peer_sync_target_url?: string;
  peer_sync_node_name?: string;
  peer_sync_allowed_peers?: string[];
}

export interface SettingsResponse {
  settings: UserSettings;
  safety: SafetyState;
  secrets: {
    gemini: SecretStatus;
    temu_borg: SecretStatus;
  };
  available_adapters: string[];
}

export interface GeminiTestResult {
  ok: boolean;
  status: string;
  source?: string;
  latency_ms: number;
  model_count?: number;
  error: string | null;
}

export interface AllowlistServiceEntry {
  kind: "systemd" | "windows_service" | "http_loopback";
  unit_name?: string | null;
  health_url?: string | null;
  systemd_scope?: "user" | "system";
  allow_restart?: boolean;
}

export interface AllowlistNodeEntry {
  kind: "tailscale" | "http_health";
  tailscale_name?: string | null;
  health_url?: string | null;
}

export interface HomelabAllowlistResponse {
  path: string;
  services: Record<string, AllowlistServiceEntry>;
  nodes: Record<string, AllowlistNodeEntry>;
  maintenance_scripts_count: number;
}

export interface VoiceInputDevice {
  id: string;
  name: string;
  channels: number;
  is_default: boolean;
}

export type VoiceOutputDevice = VoiceInputDevice;

export interface ShortcutStatus {
  platform: string;
  app_menu_path: string;
  app_menu_exists: boolean;
  desktop_path?: string | null;
  desktop_exists: boolean;
  icon_path?: string | null;
}

export interface ShortcutCreateResult {
  created: boolean;
  needs_confirmation: boolean;
  existing_paths: string[];
  written_paths: string[];
  message: string;
}

export interface ChatThreadSummary {
  thread_id: string;
  title: string;
  pinned: boolean;
  provider: ProviderId | string;
  model: string;
  created_at: string;
  updated_at: string;
  last_message_preview: string;
  message_count: number;
  match_snippet?: string;
}

export interface ChatThreadDetail extends ChatThreadSummary {
  messages: Array<ChatMessage & { created_at?: string }>;
}

export interface ThreadExportResult {
  thread_id: string;
  format: "markdown" | "json";
  filename: string;
  content: string;
}

export interface CalendarEventItem {
  event_id: string;
  title: string;
  description?: string;
  location?: string;
  start_at: string;
  end_at: string;
  all_day?: boolean;
  source?: string;
}

export interface TaskItem {
  task_id: string;
  title: string;
  notes?: string;
  status: "open" | "in_progress" | "completed" | "cancelled";
  priority: "low" | "medium" | "high";
  due_at?: string | null;
  tags?: string[];
  updated_at?: string;
}

export interface CalendarOverviewResponse {
  status: string;
  observed_at: string;
  simulated?: boolean;
  days?: number;
  events: CalendarEventItem[];
  tasks: TaskItem[];
  counts: {
    open_tasks: number;
    completed_tasks: number;
    local_events: number;
    synced_events: number;
  };
  error: string | null;
}

export interface HomelabHostMetrics {
  status: string;
  source: string;
  observed_at: string;
  latency_ms: number;
  simulated?: boolean;
  platform?: string;
  cpu?: {
    percent: number;
    logical_cores?: number | null;
    physical_cores?: number | null;
    load_avg?: number[] | null;
  };
  memory?: {
    total_bytes: number;
    used_bytes: number;
    available_bytes: number;
    percent: number;
  };
  disk?: {
    mount: string;
    total_bytes: number;
    used_bytes: number;
    free_bytes: number;
    percent: number;
  };
  temperatures?: Array<{ sensor: string; current_c: number }>;
  gpu_status?: string;
  gpus?: Array<{
    name: string;
    utilization_percent?: number | null;
    memory_used_mib?: number | null;
    memory_total_mib?: number | null;
    temperature_c?: number | null;
  }>;
  error?: string | null;
}

export interface HomelabServiceStatus {
  service_name: string;
  kind?: string;
  status: string;
  source?: string;
  latency_ms?: number;
  allow_restart?: boolean;
  error?: string | null;
}

export interface HomelabNodeStatus {
  node_id: string;
  kind?: string;
  status: string;
  source?: string;
  latency_ms?: number;
  error?: string | null;
}

export interface HomelabScriptMeta {
  script_id: string;
  description?: string;
  timeout_seconds?: number;
  args?: string[];
}

export interface HomelabOverviewResponse {
  observed_at: string;
  read_only: boolean;
  homelab: {
    status: string;
    metrics: HomelabHostMetrics | null;
    services: HomelabServiceStatus[];
    nodes: HomelabNodeStatus[];
    maintenance_scripts: HomelabScriptMeta[];
    allowlist_error?: string | null;
  };
  temu_borg: {
    status: string;
    health: Record<string, unknown> | null;
    identity: Record<string, unknown> | null;
  };
}

export interface MemoryRecordItem {
  id: string;
  namespace: string;
  key: string;
  value: string;
  source: string;
  version: number;
  created_at: string;
  updated_at: string;
  untrusted_data?: boolean;
}

export interface MemoryRecordsResponse {
  namespaces: string[];
  count: number;
  records: MemoryRecordItem[];
}

export interface HotkeyStatus {
  hotkey: string;
  registered: boolean;
  wayland_warning: boolean;
  error: string | null;
}

export interface AlertItem {
  key: string;
  category: string;
  severity: "info" | "warning" | "critical";
  title: string;
  body: string;
}

export interface AlertsCheckResponse {
  observed_at: string;
  read_only: boolean;
  alerts_enabled: boolean;
  quiet_hours_active: boolean;
  active_alerts: AlertItem[];
  triggered: AlertItem[];
  briefing_due: boolean;
  briefing_date: string | null;
}

export interface DailyBriefingResponse {
  date: string;
  observed_at: string;
  read_only: boolean;
  calendar: {
    status: string;
    events: CalendarEventItem[];
    due_today_tasks: TaskItem[];
    overdue_tasks: TaskItem[];
    high_priority_tasks: TaskItem[];
    summary: {
      event_count: number;
      due_today_count: number;
      overdue_count: number;
      open_task_count: number;
    };
  };
  homelab: HomelabHostMetrics;
  temu_borg: Record<string, unknown>;
  email_triage?: EmailTriageResponse;
  summary: {
    event_count: number;
    due_today_count: number;
    overdue_count: number;
    open_task_count: number;
    homelab_status: string;
    temu_borg_status: string;
    email_unread_count?: number;
  };
  speech_text: string;
}

export interface McpDiscoveredTool {
  server_id: string;
  name: string;
  description: string;
  input_schema: Record<string, unknown>;
  enabled: boolean;
  effective_mode: "read_only" | "approval_gated";
  read_only_hint?: boolean | null;
  destructive_hint?: boolean | null;
}

export interface McpServerStatus {
  server_id: string;
  name: string;
  transport: "stdio" | "http";
  enabled: boolean;
  status: "live" | "unavailable" | "disabled";
  last_error?: string | null;
  command?: string;
  args?: string[];
  env_keys?: string[];
  url?: string;
  default_mode: "read_only" | "approval_gated";
  timeout_seconds: number;
  max_response_bytes: number;
  notes?: string;
  token_configured: boolean;
  protocol_version?: string | null;
  tasks_supported: boolean;
  elicitation_supported: boolean;
  tools: McpDiscoveredTool[];
}

export interface McpTaskRecord {
  task_id: string;
  server_id: string;
  tool_name: string;
  status: "working" | "input_required" | "completed" | "failed" | "cancelled";
  status_message?: string | null;
  created_at: string;
  last_updated_at: string;
  ttl_ms?: number | null;
  poll_interval_ms?: number | null;
  result?: Record<string, unknown> | null;
  error?: string | null;
}

export interface McpElicitationRequest {
  elicitation_id: string;
  server_id: string;
  task_id?: string | null;
  mode: "form" | "url";
  message: string;
  requested_schema?: {
    type: string;
    properties: Record<
      string,
      { type: string; title?: string; description?: string; enum?: string[]; default?: unknown }
    >;
    required?: string[];
  } | null;
  url?: string | null;
  status: "pending" | "accepted" | "declined" | "cancelled" | "expired";
  created_at: string;
  response_action?: "accept" | "decline" | "cancel" | null;
  url_consent_granted: boolean;
}

export interface VaultFolder {
  folder_id: string;
  path: string;
  namespace: string;
  enabled: boolean;
  created_at: string;
  last_indexed_at?: string | null;
  file_count: number;
  chunk_count: number;
}

export interface VaultStatus {
  running: boolean;
  folder_id: string | null;
  processed_files: number;
  total_files: number;
  skipped_unchanged: number;
  indexed_chunks: number;
  embeddings_status: string;
  last_error: string | null;
  last_completed_at: string | null;
  folder_count: number;
  file_count: number;
  chunk_count: number;
  embedded_chunk_count: number;
  namespaces: string[];
}

export interface VaultSearchHit {
  chunk_id: string;
  namespace: string;
  file_path: string;
  start_line: number;
  end_line: number;
  page_number?: number | null;
  excerpt: string;
  score: number;
  untrusted_data: boolean;
}

export interface VaultSearchResponse {
  query: string;
  namespace: string | null;
  retrieval_mode: "hybrid" | "fts5_only";
  embeddings_online: boolean;
  embeddings_note?: string | null;
  results: VaultSearchHit[];
  untrusted_data: boolean;
}

export interface UsageProviderSummary {
  provider: string;
  turns: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  avg_tokens_per_sec: number;
  avg_first_token_latency_ms: number;
  estimated_cost_usd: number;
}

export interface UsageLatencyPoint {
  turn_id: string;
  created_at: string;
  provider: string;
  model: string;
  routing_mode: string;
  routing_reason: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  tokens_per_sec: number;
  first_token_latency_ms: number;
  total_latency_ms: number;
  estimated_cost_usd: number;
  status: string;
}

export interface UsageTelemetryResponse {
  window_days: number;
  total_turns: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  avg_tokens_per_sec: number;
  avg_first_token_latency_ms: number;
  estimated_gemini_spend_usd: number;
  by_provider: UsageProviderSummary[];
  latency_trend: UsageLatencyPoint[];
}

export interface EmailTriageItem {
  id: string;
  thread_id: string;
  subject: string;
  from: string;
  date: string;
  snippet: string;
  urgency: "high" | "normal" | "low";
  untrusted_data: boolean;
}

export interface EmailTriageResponse {
  service_id: string;
  provider?: string;
  enabled: boolean;
  status: string;
  unread_count?: number;
  high_priority_count?: number;
  items?: EmailTriageItem[];
  messages?: EmailTriageItem[];
  error?: string | null;
  observed_at: string;
  untrusted_data: boolean;
}

export interface SnapshotExportResult {
  output_path: string;
  bridge_version: string;
  created_at: string;
  secrets_excluded: boolean;
  file_count: number;
  archive_bytes: number;
  archive_sha256: string;
}

export interface SnapshotRestoreResult {
  restored: boolean;
  restored_files: string[];
  file_count: number;
  secrets_excluded: boolean;
}

export interface PeerSyncStatus {
  enabled: boolean;
  node_name: string;
  bind_host: string;
  bind_port: number;
  bind_host_valid: boolean;
  target_url: string;
  allowed_peers?: string[];
  token_configured: boolean;
  passphrase_configured?: boolean;
  token_source: string;
  last_sync_at: string | null;
  last_sync_direction: string | null;
  last_error: string | null;
}
