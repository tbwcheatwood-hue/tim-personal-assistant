use crate::bridge::{BridgeManager, MAX_ATTACHMENT_BYTES};
use crate::hotkey::{
    apply_quick_summon_hotkey, focus_main_window, hide_quick_summon_window,
    toggle_quick_summon_window, HotkeyStatus,
};
use crate::secrets::{self, SecretStatus};
use crate::shortcuts::{self, ShortcutCreateResult, ShortcutStatus};
use crate::tray::AppRuntimeState;
use base64::Engine as _;
use reqwest::Method;
use serde_json::{json, Value};
use std::path::Path;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use tauri::{AppHandle, Emitter, State};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_notification::NotificationExt;

fn validate_safe_id(id: &str) -> Result<&str, String> {
    let trimmed = id.trim();
    if trimmed.is_empty()
        || trimmed.len() > 64
        || !trimmed
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
    {
        return Err("Invalid identifier format".to_string());
    }
    Ok(trimmed)
}

fn validate_bounded_text(
    text: &str,
    field: &str,
    min_len: usize,
    max_len: usize,
) -> Result<String, String> {
    if text.contains('\0') {
        return Err(format!("{field} contains prohibited null byte"));
    }
    let trimmed = text.trim();
    if trimmed.len() < min_len {
        return Err(format!("{field} must not be empty"));
    }
    if trimmed.len() > max_len {
        return Err(format!("{field} exceeds {max_len} bytes"));
    }
    Ok(trimmed.to_string())
}

fn validate_json_object_size(val: &Value, field: &str) -> Result<(), String> {
    if !val.is_object() {
        return Err(format!("{field} must be a JSON object"));
    }
    let serialized = serde_json::to_vec(val)
        .map_err(|e| format!("Failed serializing {field}: {e}"))?;
    if serialized.len() > 65_536 {
        return Err(format!("{field} exceeds 64 KiB size limit"));
    }
    Ok(())
}

fn encode_query_component(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for &b in raw.as_bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

#[tauri::command]
pub async fn get_bridge_status(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/status", None).await
}

#[tauri::command]
pub async fn get_models(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/models", None).await
}

#[tauri::command]
pub async fn send_chat_message(
    app: AppHandle,
    bridge: State<'_, Arc<BridgeManager>>,
    request_id: String,
    provider: String,
    model: String,
    message: String,
    session_id: Option<String>,
    attachment_ids: Option<Vec<String>>,
    routing_mode: Option<String>,
    vault_namespace: Option<String>,
) -> Result<(), String> {
    let safe_req = validate_safe_id(&request_id)?;
    let norm_provider = provider.trim().to_ascii_lowercase();
    if norm_provider != "gemini" && norm_provider != "lm-studio" && norm_provider != "temu-borg" {
        return Err("Unsupported provider".to_string());
    }
    let safe_model = validate_bounded_text(&model, "model", 1, 256)?;
    let mut safe_atts: Vec<String> = Vec::new();
    if let Some(ids) = attachment_ids {
        if ids.len() > 10 {
            return Err("Too many attachments (max 10 per message)".to_string());
        }
        for raw_id in ids {
            safe_atts.push(validate_safe_id(&raw_id)?.to_string());
        }
    }
    let min_msg_len = if safe_atts.is_empty() { 1 } else { 0 };
    let safe_message = validate_bounded_text(&message, "message", min_msg_len, 16_384)?;
    let safe_session = match session_id {
        Some(ref s) if !s.trim().is_empty() => Some(validate_safe_id(s)?.to_string()),
        _ => None,
    };
    let safe_routing = match routing_mode {
        Some(ref r) if !r.trim().is_empty() => {
            let norm = r.trim().to_ascii_lowercase();
            if norm != "manual" && norm != "auto_smart" && norm != "local_only_strict" {
                return Err("Invalid routing_mode".to_string());
            }
            Some(norm)
        }
        _ => None,
    };
    let safe_vault_ns = match vault_namespace {
        Some(ref ns) if !ns.trim().is_empty() => Some(validate_safe_id(ns)?.to_string()),
        _ => None,
    };
    let payload = json!({
        "request_id": safe_req,
        "provider": norm_provider,
        "model": safe_model,
        "message": safe_message,
        "session_id": safe_session,
        "attachment_ids": safe_atts,
        "routing_mode": safe_routing,
        "vault_namespace": safe_vault_ns,
    });
    bridge.stream_chat(&app, safe_req, payload).await
}

#[tauri::command]
pub async fn stop_chat_stream(
    bridge: State<'_, Arc<BridgeManager>>,
    request_id: Option<String>,
) -> Result<bool, String> {
    let safe_req = match request_id {
        Some(ref r) if !r.trim().is_empty() => Some(validate_safe_id(r)?.to_string()),
        _ => None,
    };
    Ok(bridge.stop_chat_stream(safe_req.as_deref()).await)
}

#[tauri::command]
pub async fn get_memory_proposals(
    bridge: State<'_, Arc<BridgeManager>>,
    status: Option<String>,
) -> Result<Value, String> {
    let filter = status.unwrap_or_else(|| "pending".to_string());
    let safe_filter = validate_safe_id(&filter)?;
    let path = format!("/api/memory/proposals?status={safe_filter}");
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn decide_memory_proposal(
    bridge: State<'_, Arc<BridgeManager>>,
    proposal_id: String,
    decision: String,
    decided_by: Option<String>,
    decision_note: Option<String>,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&proposal_id)?;
    let action = match decision.as_str() {
        "approve" => "approve",
        "reject" => "reject",
        _ => return Err("decision must be 'approve' or 'reject'".to_string()),
    };
    let safe_actor = validate_bounded_text(
        decided_by.as_deref().unwrap_or("operator"),
        "decided_by",
        1,
        64,
    )?;
    let safe_note = validate_bounded_text(
        decision_note.as_deref().unwrap_or(""),
        "decision_note",
        0,
        512,
    )?;
    let path = format!("/api/memory/proposals/{safe_id}/{action}");
    let body = json!({
        "decided_by": safe_actor,
        "decision_note": safe_note,
    });
    bridge.request_json(Method::POST, &path, Some(body)).await
}

#[tauri::command]
pub async fn get_action_approvals(
    bridge: State<'_, Arc<BridgeManager>>,
    status: Option<String>,
) -> Result<Value, String> {
    let filter = status.unwrap_or_else(|| "all".to_string());
    let safe_filter = validate_safe_id(&filter)?;
    let path = format!("/api/actions?status={safe_filter}");
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn approve_and_execute_action(
    bridge: State<'_, Arc<BridgeManager>>,
    approval_id: String,
    approved_by: Option<String>,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&approval_id)?;
    let safe_actor = validate_bounded_text(
        approved_by.as_deref().unwrap_or("operator"),
        "approved_by",
        1,
        64,
    )?;
    let path = format!("/api/actions/{safe_id}/approve-execute");
    let body = json!({
        "approved_by": safe_actor,
    });
    bridge
        .request_json_with_timeout(Method::POST, &path, Some(body), 70)
        .await
}

#[tauri::command]
pub async fn reject_action(
    bridge: State<'_, Arc<BridgeManager>>,
    approval_id: String,
    actor_id: Option<String>,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&approval_id)?;
    let safe_actor = validate_bounded_text(
        actor_id.as_deref().unwrap_or("operator"),
        "actor_id",
        1,
        64,
    )?;
    let path = format!("/api/actions/{safe_id}/reject");
    let body = json!({
        "actor_id": safe_actor,
    });
    bridge.request_json(Method::POST, &path, Some(body)).await
}

