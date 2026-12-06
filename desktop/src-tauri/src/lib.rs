mod bridge;
mod commands;
mod secrets;
mod shortcuts;

use bridge::BridgeManager;
use std::sync::Arc;
use tauri::{Emitter, RunEvent};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let manager = Arc::new(BridgeManager::new().expect("failed to initialize bridge manager"));
    let setup_mgr = Arc::clone(&manager);
    let drop_mgr = Arc::clone(&manager);
    let exit_mgr = Arc::clone(&manager);

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(manager)
        .on_window_event(move |_window, event| {
            if let tauri::WindowEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. }) = event {
                let mgr = Arc::clone(&drop_mgr);
                let dropped = paths.clone();
                tauri::async_runtime::spawn(async move {
                    mgr.register_dropped_paths(dropped).await;
                });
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
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            let mgr = Arc::clone(&setup_mgr);
            tauri::async_runtime::spawn(async move {
                if let Err(err) = mgr.start().await {
                    let _ = handle.emit(
                        "bridge-lifecycle",
                        bridge::BridgeLifecycleEvent {
                            state: "disconnected".to_string(),
                            detail: Some(err),
                            restarts: 0,
                        },
                    );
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
