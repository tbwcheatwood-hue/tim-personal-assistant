use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HotkeyStatus {
    pub hotkey: String,
    pub registered: bool,
    pub wayland_warning: bool,
    pub error: Option<String>,
}

impl Default for HotkeyStatus {
    fn default() -> Self {
        Self {
            hotkey: "Alt+Space".to_string(),
            registered: false,
            wayland_warning: is_wayland_session(),
            error: None,
        }
    }
}

pub fn is_wayland_session() -> bool {
    let xdg = std::env::var("XDG_SESSION_TYPE").unwrap_or_default();
    if xdg.eq_ignore_ascii_case("wayland") {
        return true;
    }
    std::env::var_os("WAYLAND_DISPLAY").is_some()
}

pub fn focus_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

pub fn toggle_quick_summon_window(app: &AppHandle) {
    let Some(win) = app.get_webview_window("quick-summon") else {
        focus_main_window(app);
        return;
    };
    let visible = win.is_visible().unwrap_or(false);
    if visible {
        let _ = win.hide();
    } else {
        let _ = win.center();
        let _ = win.show();
        let _ = win.set_focus();
        let _ = app.emit("quick-summon-focus", serde_json::json!({}));
    }
}

pub fn hide_quick_summon_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("quick-summon") {
        let _ = win.hide();
    }
}

pub fn trigger_snap_to_chat(app: &AppHandle) {
    focus_main_window(app);
    let _ = app.emit("snap-to-chat", serde_json::json!({}));
}

pub fn matches_registered_hotkey(slot: &Mutex<String>, triggered: &Shortcut) -> bool {
    if let Ok(guard) = slot.lock() {
        if let Ok(parsed) = guard.parse::<Shortcut>() {
            return parsed.id() == triggered.id();
        }
    }
    false
}

pub fn apply_quick_summon_hotkey(
    app: &AppHandle,
    current_hotkey: &Mutex<String>,
    status_slot: &Mutex<HotkeyStatus>,
    raw_hotkey: &str,
) -> HotkeyStatus {
    let trimmed = raw_hotkey.trim();
    let wayland = is_wayland_session();
    if trimmed.is_empty() || trimmed.len() > 32 {
        let st = HotkeyStatus {
            hotkey: trimmed.to_string(),
            registered: false,
            wayland_warning: wayland,
            error: Some("Global hotkey must be 1..32 characters".to_string()),
        };
        if let Ok(mut guard) = status_slot.lock() {
            *guard = st.clone();
        }
        return st;
    }

    let parsed: Shortcut = match trimmed.parse() {
        Ok(s) => s,
        Err(err) => {
            let st = HotkeyStatus {
                hotkey: trimmed.to_string(),
                registered: false,
                wayland_warning: wayland,
                error: Some(format!("Invalid shortcut syntax: {err}")),
            };
            if let Ok(mut guard) = status_slot.lock() {
                *guard = st.clone();
            }
            return st;
        }
    };

    let gs = app.global_shortcut();
    if let Ok(prev_str) = current_hotkey.lock().map(|g| g.clone()) {
        if let Ok(prev_shortcut) = prev_str.parse::<Shortcut>() {
            let _ = gs.unregister(prev_shortcut);
        }
    }

    let st = match gs.register(parsed) {
        Ok(()) => {
            if let Ok(mut cur) = current_hotkey.lock() {
                *cur = trimmed.to_string();
            }
            HotkeyStatus {
                hotkey: trimmed.to_string(),
                registered: true,
                wayland_warning: wayland,
                error: None,
            }
        }
        Err(err) => {
            let suffix = if wayland {
                " (Wayland sessions may restrict global hotkeys; configure a desktop compositor shortcut or use the tray menu.)"
            } else {
                ""
            };
            HotkeyStatus {
                hotkey: trimmed.to_string(),
                registered: false,
                wayland_warning: wayland,
                error: Some(format!("Failed registering global hotkey {trimmed}: {err}{suffix}")),
            }
        }
    };

    if let Ok(mut guard) = status_slot.lock() {
        *guard = st.clone();
    }
    st
}
