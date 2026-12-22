use tauri::{Manager, PhysicalPosition, PhysicalSize};

#[tauri::command]
fn quit_app(app: tauri::AppHandle) {
    app.exit(0);
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![quit_app])
        .setup(|app| {
            if let Some(overlay) = app.get_webview_window("overlay") {
                overlay.set_ignore_cursor_events(true)?;
                if let Ok(Some(monitor)) = overlay.primary_monitor() {
                    let size = monitor.size();
                    let safe_w = size.width.saturating_sub(2);
                    let safe_h = size.height.saturating_sub(2);
                    let _ = overlay.set_resizable(true);
                    let _ = overlay.set_size(PhysicalSize::new(safe_w, safe_h));
                    let _ = overlay.set_position(PhysicalPosition::new(1, 1));
                }
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