#[tauri::command]
pub async fn cancel_action(
    bridge: State<'_, Arc<BridgeManager>>,
    approval_id: String,
    actor_id: Option<String>,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&approval_id)?;
    let safe_actor = validate_bounded_text(
        actor_id.as_deref().unwrap_or("operator"),
        "actor_id",
        1,
        64,
    )?;
    let path = format!("/api/actions/{safe_id}/cancel");
    let body = json!({
        "actor_id": safe_actor,
    });
    bridge.request_json(Method::POST, &path, Some(body)).await
}

#[tauri::command]
pub async fn get_safety_state(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/safety", None).await
}

#[tauri::command]
pub async fn update_safety_state(
    bridge: State<'_, Arc<BridgeManager>>,
    read_only_mode: Option<bool>,
    actions_enabled: Option<bool>,
    kill_switch: Option<bool>,
) -> Result<Value, String> {
    let body = json!({
        "read_only_mode": read_only_mode,
        "actions_enabled": actions_enabled,
        "kill_switch": kill_switch,
        "actor": "operator",
    });
    bridge
        .request_json(Method::POST, "/api/safety", Some(body))
        .await
}

#[tauri::command]
pub async fn restart_bridge(bridge: State<'_, Arc<BridgeManager>>) -> Result<(), String> {
    bridge.manual_restart().await
}

#[tauri::command]
pub async fn get_voice_status(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/voice/status", None).await
}

#[tauri::command]
pub async fn voice_stt_start(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json(Method::POST, "/api/voice/stt/start", Some(json!({})))
        .await
}

#[tauri::command]
pub async fn voice_stt_stop(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json_with_timeout(Method::POST, "/api/voice/stt/stop", Some(json!({})), 70)
        .await
}

#[tauri::command]
pub async fn voice_tts_preview(
    bridge: State<'_, Arc<BridgeManager>>,
    text: String,
) -> Result<Value, String> {
    let safe_text = validate_bounded_text(&text, "text", 1, 1000)?;
    bridge
        .request_json(
            Method::POST,
            "/api/voice/tts/preview",
            Some(json!({ "text": safe_text })),
        )
        .await
}

#[tauri::command]
pub async fn voice_tts_play(
    bridge: State<'_, Arc<BridgeManager>>,
    preview_id: String,
    consent_granted: bool,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&preview_id)?;
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/voice/tts/play",
            Some(json!({ "preview_id": safe_id, "consent_granted": consent_granted })),
            70,
        )
        .await
}

#[tauri::command]
pub async fn voice_tts_stop(
    bridge: State<'_, Arc<BridgeManager>>,
    mute: Option<bool>,
) -> Result<Value, String> {
    bridge
        .request_json(
            Method::POST,
            "/api/voice/tts/stop",
            Some(json!({ "mute": mute.unwrap_or(false) })),
        )
        .await
}

#[tauri::command]
pub async fn update_voice_settings(
    bridge: State<'_, Arc<BridgeManager>>,
    muted: Option<bool>,
    tts_consent: Option<bool>,
) -> Result<Value, String> {
    let mut body = serde_json::Map::new();
    if let Some(m) = muted {
        body.insert("muted".to_string(), Value::Bool(m));
    }
    if let Some(c) = tts_consent {
        body.insert("tts_consent".to_string(), Value::Bool(c));
    }
    bridge
        .request_json(Method::POST, "/api/voice/settings", Some(Value::Object(body)))
        .await
}

#[tauri::command]
pub async fn get_settings(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/settings", None).await
}

#[tauri::command]
pub async fn update_settings(
    bridge: State<'_, Arc<BridgeManager>>,
    patch: Value,
) -> Result<Value, String> {
    validate_json_object_size(&patch, "settings patch")?;
    bridge
        .request_json(Method::POST, "/api/settings", Some(patch))
        .await
}

