//! System tray icon + menu.
//!
//! Fleet-2 philosophy, kept on purpose: the tray does only tray-natural
//! things — show/hide the pill, re-park it, open the HUD, restart the engine,
//! quit. No settings duplication (that drifted in v1: two surfaces editing
//! the same fields with subtly different options). Left-click toggles pill
//! visibility; right-click opens the menu.

use tauri::{
    image::Image,
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager,
};

use crate::{supervisor::Supervisor, windows};

pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let show_item = MenuItem::with_id(app, "show", "Show / hide pill", true, None::<&str>)?;
    let park_item = MenuItem::with_id(app, "park", "Re-park to corner", true, None::<&str>)?;
    let hud_item = MenuItem::with_id(app, "hud", "Open HUD", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let restart_item = MenuItem::with_id(app, "restart_engine", "Restart engine", true, None::<&str>)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quit Earshot", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[&show_item, &park_item, &hud_item, &sep1, &restart_item, &sep2, &quit_item],
    )?;

    let icon: Image = app
        .default_window_icon()
        .cloned()
        .unwrap_or_else(|| Image::new(&[0u8; 4], 1, 1));

    TrayIconBuilder::with_id("main")
        .icon(icon)
        .tooltip("Earshot — say \"hey earshot\" or hold Ctrl+Alt+Space")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| {
            handle_menu_event(app, event.id.as_ref());
        })
        .on_tray_icon_event(|tray, event| {
            // Left-click = toggle pill visibility (menu stays on right-click).
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_pill(tray.app_handle());
            }
        })
        .build(app)?;

    Ok(())
}

fn handle_menu_event(app: &AppHandle, id: &str) {
    match id {
        "show" => toggle_pill(app),
        "park" => {
            if let Err(e) = windows::park_pill(app) {
                tracing::warn!("tray park failed: {e:#}");
            }
        }
        "hud" => windows::toggle_hud(app),
        "restart_engine" => {
            if let Some(sup) = app.try_state::<Supervisor>() {
                sup.request_restart();
            }
        }
        "quit" => app.exit(0),
        _ => {}
    }
}

fn toggle_pill(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(windows::PILL) {
        if w.is_visible().unwrap_or(false) {
            let _ = w.hide();
        } else {
            let _ = w.show();
        }
    }
}
