export type ProviderId = "gemini" | "lm-studio";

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
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  provider?: ProviderId;
  model?: string;
  tools: ChatToolTrace[];
  error?: string;
  streaming?: boolean;
}

export interface ChatStreamEvent {
  request_id: string;
  type:
    | "session"
    | "text_delta"
    | "tool_call"
    | "tool_result"
    | "approval_queued"
    | "done"
    | "error";
  session_id?: string;
  text?: string;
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