#[tauri::command]
pub async fn get_api_key_status(name: String) -> Result<SecretStatus, String> {
    secrets::get_secret_status(&name)
}

#[tauri::command]
pub async fn set_api_key(
    bridge: State<'_, Arc<BridgeManager>>,
    name: String,
    value: String,
) -> Result<SecretStatus, String> {
    let status = secrets::set_secret(&name, &value)?;
    let _ = bridge
        .request_json(
            Method::POST,
            "/api/settings/runtime-secret",
            Some(json!({ "name": status.name, "value": value.trim() })),
        )
        .await;
    Ok(status)
}

#[tauri::command]
pub async fn clear_api_key(
    bridge: State<'_, Arc<BridgeManager>>,
    name: String,
) -> Result<SecretStatus, String> {
    let status = secrets::clear_secret(&name)?;
    let _ = bridge
        .request_json(
            Method::POST,
            "/api/settings/runtime-secret",
            Some(json!({ "name": status.name, "value": Value::Null })),
        )
        .await;
    Ok(status)
}

#[tauri::command]
pub async fn test_gemini_connection(
    bridge: State<'_, Arc<BridgeManager>>,
    api_key: Option<String>,
) -> Result<Value, String> {
    let body = match api_key {
        Some(k) if !k.trim().is_empty() => {
            let safe_key = validate_bounded_text(&k, "api_key", 1, 512)?;
            json!({ "api_key": safe_key })
        }
        _ => json!({}),
    };
    bridge
        .request_json_with_timeout(Method::POST, "/api/settings/test-gemini", Some(body), 15)
        .await
}

#[tauri::command]
pub async fn get_homelab_allowlist(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json(Method::GET, "/api/settings/allowlist", None)
        .await
}

#[tauri::command]
pub async fn save_homelab_allowlist(
    bridge: State<'_, Arc<BridgeManager>>,
    allowlist: Value,
) -> Result<Value, String> {
    validate_json_object_size(&allowlist, "allowlist")?;
    bridge
        .request_json(Method::POST, "/api/settings/allowlist", Some(allowlist))
        .await
}

#[tauri::command]
pub async fn get_voice_devices(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json(Method::GET, "/api/voice/devices", None)
        .await
}

#[tauri::command]
pub async fn get_kayock_voice_status(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json(Method::GET, "/api/kayock-voice/status", None)
        .await
}

#[tauri::command]
pub async fn list_kayock_voices(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json(Method::GET, "/api/kayock-voice/voices", None)
        .await
}

#[tauri::command]
pub async fn test_kayock_voice_connection(
    bridge: State<'_, Arc<BridgeManager>>,
    mode: Option<String>,
    base_url: Option<String>,
) -> Result<Value, String> {
    let mut body = serde_json::Map::new();
    if let Some(m) = mode {
        let trimmed = m.trim().to_ascii_lowercase();
        if !trimmed.is_empty() {
            if trimmed != "openai_adapter" && trimmed != "native" {
                return Err("mode must be 'openai_adapter' or 'native'".to_string());
            }
            body.insert("mode".to_string(), Value::String(trimmed));
        }
    }
    if let Some(u) = base_url {
        let trimmed = u.trim();
        if !trimmed.is_empty() {
            let safe_url = validate_bounded_text(trimmed, "base_url", 1, 256)?;
            body.insert("base_url".to_string(), Value::String(safe_url));
        }
    }
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/kayock-voice/test",
            Some(Value::Object(body)),
            10,
        )
        .await
}

#[tauri::command]
pub async fn kayock_voice_preview_speak(
    bridge: State<'_, Arc<BridgeManager>>,
    text: String,
    voice: Option<String>,
    speed: Option<f64>,
    consent_granted: Option<bool>,
) -> Result<Value, String> {
    let safe_text = validate_bounded_text(&text, "text", 1, 1000)?;
    let mut body = serde_json::Map::new();
    body.insert("text".to_string(), Value::String(safe_text));
    if let Some(v) = voice {
        let trimmed = v.trim();
        if !trimmed.is_empty() {
            let safe_v = validate_bounded_text(trimmed, "voice", 1, 64)?;
            body.insert("voice".to_string(), Value::String(safe_v));
        }
    }
    if let Some(s) = speed {
        if !(0.5..=2.0).contains(&s) || !s.is_finite() {
            return Err("speed must be between 0.5 and 2.0".to_string());
        }
        body.insert("speed".to_string(), json!(s));
    }
    if let Some(c) = consent_granted {
        body.insert("consent_granted".to_string(), Value::Bool(c));
    }
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/kayock-voice/preview-speak",
            Some(Value::Object(body)),
            65,
        )
        .await
}

#[tauri::command]
pub async fn pick_and_stage_attachments(
    app: AppHandle,
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Vec<Value>, String> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog().file().pick_files(move |files| {
        let _ = tx.send(files);
    });
    let chosen = rx
        .await
        .map_err(|_| "File dialog closed unexpectedly".to_string())?;
    let Some(file_paths) = chosen else {
        return Ok(Vec::new());
    };
    let mut results = Vec::new();
    for fp in file_paths.into_iter().take(10) {
        let path = fp
            .into_path()
            .map_err(|_| "Unsupported non-filesystem file URI".to_string())?;
        let meta = tokio::fs::metadata(&path)
            .await
            .map_err(|e| format!("Failed inspecting file metadata: {e}"))?;
        if meta.len() > MAX_ATTACHMENT_BYTES as u64 {
            return Err(format!(
                "Selected file exceeds {} MiB limit",
                MAX_ATTACHMENT_BYTES / (1024 * 1024)
            ));
        }
        let filename = path
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| "attachment.bin".to_string());
        let bytes = tokio::fs::read(&path)
            .await
            .map_err(|e| format!("Failed reading selected file: {e}"))?;
        results.push(bridge.upload_attachment_bytes(&filename, None, bytes).await?);
    }
    Ok(results)
}

