use crate::bridge::BridgeManager;
use crate::secrets::{self, SecretStatus};
use crate::shortcuts::{self, ShortcutCreateResult, ShortcutStatus};
use reqwest::Method;
use serde_json::{json, Value};
use std::sync::Arc;
use tauri::{AppHandle, State};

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
) -> Result<(), String> {
    let payload = json!({
        "provider": provider,
        "model": model,
        "message": message,
        "session_id": session_id,
    });
    bridge.stream_chat(&app, &request_id, payload).await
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
    let path = format!("/api/memory/proposals/{safe_id}/{action}");
    let body = json!({
        "decided_by": decided_by.unwrap_or_else(|| "operator".to_string()),
        "decision_note": decision_note.unwrap_or_default(),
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
    let path = format!("/api/actions/{safe_id}/approve-execute");
    let body = json!({
        "approved_by": approved_by.unwrap_or_else(|| "operator".to_string()),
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
    let path = format!("/api/actions/{safe_id}/reject");
    let body = json!({
        "actor_id": actor_id.unwrap_or_else(|| "operator".to_string()),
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
    let path = format!("/api/actions/{safe_id}/cancel");
    let body = json!({
        "actor_id": actor_id.unwrap_or_else(|| "operator".to_string()),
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
    bridge
        .request_json(
            Method::POST,
            "/api/voice/tts/preview",
            Some(json!({ "text": text })),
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
        Some(k) if !k.trim().is_empty() => json!({ "api_key": k.trim() }),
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
