mod bridge;
mod capture;
mod commands;
mod hotkey;
mod secrets;
mod shortcuts;
mod tray;

use bridge::BridgeManager;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use tauri::{Emitter, Manager, RunEvent};
use tauri_plugin_global_shortcut::ShortcutState;
use tray::AppRuntimeState;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let manager = Arc::new(BridgeManager::new().expect("failed to initialize bridge manager"));
    let runtime_state = Arc::new(AppRuntimeState::default());

    let setup_mgr = Arc::clone(&manager);
    let drop_mgr = Arc::clone(&manager);
    let exit_mgr = Arc::clone(&manager);
    let setup_runtime = Arc::clone(&runtime_state);
    let close_runtime = Arc::clone(&runtime_state);

    let gs_runtime = Arc::clone(&runtime_state);
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            hotkey::focus_main_window(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(move |app, shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        if let Some(rt) = app.try_state::<Arc<AppRuntimeState>>() {
                            if hotkey::matches_registered_hotkey(&rt.current_snap_hotkey, shortcut) {
                                hotkey::trigger_snap_to_chat(app);
                                return;
                            }
                        } else if hotkey::matches_registered_hotkey(&gs_runtime.current_snap_hotkey, shortcut) {
                            hotkey::trigger_snap_to_chat(app);
                            return;
                        }
                        hotkey::toggle_quick_summon_window(app);
                    }
                })
                .build(),
        )
        .manage(manager)
        .manage(runtime_state)
        .on_window_event(move |window, event| {
            match event {
                tauri::WindowEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. }) => {
                    if window.label() == "main" {
                        let mgr = Arc::clone(&drop_mgr);
                        let dropped = paths.clone();
                        tauri::async_runtime::spawn(async move {
                            mgr.register_dropped_paths(dropped).await;
                        });
                    }
                }
                tauri::WindowEvent::CloseRequested { api, .. } => {
                    if window.label() == "quick-summon" {
                        api.prevent_close();
                        let _ = window.hide();
                    } else if window.label() == "main"
                        && close_runtime.minimize_to_tray.load(Ordering::Relaxed)
                        && !close_runtime.is_quitting.load(Ordering::Relaxed)
                    {
                        api.prevent_close();
                        let _ = window.hide();
                    }
                }
                _ => {}
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_bridge_status,
            commands::get_models,
            commands::send_chat_message,
            commands::stop_chat_stream,
            commands::pick_and_stage_attachments,
            commands::stage_dropped_attachments,
            commands::stage_pasted_attachment,
            commands::get_attachment_preview,
            commands::remove_attachment,
            commands::clear_attachments,
            commands::get_memory_proposals,
            commands::decide_memory_proposal,
            commands::get_action_approvals,
            commands::approve_and_execute_action,
            commands::reject_action,
            commands::cancel_action,
            commands::get_safety_state,
            commands::update_safety_state,
            commands::restart_bridge,
            commands::get_voice_status,
            commands::voice_stt_start,
            commands::voice_stt_stop,
            commands::voice_tts_preview,
            commands::voice_tts_play,
            commands::voice_tts_stop,
            commands::update_voice_settings,
            commands::get_settings,
            commands::update_settings,
            commands::get_api_key_status,
            commands::set_api_key,
            commands::clear_api_key,
            commands::test_gemini_connection,
            commands::get_homelab_allowlist,
            commands::save_homelab_allowlist,
            commands::get_voice_devices,
            commands::get_kayock_voice_status,
            commands::list_kayock_voices,
            commands::test_kayock_voice_connection,
            commands::kayock_voice_preview_speak,
            commands::check_shortcut_status,
            commands::create_desktop_shortcut,
            commands::set_launch_on_startup,
            commands::list_threads,
            commands::create_thread,
            commands::get_thread,
            commands::update_thread,
            commands::delete_thread,
            commands::export_thread,
            commands::get_calendar_overview,
            commands::get_homelab_overview,
            commands::get_memory_records,
            commands::propose_memory,
            commands::preview_action,
            commands::get_global_hotkey_status,
            commands::update_global_hotkey,
            commands::set_minimize_to_tray,
            commands::toggle_quick_summon,
            commands::hide_quick_summon,
            commands::expand_quick_summon_to_main,
            commands::send_desktop_notification,
            commands::check_alerts,
            commands::get_daily_briefing,
            commands::mcp_hub_list_servers,
            commands::mcp_hub_upsert_server,
            commands::mcp_hub_delete_server,
            commands::mcp_hub_refresh_server,
            commands::mcp_hub_set_tool_policy,
            commands::mcp_hub_list_tasks,
            commands::mcp_hub_get_task,
            commands::mcp_hub_update_task,
            commands::mcp_hub_cancel_task,
            commands::mcp_hub_list_elicitations,
            commands::mcp_hub_respond_elicitation,
            commands::pick_vault_folder,
            commands::vault_list_folders,
            commands::vault_add_folder,
            commands::vault_remove_folder,
            commands::vault_index,
            commands::vault_status,
            commands::vault_search,
            commands::get_usage_telemetry,
            commands::capture_screen_region,
            commands::capture_clipboard_context,
            commands::get_snap_hotkey_status,
            commands::update_snap_hotkey,
            commands::get_email_triage,
            commands::test_email_connection,
            commands::pick_snapshot_save_path,
            commands::pick_snapshot_open_path,
            commands::export_encrypted_snapshot,
            commands::restore_encrypted_snapshot,
            commands::get_peer_sync_status,
            commands::peer_sync_push,
            commands::peer_sync_pull,
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            let mgr = Arc::clone(&setup_mgr);
            let rt = Arc::clone(&setup_runtime);

            if let Err(err) = tray::setup_tray(app, Arc::clone(&mgr), Arc::clone(&rt)) {
                eprintln!("System tray setup warning: {err}");
            }

            let initial_hotkey = rt
                .current_hotkey
                .lock()
                .map(|g| g.clone())
                .unwrap_or_else(|_| "Alt+Space".to_string());
            let _ = hotkey::apply_quick_summon_hotkey(
                &handle,
                &rt.current_hotkey,
                &rt.hotkey_status,
                &initial_hotkey,
            );
            let initial_snap = rt
                .current_snap_hotkey
                .lock()
                .map(|g| g.clone())
                .unwrap_or_else(|_| "Alt+Shift+S".to_string());
            let _ = hotkey::apply_quick_summon_hotkey(
                &handle,
                &rt.current_snap_hotkey,
                &rt.snap_hotkey_status,
                &initial_snap,
            );

            tauri::async_runtime::spawn(async move {
                match mgr.start().await {
                    Ok(_) => {
                        let _ = handle.emit(
                            "bridge-lifecycle",
                            bridge::BridgeLifecycleEvent {
                                state: "connected".to_string(),
                                detail: None,
                                restarts: 0,
                            },
                        );
                    }
                    Err(err) => {
                        let _ = handle.emit(
                            "bridge-lifecycle",
                            bridge::BridgeLifecycleEvent {
                                state: "disconnected".to_string(),
                                detail: Some(err),
                                restarts: 0,
                            },
                        );
                    }
                }
                mgr.spawn_monitor(handle);
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Tauri application");

    app.run(move |_app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            tauri::async_runtime::block_on(exit_mgr.shutdown());
        }
    });
}