#[tauri::command]
pub async fn stage_dropped_attachments(
    bridge: State<'_, Arc<BridgeManager>>,
    paths: Vec<String>,
) -> Result<Vec<Value>, String> {
    if paths.len() > 10 {
        return Err("Cannot drop more than 10 files at once".to_string());
    }
    let mut results = Vec::new();
    for raw_path in paths {
        let trimmed = raw_path.trim();
        if trimmed.is_empty() {
            continue;
        }
        let allowed_path = bridge
            .take_allowed_dropped_path(Path::new(trimmed))
            .await
            .ok_or_else(|| {
                "Dropped path was not authorized by OS drag-and-drop event".to_string()
            })?;
        let meta = tokio::fs::metadata(&allowed_path)
            .await
            .map_err(|e| format!("Failed inspecting dropped file: {e}"))?;
        if !meta.is_file() {
            continue;
        }
        if meta.len() > MAX_ATTACHMENT_BYTES as u64 {
            return Err(format!(
                "Dropped file exceeds {} MiB limit",
                MAX_ATTACHMENT_BYTES / (1024 * 1024)
            ));
        }
        let filename = allowed_path
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| "attachment.bin".to_string());
        let bytes = tokio::fs::read(&allowed_path)
            .await
            .map_err(|e| format!("Failed reading dropped file: {e}"))?;
        results.push(bridge.upload_attachment_bytes(&filename, None, bytes).await?);
    }
    Ok(results)
}

#[tauri::command]
pub async fn stage_pasted_attachment(
    bridge: State<'_, Arc<BridgeManager>>,
    filename: String,
    mime_type: Option<String>,
    data_base64: String,
) -> Result<Value, String> {
    let safe_name = validate_bounded_text(&filename, "filename", 1, 160)?;
    let trimmed_b64 = data_base64.trim();
    if trimmed_b64.len() > 28 * 1024 * 1024 {
        return Err("Pasted attachment exceeds size limit".to_string());
    }
    let decoded = base64::engine::general_purpose::STANDARD
        .decode(trimmed_b64)
        .map_err(|e| format!("Invalid base64 pasted attachment: {e}"))?;
    bridge
        .upload_attachment_bytes(&safe_name, mime_type.as_deref(), decoded)
        .await
}

#[tauri::command]
pub async fn get_attachment_preview(
    bridge: State<'_, Arc<BridgeManager>>,
    attachment_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&attachment_id)?;
    let path = format!("/api/attachments/{safe_id}/preview");
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn remove_attachment(
    bridge: State<'_, Arc<BridgeManager>>,
    attachment_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&attachment_id)?;
    let path = format!("/api/attachments/{safe_id}");
    bridge.request_json(Method::DELETE, &path, None).await
}

#[tauri::command]
pub async fn clear_attachments(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge
        .request_json(Method::POST, "/api/attachments/clear", Some(json!({})))
        .await
}

#[tauri::command]
pub async fn check_shortcut_status() -> Result<ShortcutStatus, String> {
    shortcuts::check_shortcut_status()
}

#[tauri::command]
pub async fn create_desktop_shortcut(
    include_desktop: bool,
    overwrite: bool,
) -> Result<ShortcutCreateResult, String> {
    shortcuts::create_desktop_shortcut(include_desktop, overwrite)
}

#[tauri::command]
pub async fn set_launch_on_startup(enabled: bool) -> Result<Value, String> {
    shortcuts::set_launch_on_startup(enabled)
}

#[tauri::command]
pub async fn list_threads(
    bridge: State<'_, Arc<BridgeManager>>,
    query: Option<String>,
    limit: Option<u32>,
    pinned_only: Option<bool>,
) -> Result<Value, String> {
    let safe_q = match query {
        Some(ref q) if !q.trim().is_empty() => {
            validate_bounded_text(q, "query", 0, 256)?
        }
        _ => String::new(),
    };
    let bounded_limit = limit.unwrap_or(100).clamp(1, 200);
    let pinned_flag = if pinned_only.unwrap_or(false) { "1" } else { "0" };
    let path = format!(
        "/api/threads?q={}&limit={}&pinned_only={}",
        encode_query_component(&safe_q),
        bounded_limit,
        pinned_flag
    );
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn create_thread(
    bridge: State<'_, Arc<BridgeManager>>,
    title: Option<String>,
    provider: Option<String>,
    model: Option<String>,
) -> Result<Value, String> {
    let mut body = serde_json::Map::new();
    if let Some(t) = title {
        let safe_t = validate_bounded_text(&t, "title", 1, 120)?;
        body.insert("title".to_string(), Value::String(safe_t));
    }
    if let Some(p) = provider {
        let safe_p = validate_bounded_text(&p, "provider", 1, 32)?;
        body.insert("provider".to_string(), Value::String(safe_p));
    }
    if let Some(m) = model {
        let safe_m = validate_bounded_text(&m, "model", 0, 128)?;
        body.insert("model".to_string(), Value::String(safe_m));
    }
    bridge
        .request_json(Method::POST, "/api/threads", Some(Value::Object(body)))
        .await
}

#[tauri::command]
pub async fn get_thread(
    bridge: State<'_, Arc<BridgeManager>>,
    thread_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&thread_id)?;
    let path = format!("/api/threads/{safe_id}");
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn update_thread(
    bridge: State<'_, Arc<BridgeManager>>,
    thread_id: String,
    title: Option<String>,
    pinned: Option<bool>,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&thread_id)?;
    let mut body = serde_json::Map::new();
    if let Some(t) = title {
        let safe_t = validate_bounded_text(&t, "title", 1, 120)?;
        body.insert("title".to_string(), Value::String(safe_t));
    }
    if let Some(p) = pinned {
        body.insert("pinned".to_string(), Value::Bool(p));
    }
    let path = format!("/api/threads/{safe_id}");
    bridge
        .request_json(Method::PATCH, &path, Some(Value::Object(body)))
        .await
}

