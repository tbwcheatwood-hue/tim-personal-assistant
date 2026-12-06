mod bridge;
mod commands;

use bridge::BridgeManager;
use std::sync::Arc;
use tauri::{Emitter, RunEvent};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let manager = Arc::new(BridgeManager::new().expect("failed to initialize bridge manager"));
    let setup_mgr = Arc::clone(&manager);
    let exit_mgr = Arc::clone(&manager);

    let app = tauri::Builder::default()
        .manage(manager)
        .invoke_handler(tauri::generate_handler![
            commands::get_bridge_status,
            commands::get_models,
            commands::send_chat_message,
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
