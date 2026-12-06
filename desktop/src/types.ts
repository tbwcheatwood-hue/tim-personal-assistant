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

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  provider?: ProviderId;
  model?: string;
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