#[tauri::command]
pub async fn delete_thread(
    bridge: State<'_, Arc<BridgeManager>>,
    thread_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&thread_id)?;
    let path = format!("/api/threads/{safe_id}");
    bridge.request_json(Method::DELETE, &path, None).await
}

#[tauri::command]
pub async fn export_thread(
    bridge: State<'_, Arc<BridgeManager>>,
    thread_id: String,
    format: Option<String>,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&thread_id)?;
    let fmt = match format.as_deref().unwrap_or("markdown") {
        "json" => "json",
        _ => "markdown",
    };
    let path = format!("/api/threads/{safe_id}/export?format={fmt}");
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn get_calendar_overview(
    bridge: State<'_, Arc<BridgeManager>>,
    days: Option<u32>,
    status: Option<String>,
    priority: Option<String>,
    query: Option<String>,
) -> Result<Value, String> {
    let bounded_days = days.unwrap_or(14).clamp(1, 90);
    let safe_status = validate_safe_id(status.as_deref().unwrap_or("all"))?;
    let safe_priority = validate_safe_id(priority.as_deref().unwrap_or("all"))?;
    let safe_q = match query {
        Some(ref q) if !q.trim().is_empty() => validate_bounded_text(q, "query", 0, 128)?,
        _ => String::new(),
    };
    let path = format!(
        "/api/calendar/overview?days={bounded_days}&status={safe_status}&priority={safe_priority}&q={}",
        encode_query_component(&safe_q)
    );
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn get_homelab_overview(
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Value, String> {
    bridge
        .request_json_with_timeout(Method::GET, "/api/homelab/overview", None, 20)
        .await
}

#[tauri::command]
pub async fn get_memory_records(
    bridge: State<'_, Arc<BridgeManager>>,
    namespace: Option<String>,
    query: Option<String>,
    limit: Option<u32>,
) -> Result<Value, String> {
    let safe_ns = validate_safe_id(namespace.as_deref().unwrap_or("all"))?;
    let safe_q = match query {
        Some(ref q) if !q.trim().is_empty() => validate_bounded_text(q, "query", 0, 128)?,
        _ => String::new(),
    };
    let bounded_limit = limit.unwrap_or(100).clamp(1, 200);
    let path = format!(
        "/api/memory/records?namespace={safe_ns}&q={}&limit={bounded_limit}",
        encode_query_component(&safe_q)
    );
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn propose_memory(
    bridge: State<'_, Arc<BridgeManager>>,
    payload: Value,
) -> Result<Value, String> {
    validate_json_object_size(&payload, "memory proposal")?;
    bridge
        .request_json(Method::POST, "/api/memory/propose", Some(payload))
        .await
}

#[tauri::command]
pub async fn preview_action(
    bridge: State<'_, Arc<BridgeManager>>,
    payload: Value,
) -> Result<Value, String> {
    validate_json_object_size(&payload, "action preview")?;
    bridge
        .request_json(Method::POST, "/api/actions/preview", Some(payload))
        .await
}

#[tauri::command]
pub async fn get_global_hotkey_status(
    runtime: State<'_, Arc<AppRuntimeState>>,
) -> Result<HotkeyStatus, String> {
    let guard = runtime
        .hotkey_status
        .lock()
        .map_err(|_| "Hotkey state lock poisoned".to_string())?;
    Ok(guard.clone())
}

#[tauri::command]
pub async fn update_global_hotkey(
    app: AppHandle,
    runtime: State<'_, Arc<AppRuntimeState>>,
    hotkey: String,
) -> Result<HotkeyStatus, String> {
    Ok(apply_quick_summon_hotkey(
        &app,
        &runtime.current_hotkey,
        &runtime.hotkey_status,
        &hotkey,
    ))
}

#[tauri::command]
pub async fn set_minimize_to_tray(
    runtime: State<'_, Arc<AppRuntimeState>>,
    enabled: bool,
) -> Result<bool, String> {
    runtime.minimize_to_tray.store(enabled, Ordering::SeqCst);
    Ok(enabled)
}

#[tauri::command]
pub async fn toggle_quick_summon(app: AppHandle) -> Result<(), String> {
    toggle_quick_summon_window(&app);
    Ok(())
}

#[tauri::command]
pub async fn hide_quick_summon(app: AppHandle) -> Result<(), String> {
    hide_quick_summon_window(&app);
    Ok(())
}

#[tauri::command]
pub async fn expand_quick_summon_to_main(
    app: AppHandle,
    session_id: Option<String>,
    draft_text: Option<String>,
) -> Result<(), String> {
    let safe_sid = match session_id {
        Some(ref s) if !s.trim().is_empty() => Some(validate_safe_id(s)?.to_string()),
        _ => None,
    };
    let safe_draft = match draft_text {
        Some(ref d) if !d.trim().is_empty() => Some(validate_bounded_text(d, "draft_text", 0, 4096)?),
        _ => None,
    };
    hide_quick_summon_window(&app);
    focus_main_window(&app);
    let _ = app.emit(
        "quick-summon-expand",
        json!({
            "session_id": safe_sid,
            "draft_text": safe_draft,
        }),
    );
    Ok(())
}

#[tauri::command]
pub async fn send_desktop_notification(
    app: AppHandle,
    title: String,
    body: String,
) -> Result<bool, String> {
    let safe_title = validate_bounded_text(&title, "title", 1, 120)?;
    let safe_body = validate_bounded_text(&body, "body", 1, 300)?;
    match app
        .notification()
        .builder()
        .title(&safe_title)
        .body(&safe_body)
        .show()
    {
        Ok(()) => Ok(true),
        Err(err) => {
            eprintln!("Desktop notification suppressed/unavailable: {err}");
            Ok(false)
        }
    }
}

#[tauri::command]
pub async fn check_alerts(
    bridge: State<'_, Arc<BridgeManager>>,
    force: Option<bool>,
) -> Result<Value, String> {
    let f = if force.unwrap_or(false) { "1" } else { "0" };
    let path = format!("/api/alerts/check?force={f}");
    bridge
        .request_json_with_timeout(Method::GET, &path, None, 20)
        .await
}

#[tauri::command]
pub async fn get_daily_briefing(
    bridge: State<'_, Arc<BridgeManager>>,
    date: Option<String>,
) -> Result<Value, String> {
    let path = match date {
        Some(ref d) if !d.trim().is_empty() => {
            let safe_d = validate_safe_id(d)?;
            format!("/api/briefing?date={safe_d}")
        }
        _ => "/api/briefing".to_string(),
    };
    bridge
        .request_json_with_timeout(Method::GET, &path, None, 20)
        .await
}

// --- Phase 1: External MCP Client Hub ---

#[tauri::command]
pub async fn mcp_hub_list_servers(
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/mcp-hub/servers", None).await
}

#[tauri::command]
pub async fn mcp_hub_upsert_server(
    bridge: State<'_, Arc<BridgeManager>>,
    payload: Value,
) -> Result<Value, String> {
    validate_json_object_size(&payload, "mcp_server")?;
    bridge
        .request_json(Method::POST, "/api/mcp-hub/servers", Some(payload))
        .await
}

#[tauri::command]
pub async fn mcp_hub_delete_server(
    bridge: State<'_, Arc<BridgeManager>>,
    server_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&server_id)?;
    let path = format!("/api/mcp-hub/servers/{safe_id}");
    bridge.request_json(Method::DELETE, &path, None).await
}

#[tauri::command]
pub async fn mcp_hub_refresh_server(
    bridge: State<'_, Arc<BridgeManager>>,
    server_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&server_id)?;
    let path = format!("/api/mcp-hub/servers/{safe_id}/refresh");
    bridge
        .request_json_with_timeout(Method::POST, &path, Some(json!({})), 45)
        .await
}

#[tauri::command]
pub async fn mcp_hub_set_tool_policy(
    bridge: State<'_, Arc<BridgeManager>>,
    server_id: String,
    tool_name: String,
    enabled: bool,
    mode: String,
) -> Result<Value, String> {
    let safe_sid = validate_safe_id(&server_id)?;
    let safe_tool = validate_bounded_text(&tool_name, "tool_name", 1, 128)?;
    let norm_mode = mode.trim().to_ascii_lowercase();
    if norm_mode != "read_only" && norm_mode != "approval_gated" {
        return Err("mode must be 'read_only' or 'approval_gated'".to_string());
    }
    let path = format!(
        "/api/mcp-hub/servers/{safe_sid}/tools/{}",
        encode_query_component(&safe_tool)
    );
    bridge
        .request_json(
            Method::POST,
            &path,
            Some(json!({ "enabled": enabled, "mode": norm_mode })),
        )
        .await
}

#[tauri::command]
pub async fn mcp_hub_list_tasks(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/mcp-hub/tasks", None).await
}

#[tauri::command]
pub async fn mcp_hub_get_task(
    bridge: State<'_, Arc<BridgeManager>>,
    server_id: String,
    task_id: String,
) -> Result<Value, String> {
    let safe_sid = validate_safe_id(&server_id)?;
    let safe_tid = validate_safe_id(&task_id)?;
    let path = format!("/api/mcp-hub/tasks/{safe_sid}/{safe_tid}");
    bridge.request_json(Method::GET, &path, None).await
}

#[tauri::command]
pub async fn mcp_hub_update_task(
    bridge: State<'_, Arc<BridgeManager>>,
    server_id: String,
    task_id: String,
    payload: Value,
) -> Result<Value, String> {
    let safe_sid = validate_safe_id(&server_id)?;
    let safe_tid = validate_safe_id(&task_id)?;
    validate_json_object_size(&payload, "task_update")?;
    let path = format!("/api/mcp-hub/tasks/{safe_sid}/{safe_tid}/update");
    bridge.request_json(Method::POST, &path, Some(payload)).await
}

#[tauri::command]
pub async fn mcp_hub_cancel_task(
    bridge: State<'_, Arc<BridgeManager>>,
    server_id: String,
    task_id: String,
) -> Result<Value, String> {
    let safe_sid = validate_safe_id(&server_id)?;
    let safe_tid = validate_safe_id(&task_id)?;
    let path = format!("/api/mcp-hub/tasks/{safe_sid}/{safe_tid}/cancel");
    bridge
        .request_json(Method::POST, &path, Some(json!({})))
        .await
}

#[tauri::command]
pub async fn mcp_hub_list_elicitations(
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Value, String> {
    bridge
        .request_json(Method::GET, "/api/mcp-hub/elicitations", None)
        .await
}

#[tauri::command]
pub async fn mcp_hub_respond_elicitation(
    bridge: State<'_, Arc<BridgeManager>>,
    elicitation_id: String,
    action: String,
    content: Option<Value>,
    url_consent_granted: Option<bool>,
) -> Result<Value, String> {
    let safe_eid = validate_safe_id(&elicitation_id)?;
    let norm_act = action.trim().to_ascii_lowercase();
    if norm_act != "accept" && norm_act != "decline" && norm_act != "cancel" {
        return Err("action must be accept, decline, or cancel".to_string());
    }
    if let Some(ref c) = content {
        validate_json_object_size(c, "elicitation_content")?;
    }
    let path = format!("/api/mcp-hub/elicitations/{safe_eid}/respond");
    let body = json!({
        "action": norm_act,
        "content": content,
        "url_consent_granted": url_consent_granted.unwrap_or(false),
    });
    bridge.request_json(Method::POST, &path, Some(body)).await
}

// --- Phase 2: Local Knowledge Vault ---

#[tauri::command]
pub async fn pick_vault_folder(
    app: AppHandle,
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Option<String>, String> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog().file().pick_folder(move |folder| {
        let _ = tx.send(folder);
    });
    let chosen = rx
        .await
        .map_err(|_| "Folder picker closed unexpectedly".to_string())?;
    let Some(fp) = chosen else {
        return Ok(None);
    };
    let path = fp
        .into_path()
        .map_err(|_| "Unsupported non-filesystem folder URI".to_string())?;
    bridge.register_vault_folder_path(path.clone()).await;
    Ok(Some(path.to_string_lossy().into_owned()))
}

#[tauri::command]
pub async fn vault_list_folders(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/vault/folders", None).await
}

#[tauri::command]
pub async fn vault_add_folder(
    bridge: State<'_, Arc<BridgeManager>>,
    path: String,
    namespace: String,
) -> Result<Value, String> {
    let safe_path = validate_bounded_text(&path, "path", 1, 1024)?;
    let safe_ns = validate_safe_id(&namespace)?;
    let approved = bridge
        .take_allowed_vault_folder_path(Path::new(&safe_path))
        .await
        .ok_or_else(|| "Folder must be selected via Pick Folder first".to_string())?;
    let approved_str = approved.to_string_lossy().into_owned();
    bridge
        .request_json(
            Method::POST,
            "/api/vault/folders",
            Some(json!({ "path": approved_str, "namespace": safe_ns })),
        )
        .await
}

#[tauri::command]
pub async fn vault_remove_folder(
    bridge: State<'_, Arc<BridgeManager>>,
    folder_id: String,
) -> Result<Value, String> {
    let safe_id = validate_safe_id(&folder_id)?;
    let path = format!("/api/vault/folders/{safe_id}");
    bridge.request_json(Method::DELETE, &path, None).await
}

#[tauri::command]
pub async fn vault_index(
    bridge: State<'_, Arc<BridgeManager>>,
    folder_id: Option<String>,
) -> Result<Value, String> {
    let safe_fid = match folder_id {
        Some(ref fid) if !fid.trim().is_empty() => Some(validate_safe_id(fid)?.to_string()),
        _ => None,
    };
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/vault/index",
            Some(json!({ "folder_id": safe_fid })),
            120,
        )
        .await
}

#[tauri::command]
pub async fn vault_status(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/vault/status", None).await
}

#[tauri::command]
pub async fn vault_search(
    bridge: State<'_, Arc<BridgeManager>>,
    query: String,
    namespace: Option<String>,
    limit: Option<u32>,
) -> Result<Value, String> {
    let safe_q = validate_bounded_text(&query, "query", 1, 512)?;
    let safe_ns = match namespace {
        Some(ref ns) if !ns.trim().is_empty() => Some(validate_safe_id(ns)?.to_string()),
        _ => None,
    };
    let bounded_limit = limit.unwrap_or(8).clamp(1, 25);
    bridge
        .request_json(
            Method::POST,
            "/api/vault/search",
            Some(json!({
                "query": safe_q,
                "namespace": safe_ns,
                "limit": bounded_limit,
            })),
        )
        .await
}

// --- Phase 3: Usage Telemetry ---

#[tauri::command]
pub async fn get_usage_telemetry(
    bridge: State<'_, Arc<BridgeManager>>,
    days: Option<u32>,
) -> Result<Value, String> {
    let d = days.unwrap_or(30).clamp(1, 365);
    let path = format!("/api/telemetry/usage?days={d}");
    bridge.request_json(Method::GET, &path, None).await
}

// --- Phase 4: User-Initiated Screen Region & Clipboard Capture ---

#[tauri::command]
pub async fn capture_screen_region(
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Value, String> {
    let png_bytes =
        tokio::task::spawn_blocking(crate::capture::capture_screen_region_png)
            .await
            .map_err(|e| format!("Screen capture task aborted: {e}"))??;
    bridge
        .upload_attachment_bytes("screen_region.png", Some("image/png"), png_bytes)
        .await
}

#[tauri::command]
pub async fn capture_clipboard_context(
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Value, String> {
    let (filename, mime_type, bytes, text_preview) =
        tokio::task::spawn_blocking(crate::capture::read_clipboard_context)
            .await
            .map_err(|e| format!("Clipboard task aborted: {e}"))??;
    let mut uploaded = bridge
        .upload_attachment_bytes(&filename, Some(mime_type), bytes)
        .await?;
    if let Some(preview) = text_preview {
        if let Some(obj) = uploaded.as_object_mut() {
            obj.insert("text_preview".to_string(), Value::String(preview));
        }
    }
    Ok(uploaded)
}

#[tauri::command]
pub async fn get_snap_hotkey_status(
    runtime: State<'_, Arc<AppRuntimeState>>,
) -> Result<HotkeyStatus, String> {
    let guard = runtime
        .snap_hotkey_status
        .lock()
        .map_err(|_| "Snap hotkey lock poisoned".to_string())?;
    Ok(guard.clone())
}

#[tauri::command]
pub async fn update_snap_hotkey(
    app: AppHandle,
    runtime: State<'_, Arc<AppRuntimeState>>,
    hotkey: String,
) -> Result<HotkeyStatus, String> {
    Ok(apply_quick_summon_hotkey(
        &app,
        &runtime.current_snap_hotkey,
        &runtime.snap_hotkey_status,
        &hotkey,
    ))
}

// --- Phase 5: Email Triage (Read-Only + Test) ---

#[tauri::command]
pub async fn get_email_triage(
    bridge: State<'_, Arc<BridgeManager>>,
    limit: Option<u32>,
) -> Result<Value, String> {
    let bounded = limit.unwrap_or(10).clamp(1, 50);
    let path = format!("/api/email/triage?limit={bounded}");
    bridge
        .request_json_with_timeout(Method::GET, &path, None, 20)
        .await
}

#[tauri::command]
pub async fn test_email_connection(
    bridge: State<'_, Arc<BridgeManager>>,
) -> Result<Value, String> {
    bridge
        .request_json_with_timeout(Method::POST, "/api/email/test", Some(json!({})), 20)
        .await
}

// --- Phase 6: Encrypted Snapshots & Tailscale Peer Sync ---

#[tauri::command]
pub async fn pick_snapshot_save_path(app: AppHandle) -> Result<Option<String>, String> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog()
        .file()
        .add_filter("Tim Snapshot", &["timsnap"])
        .set_file_name("tim-assistant-backup.timsnap")
        .save_file(move |fp| {
            let _ = tx.send(fp);
        });
    let chosen = rx
        .await
        .map_err(|_| "Save dialog closed unexpectedly".to_string())?;
    let Some(fp) = chosen else {
        return Ok(None);
    };
    let path = fp
        .into_path()
        .map_err(|_| "Unsupported non-filesystem save URI".to_string())?;
    Ok(Some(path.to_string_lossy().into_owned()))
}

#[tauri::command]
pub async fn pick_snapshot_open_path(app: AppHandle) -> Result<Option<String>, String> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog()
        .file()
        .add_filter("Tim Snapshot", &["timsnap"])
        .pick_file(move |fp| {
            let _ = tx.send(fp);
        });
    let chosen = rx
        .await
        .map_err(|_| "Open dialog closed unexpectedly".to_string())?;
    let Some(fp) = chosen else {
        return Ok(None);
    };
    let path = fp
        .into_path()
        .map_err(|_| "Unsupported non-filesystem open URI".to_string())?;
    Ok(Some(path.to_string_lossy().into_owned()))
}

#[tauri::command]
pub async fn export_encrypted_snapshot(
    bridge: State<'_, Arc<BridgeManager>>,
    output_path: String,
    passphrase: String,
) -> Result<Value, String> {
    let safe_path = validate_bounded_text(&output_path, "output_path", 1, 1024)?;
    let safe_pass = validate_bounded_text(&passphrase, "passphrase", 8, 256)?;
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/sync/snapshot/export",
            Some(json!({ "output_path": safe_path, "passphrase": safe_pass })),
            120,
        )
        .await
}

