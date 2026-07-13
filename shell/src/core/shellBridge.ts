// THE ONLY module allowed to touch Tauri APIs (docs/design/shell.md §1.1).
// This confinement is what keeps pywebview viable as plan B and lets every
// webview run in a plain browser (`npm run dev:web`) with zero Rust.
//
// W0: browser mode is the real target. Under Tauri we go through the
// window.__TAURI__ global lazily (the Rust shell will set app.withGlobalTauri).
// If the shell later disables the global, swap the lazy global access for a
// dynamic import('@tauri-apps/api/window') HERE — nowhere else.

export interface ShellBridge {
  readonly env: 'tauri' | 'browser';
  /** Begin an OS window drag (pill body drag). No-op in a browser. */
  startDragging(): Promise<void>;
  /** Close this window. No-op in a browser (logs). */
  closeWindow(): Promise<void>;
}

interface TauriWindowLike {
  startDragging(): Promise<void>;
  close(): Promise<void>;
}

interface TauriGlobal {
  window?: { getCurrentWindow?: () => TauriWindowLike };
}

function tauriGlobal(): TauriGlobal | null {
  if (!('__TAURI__' in window)) return null;
  return (window as { __TAURI__?: TauriGlobal }).__TAURI__ ?? null;
}

function currentTauriWindow(): TauriWindowLike | null {
  return tauriGlobal()?.window?.getCurrentWindow?.() ?? null;
}

const browserBridge: ShellBridge = {
  env: 'browser',
  async startDragging() {
    /* a browser page cannot move the OS window — intentional no-op */
  },
  async closeWindow() {
    console.log('[shellBridge] closeWindow (no-op in browser mode)');
  },
};

const tauriBridge: ShellBridge = {
  env: 'tauri',
  async startDragging() {
    const win = currentTauriWindow();
    if (win) await win.startDragging();
    else console.warn('[shellBridge] __TAURI__.window unavailable — is withGlobalTauri on?');
  },
  async closeWindow() {
    const win = currentTauriWindow();
    if (win) await win.close();
    else console.warn('[shellBridge] __TAURI__.window unavailable — is withGlobalTauri on?');
  },
};

export const shellBridge: ShellBridge = tauriGlobal() ? tauriBridge : browserBridge;

// Mark the document so CSS can give browser dev a visible backdrop while the
// real (transparent) Tauri window stays fully transparent.
document.documentElement.dataset.shellEnv = shellBridge.env;
