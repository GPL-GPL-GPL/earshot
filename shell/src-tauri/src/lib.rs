//! Earshot v2 shell — thin wiring only. Business logic lives in the modules:
//!
//! - [`supervisor`] — spawns/attaches the Python engine, parses the stdout
//!   hello line, restart backoff, kills the child on exit.
//! - [`windows`]    — pill parking math, position restore, HUD toggle.
//! - [`tray`]       — tray icon + menu (tray-natural actions only).
//! - [`shortcuts`]  — global hotkeys (Ctrl+Alt layer), forwarded to the pill
//!   webview as DOM events (see shortcuts.rs for the contract).
//! - [`secrets`]    — keyring-backed secret storage (implemented, unused in W0).
//! - [`config`]     — pill window-position persistence w/ monitor fingerprint.
//!
//! ## Frontend coordination contract (do not break silently)
//!
//! The web assets are built by another agent; we coordinate via config only:
//! - `tauri.conf.json` `build.devUrl` = `http://localhost:5173/pill/` (the vite
//!   dev server, MPA with pages at `/pill/`, `/hud/`, `/onboarding/`). All
//!   three window urls are `../<page>/index.html` — Tauri resolves them with
//!   RFC 3986 join, so they hit `/​<page>/index.html` against the dev base
//!   (`/pill/`) AND against the prod base (`tauri://localhost/`, where `..`
//!   at root is a no-op). Same config works in both modes.
//! - `build.frontendDist` currently points at `placeholder-dist/` so
//!   `cargo check` works before the web bundle exists.
//!   **TODO(integrator): flip `frontendDist` to `"../dist"` once `shell/dist`
//!   is built**; the dist layout must contain `pill/index.html`,
//!   `hud/index.html`, `onboarding/index.html` (the web agent's vite MPA
//!   build with `root: 'src'` already produces exactly that).
//!
//! ## Engine info injection contract
//!
//! Once the engine's hello line is parsed (or attach mode resolves), every
//! webview gets, via `eval` (re-run on every page load):
//!
//! ```js
//! window.__EARSHOT__ = { host, port, token, attach };
//! window.dispatchEvent(new CustomEvent("earshot:engine", { detail: window.__EARSHOT__ }));
//! ```
//!
//! The web UI either reads `window.__EARSHOT__` at startup or listens for the
//! `earshot:engine` event (covers the race where the page loads before the
//! engine is up). If the engine dies, webviews get
//! `CustomEvent("earshot:engine-down", { detail: { parked, failures } })`.

mod config;
mod secrets;
mod shortcuts;
mod supervisor;
mod tray;
mod windows;

use tauri::{Manager, RunEvent, WindowEvent};
use tauri_plugin_autostart::MacosLauncher;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .init();

    let app = tauri::Builder::default()
        // single-instance MUST be the first registered plugin (its docs):
        // a second launch focuses/flashes the existing pill and exits.
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            tracing::info!("second instance launch — flashing pill");
            windows::flash_pill(app);
        }))
        // Autostart is WIRED but NOT registered/enabled in W0. Enabling
        // happens at onboarding finish (W4) via
        // `tauri_plugin_autostart::ManagerExt::autolaunch().enable()`.
        // `--autostart` is the login-launch marker (suppresses hello chime, W4).
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            Some(vec!["--autostart"]),
        ))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(shortcuts::handle)
                .build(),
        )
        .setup(|app| {
            let cfg = config::ShellConfig::load();
            windows::restore_or_park_pill(app.handle(), &cfg);
            app.manage(config::ConfigState::new(cfg));

            tray::build(app.handle())?;
            shortcuts::register_all(app.handle());

            let supervisor = supervisor::Supervisor::start(app.handle().clone());
            app.manage(supervisor);
            Ok(())
        })
        .on_page_load(|webview, payload| {
            // Re-inject engine info on every load so dev hot-reloads and
            // engine restarts both converge on a correct `__EARSHOT__`.
            if matches!(payload.event(), tauri::webview::PageLoadEvent::Finished) {
                supervisor::inject_engine_info_into(&webview);
            }
        })
        .on_window_event(handle_window_event)
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app, event| match event {
        // The tray owns the app lifetime: closing/destroying windows must not
        // exit. `code` is None when the exit request came from the last window
        // being destroyed; app.exit(0) (tray quit) carries Some(0).
        RunEvent::ExitRequested { code: None, api, .. } => {
            api.prevent_exit();
        }
        RunEvent::Exit => {
            if let Some(sup) = app.try_state::<supervisor::Supervisor>() {
                sup.shutdown_blocking();
            }
            if let Some(cfg) = app.try_state::<config::ConfigState>() {
                cfg.save_now();
            }
        }
        _ => {}
    });
}

fn handle_window_event(window: &tauri::Window, event: &WindowEvent) {
    match event {
        WindowEvent::Moved(pos) if window.label() == windows::PILL => {
            config::record_pill_moved(window.app_handle(), (pos.x, pos.y));
        }
        // HUD is created eagerly-hidden so opening is instant; onboarding is
        // reopenable from the tray later. Both hide instead of dying.
        WindowEvent::CloseRequested { api, .. } if window.label() != windows::PILL => {
            api.prevent_close();
            let _ = window.hide();
        }
        _ => {}
    }
}