#[tauri::command]
pub async fn restore_encrypted_snapshot(
    bridge: State<'_, Arc<BridgeManager>>,
    archive_path: String,
    passphrase: String,
) -> Result<Value, String> {
    let safe_path = validate_bounded_text(&archive_path, "archive_path", 1, 1024)?;
    let safe_pass = validate_bounded_text(&passphrase, "passphrase", 8, 256)?;
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/sync/snapshot/restore",
            Some(json!({ "archive_path": safe_path, "passphrase": safe_pass })),
            120,
        )
        .await
}

#[tauri::command]
pub async fn get_peer_sync_status(bridge: State<'_, Arc<BridgeManager>>) -> Result<Value, String> {
    bridge.request_json(Method::GET, "/api/sync/peer/status", None).await
}

#[tauri::command]
pub async fn peer_sync_push(
    bridge: State<'_, Arc<BridgeManager>>,
    passphrase: String,
    target_url: Option<String>,
) -> Result<Value, String> {
    let safe_pass = validate_bounded_text(&passphrase, "passphrase", 8, 256)?;
    let safe_url = match target_url {
        Some(ref u) if !u.trim().is_empty() => Some(validate_bounded_text(u, "target_url", 1, 256)?),
        _ => None,
    };
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/sync/peer/push",
            Some(json!({ "passphrase": safe_pass, "target_url": safe_url })),
            120,
        )
        .await
}

