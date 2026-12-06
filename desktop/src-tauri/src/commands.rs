use crate::bridge::{BridgeManager, MAX_ATTACHMENT_BYTES};
use crate::secrets::{self, SecretStatus};
use crate::shortcuts::{self, ShortcutCreateResult, ShortcutStatus};
use base64::Engine as _;
use reqwest::Method;
use serde_json::{json, Value};
use std::path::Path;
use std::sync::Arc;
use tauri::{AppHandle, State};
use tauri_plugin_dialog::DialogExt;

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
) -> Result<(), String> {
    let safe_req = validate_safe_id(&request_id)?;
    let norm_provider = provider.trim().to_ascii_lowercase();
    if norm_provider != "gemini" && norm_provider != "lm-studio" {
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
    let payload = json!({
        "request_id": safe_req,
        "provider": norm_provider,
        "model": safe_model,
        "message": safe_message,
        "session_id": safe_session,
        "attachment_ids": safe_atts,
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
