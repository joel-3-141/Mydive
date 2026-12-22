use tauri::{Manager, PhysicalPosition, PhysicalSize};

#[tauri::command]
fn quit_app(app: tauri::AppHandle) {
    app.exit(0);
}

#[tauri::command]
fn get_overlay_origin(app: tauri::AppHandle) -> (f64, f64) {
    if let Some(overlay) = app.get_webview_window("overlay") {
        let _ = overlay.set_ignore_cursor_events(true);
        if let (Ok(pos), Ok(scale)) = (overlay.inner_position(), overlay.scale_factor()) {
            return (pos.x as f64 / scale, pos.y as f64 / scale);
        }
    }
    (0.0, 0.0)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![quit_app, get_overlay_origin])
        .setup(|app| {
            if let Some(overlay) = app.get_webview_window("overlay") {
                let _ = overlay.set_focusable(false);
                let _ = overlay.set_fullscreen(false);
                let _ = overlay.unmaximize();
                if let Ok(Some(monitor)) = overlay.primary_monitor() {
                    let size = monitor.size();
                    let margin_x: u32 = 80;
                    let margin_y: u32 = 40;
                    let safe_w = size.width.saturating_sub(margin_x + 8);
                    let safe_h = size.height.saturating_sub(margin_y + 8);
                    let _ = overlay.set_resizable(true);
                    let _ = overlay.set_size(PhysicalSize::new(safe_w, safe_h));
                    let _ = overlay.set_position(PhysicalPosition::new(
                        margin_x as i32,
                        margin_y as i32,
                    ));
                    let _ = overlay.set_resizable(false);
                }
                // Apply click-through AFTER sizing so X11 keeps the empty input mask
                overlay.set_ignore_cursor_events(true)?;
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}