#[tauri::command]
pub async fn peer_sync_pull(
    bridge: State<'_, Arc<BridgeManager>>,
    passphrase: String,
    target_url: Option<String>,
) -> Result<Value, String> {
    let safe_pass = validate_bounded_text(&passphrase, "passphrase", 8, 256)?;
    let safe_url = match target_url {
        Some(ref u) if !u.trim().is_empty() => Some(validate_bounded_text(u, "target_url", 1, 256)?),
        _ => None,
    };
    bridge
        .request_json_with_timeout(
            Method::POST,
            "/api/sync/peer/pull",
            Some(json!({ "passphrase": safe_pass, "target_url": safe_url })),
            120,
        )
        .await
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_command_input_validation_bounds() {
        assert_eq!(validate_safe_id("req_123-abc").unwrap(), "req_123-abc");
        assert!(validate_safe_id("../etc").is_err());
        assert!(validate_safe_id("").is_err());
        assert!(validate_safe_id(&"a".repeat(65)).is_err());

        assert_eq!(
            validate_bounded_text("  hello ", "message", 1, 10).unwrap(),
            "hello"
        );
        assert!(validate_bounded_text("  ", "message", 1, 10).is_err());
        assert!(validate_bounded_text("abc\0def", "message", 1, 10).is_err());
        assert!(validate_bounded_text("123456", "message", 1, 5).is_err());

        assert!(validate_json_object_size(&json!({"a": 1}), "patch").is_ok());
        assert!(validate_json_object_size(&json!([1, 2]), "patch").is_err());
    }
}
