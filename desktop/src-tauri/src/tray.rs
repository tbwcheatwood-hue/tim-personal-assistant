use crate::bridge::BridgeManager;
use crate::hotkey::{focus_main_window, toggle_quick_summon_window, HotkeyStatus};
use reqwest::Method;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{App, AppHandle, Emitter};

pub struct AppRuntimeState {
    pub minimize_to_tray: AtomicBool,
    pub is_quitting: AtomicBool,
    pub current_hotkey: Mutex<String>,
    pub hotkey_status: Mutex<HotkeyStatus>,
    pub current_snap_hotkey: Mutex<String>,
    pub snap_hotkey_status: Mutex<HotkeyStatus>,
}

impl Default for AppRuntimeState {
    fn default() -> Self {
        Self {
            minimize_to_tray: AtomicBool::new(false),
            is_quitting: AtomicBool::new(false),
            current_hotkey: Mutex::new("Alt+Space".to_string()),
            hotkey_status: Mutex::new(HotkeyStatus::default()),
            current_snap_hotkey: Mutex::new("Alt+Shift+S".to_string()),
            snap_hotkey_status: Mutex::new(HotkeyStatus {
                hotkey: "Alt+Shift+S".to_string(),
                ..HotkeyStatus::default()
            }),
        }
    }
}

async fn toggle_read_only(app: &AppHandle, bridge: &Arc<BridgeManager>) {
    if let Ok(cur) = bridge.request_json(Method::GET, "/api/safety", None).await {
        let current_ro = cur
            .get("read_only_mode")
            .and_then(|v| v.as_bool())
            .unwrap_or(true);
        let current_actions = cur
            .get("actions_enabled")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let next_ro = !current_ro;
        let body = json!({
            "read_only_mode": next_ro,
            "actions_enabled": if next_ro { false } else { current_actions },
            "actor": "tray",
        });
        if bridge
            .request_json(Method::POST, "/api/safety", Some(body))
            .await
            .is_ok()
        {
            let _ = app.emit("tray-state-changed", json!({ "kind": "safety" }));
        }
    }
}

async fn toggle_kill_switch(app: &AppHandle, bridge: &Arc<BridgeManager>) {
    if let Ok(cur) = bridge.request_json(Method::GET, "/api/safety", None).await {
        let current_ks = cur
            .get("kill_switch")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let body = json!({
            "kill_switch": !current_ks,
            "actor": "tray",
        });
        if bridge
            .request_json(Method::POST, "/api/safety", Some(body))
            .await
            .is_ok()
        {
            let _ = app.emit("tray-state-changed", json!({ "kind": "safety" }));
        }
    }
}

async fn toggle_mute_voice(app: &AppHandle, bridge: &Arc<BridgeManager>) {
    if let Ok(cur) = bridge
        .request_json(Method::GET, "/api/voice/status", None)
        .await
    {
        let current_muted = cur.get("muted").and_then(|v| v.as_bool()).unwrap_or(false);
        let body: Value = json!({ "muted": !current_muted });
        if bridge
            .request_json(Method::POST, "/api/voice/settings", Some(body))
            .await
            .is_ok()
        {
            let _ = app.emit("tray-state-changed", json!({ "kind": "voice" }));
        }
    }
}

pub fn setup_tray(
    app: &App,
    bridge: Arc<BridgeManager>,
    runtime: Arc<AppRuntimeState>,
) -> tauri::Result<()> {
    let open_item = MenuItem::with_id(app, "tray_open", "Open Assistant", true, None::<&str>)?;
    let summon_item =
        MenuItem::with_id(app, "tray_quick_summon", "Quick-Summon", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let read_only_item =
        MenuItem::with_id(app, "tray_read_only", "Read-Only Mode", true, None::<&str>)?;
    let mute_item =
        MenuItem::with_id(app, "tray_mute_voice", "Mute Voice", true, None::<&str>)?;
    let kill_item =
        MenuItem::with_id(app, "tray_kill_switch", "Kill-Switch", true, None::<&str>)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit_item = MenuItem::with_id(app, "tray_quit", "Quit", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[
            &open_item,
            &summon_item,
            &sep1,
            &read_only_item,
            &mute_item,
            &kill_item,
            &sep2,
            &quit_item,
        ],
    )?;

    let mut builder = TrayIconBuilder::with_id("tim-tray")
        .menu(&menu)
        .tooltip("Tim Personal Assistant")
        .show_menu_on_left_click(false);

    if let Ok(img) = tauri::image::Image::from_bytes(include_bytes!("../icons/32x32.png")) {
        builder = builder.icon(img);
    } else if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }

    let menu_bridge = Arc::clone(&bridge);
    let menu_runtime = Arc::clone(&runtime);
    builder
        .on_menu_event(move |app_handle, event| {
            let id = event.id().as_ref();
            match id {
                "tray_open" => focus_main_window(app_handle),
                "tray_quick_summon" => toggle_quick_summon_window(app_handle),
                "tray_read_only" => {
                    let h = app_handle.clone();
                    let b = Arc::clone(&menu_bridge);
                    tauri::async_runtime::spawn(async move {
                        toggle_read_only(&h, &b).await;
                    });
                }
                "tray_mute_voice" => {
                    let h = app_handle.clone();
                    let b = Arc::clone(&menu_bridge);
                    tauri::async_runtime::spawn(async move {
                        toggle_mute_voice(&h, &b).await;
                    });
                }
                "tray_kill_switch" => {
                    let h = app_handle.clone();
                    let b = Arc::clone(&menu_bridge);
                    tauri::async_runtime::spawn(async move {
                        toggle_kill_switch(&h, &b).await;
                    });
                }
                "tray_quit" => {
                    menu_runtime.is_quitting.store(true, Ordering::SeqCst);
                    let h = app_handle.clone();
                    let b = Arc::clone(&menu_bridge);
                    tauri::async_runtime::spawn(async move {
                        b.shutdown().await;
                        h.exit(0);
                    });
                }
                _ => {}
            }
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                focus_main_window(tray.app_handle());
            }
        })
        .build(app)?;

    Ok(())
}
