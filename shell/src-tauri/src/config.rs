//! Shell-side persistence: the pill's window position, keyed by a
//! monitor-layout fingerprint so a changed layout re-parks at the default
//! corner instead of restoring somewhere off-screen.
//!
//! File: `%LOCALAPPDATA%\Earshot\shell.json`. Deliberately separate from the
//! engine's config — this is presentation state, not settings; nothing here
//! is user-editable through a UI.

use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};

/// Debounce for position saves — `Moved` fires continuously during a drag.
const MOVE_SAVE_DEBOUNCE_MS: u64 = 500;

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct ShellConfig {
    /// Pill outer position, physical px.
    #[serde(default)]
    pub pill_pos: Option<(i32, i32)>,
    /// Monitor layout the position was saved under (see
    /// `windows::monitor_fingerprint`).
    #[serde(default)]
    pub monitor_fingerprint: Option<String>,
}

fn config_path() -> Option<PathBuf> {
    let base = std::env::var_os("LOCALAPPDATA")?;
    Some(PathBuf::from(base).join("Earshot").join("shell.json"))
}

impl ShellConfig {
    pub fn load() -> Self {
        let Some(path) = config_path() else {
            return Self::default();
        };
        match fs::read_to_string(&path) {
            Ok(s) => serde_json::from_str(&s).unwrap_or_else(|e| {
                tracing::warn!("unparseable {path:?} ({e}) — using defaults");
                Self::default()
            }),
            Err(_) => Self::default(), // first run
        }
    }

    pub fn save(&self) {
        let Some(path) = config_path() else {
            tracing::warn!("LOCALAPPDATA unset — pill position not persisted");
            return;
        };
        let write = || -> std::io::Result<()> {
            if let Some(dir) = path.parent() {
                fs::create_dir_all(dir)?;
            }
            fs::write(&path, serde_json::to_string_pretty(self).expect("config serializes"))
        };
        if let Err(e) = write() {
            tracing::warn!("could not save {path:?}: {e}");
        }
    }
}

pub struct ConfigState {
    inner: Mutex<ShellConfig>,
    /// Bumped on every move; the debounced saver only writes if it still
    /// holds the latest generation after the delay.
    move_gen: AtomicU64,
}

impl ConfigState {
    pub fn new(cfg: ShellConfig) -> Self {
        Self { inner: Mutex::new(cfg), move_gen: AtomicU64::new(0) }
    }

    pub fn save_now(&self) {
        self.inner.lock().expect("config lock poisoned").save();
    }
}

/// Record a pill `Moved` event: update in-memory state immediately, write to
/// disk after the drag settles. TODO(W2, pill polish): snap-to-edge within
/// 24px on drag-end lives with the drag handling, not here.
pub fn record_pill_moved(app: &AppHandle, pos: (i32, i32)) {
    let Some(state) = app.try_state::<ConfigState>() else {
        return; // Moved fired during setup, before state was managed
    };
    let fingerprint = crate::windows::monitor_fingerprint(app);
    let generation = {
        let mut cfg = state.inner.lock().expect("config lock poisoned");
        cfg.pill_pos = Some(pos);
        cfg.monitor_fingerprint = fingerprint;
        state.move_gen.fetch_add(1, Ordering::SeqCst) + 1
    };
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(Duration::from_millis(MOVE_SAVE_DEBOUNCE_MS)).await;
        if let Some(state) = app.try_state::<ConfigState>() {
            if state.move_gen.load(Ordering::SeqCst) == generation {
                state.save_now();
            }
        }
    });
}
