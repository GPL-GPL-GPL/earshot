//! Global hotkeys — all on the Ctrl+Alt layer (v1's Ctrl+Space collided with
//! VS Code IntelliSense/IME). Rebinding + registration-failure badges are W3
//! (Settings → Hotkeys); in W0 a registration failure only logs a warning.
//!
//! ## Forwarding contract (the "how do hotkeys reach the engine" decision)
//!
//! Engine-bound hotkeys are forwarded to the PILL webview as a DOM event, not
//! sent from Rust over a dedicated WS connection:
//!
//! ```js
//! window.dispatchEvent(new CustomEvent("earshot:hotkey", { detail: { action } }));
//! // action ∈ "ptt.start" | "ptt.stop" | "interrupt" | "mute.toggle"
//! ```
//!
//! The pill's WS client (owned by the web agent) maps actions to protocol
//! cmds: `ptt.start`/`ptt.stop`/`interrupt` 1:1, and `mute.toggle` →
//! `mute.set {muted: !lastKnownMuted}` — the webview tracks engine state from
//! `state` events, so IT resolves the toggle; the shell deliberately holds no
//! mute state to drift.
//!
//! Why this over a Rust WS client: the pill already owns a reconnecting,
//! token-authed socket; reusing it means zero extra deps (tungstenite),
//! sockets, or auth paths in Rust. Tradeoff (accepted for W0): if the pill
//! webview is dead, engine-bound hotkeys go nowhere. Ctrl+Alt+E (HUD toggle)
//! is shell-local and works regardless.

use tauri::{AppHandle, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutEvent, ShortcutState};

use crate::windows;

/// PTT hold: keydown → ptt.start, keyup → ptt.stop.
pub const HOTKEY_PTT: &str = "Ctrl+Alt+Space";
pub const HOTKEY_INTERRUPT: &str = "Ctrl+Alt+X";
pub const HOTKEY_HUD_TOGGLE: &str = "Ctrl+Alt+E";
pub const HOTKEY_MUTE_TOGGLE: &str = "Ctrl+Alt+M";

const ALL: [&str; 4] = [HOTKEY_PTT, HOTKEY_INTERRUPT, HOTKEY_HUD_TOGGLE, HOTKEY_MUTE_TOGGLE];

/// Plugin-level handler (wired in lib.rs via `Builder::with_handler`).
pub fn handle(app: &AppHandle, shortcut: &Shortcut, event: ShortcutEvent) {
    let pressed = matches!(event.state(), ShortcutState::Pressed);
    if is(shortcut, HOTKEY_PTT) {
        forward(app, if pressed { "ptt.start" } else { "ptt.stop" });
    } else if is(shortcut, HOTKEY_INTERRUPT) && pressed {
        forward(app, "interrupt");
    } else if is(shortcut, HOTKEY_MUTE_TOGGLE) && pressed {
        forward(app, "mute.toggle");
    } else if is(shortcut, HOTKEY_HUD_TOGGLE) && pressed {
        windows::toggle_hud(app);
    }
}

pub fn register_all(app: &AppHandle) {
    for spec in ALL {
        let shortcut: Shortcut = match spec.parse() {
            Ok(s) => s,
            Err(e) => {
                tracing::error!("hotkey {spec:?} does not parse: {e}");
                continue;
            }
        };
        if let Err(e) = app.global_shortcut().register(shortcut) {
            // Another app owns the combination. TODO(W3): surface as a toast
            // + persistent badge in Settings → Hotkeys instead of a log line.
            tracing::warn!("could not register global hotkey {spec}: {e}");
        }
    }
}

fn is(shortcut: &Shortcut, spec: &str) -> bool {
    spec.parse::<Shortcut>().map(|s| s == *shortcut).unwrap_or(false)
}

fn forward(app: &AppHandle, action: &str) {
    let Some(pill) = app.get_webview_window(windows::PILL) else {
        tracing::warn!("hotkey {action} dropped: pill window missing");
        return;
    };
    let detail = serde_json::json!({ "action": action });
    let script = format!(
        "window.dispatchEvent(new CustomEvent('earshot:hotkey', {{ detail: {detail} }}));"
    );
    if let Err(e) = pill.eval(&script) {
        tracing::warn!("hotkey {action} eval failed: {e}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_default_hotkeys_parse() {
        for spec in ALL {
            spec.parse::<Shortcut>()
                .unwrap_or_else(|e| panic!("hotkey {spec:?} must parse: {e}"));
        }
    }

    #[test]
    fn distinct_shortcuts() {
        let parsed: Vec<Shortcut> = ALL.iter().map(|s| s.parse().unwrap()).collect();
        for i in 0..parsed.len() {
            for j in (i + 1)..parsed.len() {
                assert_ne!(parsed[i], parsed[j], "{} vs {}", ALL[i], ALL[j]);
            }
        }
    }
}
