//! Secure secret storage backed by the OS credential store (Windows
//! Credential Manager — DPAPI-encrypted at rest, scoped to the current user).
//! Ported from v1 `variant-b-tauri/src-tauri/src/secrets.rs`.
//!
//! Implemented but UNUSED in W0 (kept compiled + unit-testable so W1/W2 wire
//! it without churn): the supervisor will read these at spawn time and inject
//! them as env vars (`PICOVOICE_ACCESS_KEY` for wake in W1,
//! `ELEVENLABS_API_KEY` for the presence tier in W2) — keys never touch disk
//! plaintext and never cross the WebSocket.

#![allow(dead_code)]

use anyhow::Result;
use keyring::Entry;

/// Service name in the OS credential store. All earshot2 secrets live in this
/// namespace (visible as "earshot2" in Windows Credential Manager) so they
/// can be found — and wiped — together.
const SERVICE: &str = "earshot2";

/// ElevenLabs API key (optional — presence-tier TTS, W2).
pub const ELEVENLABS_API_KEY: &str = "elevenlabs_api_key";
/// Picovoice AccessKey (required for Porcupine wake word, W1).
pub const PICOVOICE_ACCESS_KEY: &str = "picovoice_access_key";

fn entry(account: &str) -> Result<Entry> {
    Entry::new(SERVICE, account).map_err(Into::into)
}

/// Read a secret. `Ok(None)` if no entry exists; `Err` only when the
/// credential store itself faults.
pub fn get(account: &str) -> Result<Option<String>> {
    match entry(account)?.get_password() {
        Ok(s) => Ok(Some(s)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(e.into()),
    }
}

/// Write (or overwrite) a secret.
pub fn set(account: &str, value: &str) -> Result<()> {
    entry(account)?.set_password(value)?;
    Ok(())
}

/// Delete a secret. `Ok(())` whether or not it existed.
pub fn clear(account: &str) -> Result<()> {
    match entry(account)?.delete_credential() {
        Ok(()) => Ok(()),
        Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(e.into()),
    }
}
