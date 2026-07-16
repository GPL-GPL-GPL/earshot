# Earshot v2 — Part 3: Shell, Packaging, Repo Layout, and Phased Delivery Plan

> Design report from the shell/delivery Plan agent (2026-07-12), preserved verbatim.
> Salvage paths now live permanently at `C:\Users\gabeb\projects\earshot-archive\earshot` and
> `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive`. Toolchain note: MSVC Build Tools,
> rustup (1.97 stable-msvc) and uv were installed 2026-07-12 — the bootstrap long
> pole is already retired on this machine; bootstrap.ps1 still needs to handle a
> fresh machine.

Grounded in the salvage autopsy and the coordinator's addendum: **STT = local
faster-whisper on the 5070 Ti; TTS = tiered Kokoro-82M local + ElevenLabs Flash v2.5
for presence moments (~30/day ceiling); ElevenLabs key OPTIONAL; Picovoice key
required for wake.** Verified live on this machine: Node 26.4.0, Python 3.12.10,
claude CLI at `C:\Users\gabeb\.local\bin\claude`, WebView2 runtime 150.x installed.

## 1. Shell architecture

### 1.1 Framework: Tauri v2 (confirmed), pywebview as the designed-in escape hatch

Tauri v2 stays the default: the salvage proves every hard Windows behavior already works (transparent no-focus pill in `variant-b-tauri/src-tauri/tauri.conf.json`, tray in `earshot-product-fleet-2/src-tauri/src/tray.rs`, keyring in `variant-b-tauri/src-tauri/src/secrets.rs`, sidecar spawn with CREATE_NO_WINDOW/UTF-8 in `variant-b-tauri/src-tauri/src/sidecar.rs`).

Honest pywebview evaluation: pywebview 5 can do frameless + transparent + on-top WebView2 windows, pystray for tray, `global-hotkeys` for shortcuts — it would eliminate the Rust bootstrap entirely. But it loses skipTaskbar polish, single-instance robustness, installer story, and drag/DPI handling. **Verdict: Tauri, with one binding design rule that keeps pywebview viable as plan B: the web UI talks to the engine over WebSocket directly, and all Tauri API usage (`invoke`, window ops) is confined to one thin `shellBridge.ts` module (~100 lines).**

### 1.2 Windows: two… three pre-declared windows, not morphing

The v1 morph (maximize pill → fullscreen settings) was clunky: resize flicker, a fullscreen transparent sheet (exactly what research says to avoid — tauri#13070), dual-purpose CSS. **Decision: three pre-declared windows in `tauri.conf.json`:**

| Window | Size (logical) | Flags | Focus |
|---|---|---|---|
| `pill` | 320×72 | transparent, alwaysOnTop, skipTaskbar, decorations:false, **shadow:false** (tauri#8308), resizable:false | `focus:false` — never steals focus |
| `hud` | 420×560 (resizable, min 360×420) | transparent, alwaysOnTop, skipTaskbar, decorations:false, shadow:false, `visible:false` | focusable (search/settings need it) |
| `onboarding` | 560×640, centered | decorated, normal | focusable, `visible:false` |

HUD is created eagerly-hidden so open is instant (~35MB extra webview, acceptable within a <120MB shell RAM budget). HUD parks above the pill, opens with a 160ms CSS slide+fade, hides on Esc; blur-to-hide default ON with a pin toggle.

### 1.3 Process topology: Tauri is the supervisor, engine hosts the brain

- **Tauri spawns exactly one child**: the Python engine (`uv`-venv python, module `earshot_engine`). The brain lives inside the engine process — from the shell's perspective there is one child and one socket.
- Spawn recipe (lift from salvage `sidecar.rs`): `CREATE_NO_WINDOW (0x08000000)`, `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`, secrets injected as env vars from Windows Credential Manager (`ELEVENLABS_API_KEY` optional, `PICOVOICE_ACCESS_KEY`) — keys never touch disk plaintext and never cross the WebSocket.
- Dev "attach mode": if `EARSHOT_WS` env is set, the shell skips spawning and connects to an externally-run engine.

### 1.4 Engine↔UI protocol: WebSocket on localhost, stdio only for handshake

**Decision: WebSocket, not stdio-relay.**
1. The pill needs 30Hz RMS frames and the HUD needs word-level TTS alignment — webviews subscribe **directly** to the engine; Rust is just another WS client consuming the few events it needs (state → tray icon/tooltip, error → restart policy).
2. New event types require **zero Rust changes** — critical for a multi-agent fleet.
3. The engine runs standalone; tests, a CLI tail client, and browser-mode UI dev all attach to the same socket.

Handshake: engine binds `127.0.0.1:8517` (configurable; falls back to ephemeral `:0`), prints one stdout line `{"event":"hello","port":8517,"token":"<32-hex>"}`; the shell reads it and injects `port+token` into webviews via an initialization script. Token required on connect; `--token dev` in dev mode.

Envelope (single source of truth, §5): `{v:1, seq, ts, kind:"event"|"cmd"|"resp", name, data}`. Events: `state`, `rms` (mic + playback), `stt.partial`, `stt.final`, `wake.detected`, `brain.thinking`, `brain.tool_start/end`, `brain.text_delta`, `tts.start/progress/end` (progress carries char-offset alignment), `tier.status`, `session.turn_saved`, `error`. Commands: `interrupt`, `mute.set`, `ptt.start/stop`, `focus.set`, `settings.patch`, `devices.list`, `tts.preview`, `sessions.list/search`, `wake.test`, `doctor.run`.

### 1.5 Supervision, crash policy, liveness

- **Restart with backoff**: 0.5s → 2s → 5s → 15s cap, max 5 consecutive failures, then park: pill enters `error` state with humanized caption (port the humanizer from `earshot-product-fleet-5/src/scripts/app.ts` lines 64–90) and the orb becomes a one-click "Restart engine" target; also in tray.
- **Zombie detection**: engine must emit `state` or `rms` at least every 2s; process-alive + 10s socket silence → kill + restart.
- **stderr ring buffer** (last 200 lines) kept by the supervisor, surfaced in Doctor and attached to error toasts.
- **Startup grace**: pill shows a `starting` breathing state for up to 45s before declaring failure — covers the documented Norton/AV 30s slow-start window.

### 1.6 Single instance, autostart, tray, hotkeys

- `tauri-plugin-single-instance` (registered first); second launch focuses/flashes the existing pill.
- **Autostart: HKCU Run key via `tauri-plugin-autostart`.** Registered at onboarding finish (checkbox default ON). Launch arg `--autostart` suppresses the hello chime on login.
- Tray: adopt fleet-2 `tray.rs` philosophy — tray does only tray-natural things (show/hide pill, re-park, open HUD, restart engine, onboarding, quit); left-click toggles pill visibility; no settings duplication.
- Global shortcuts (`tauri-plugin-global-shortcut`), **all on a consistent Ctrl+Alt layer and all rebindable** — v1's `Ctrl+Space` PTT collides with VS Code IntelliSense/IME:
  - PTT hold: `Ctrl+Alt+Space` (keydown → `ptt.start`, keyup → `ptt.stop`)
  - Interrupt: `Ctrl+Alt+X`
  - HUD toggle: `Ctrl+Alt+E` · Mute toggle: `Ctrl+Alt+M`
  - Registration failure → toast + persistent badge in Settings→Hotkeys.

## 2. The pill — visual/interaction spec

**Geometry**: 320×72 logical window; visible capsule 300×56 centered, radius 999px, 8px transparent gutter for the CSS-drawn shadow. Layout: `[orb 32px] [caption column, flex] [status dot 8px]`.

**Material**: glassmorphic drawn in CSS, not OS acrylic (Tauri v2 `windowEffects: acrylic` applies to the full rect and has drag-lag): layered rgba background (`rgba(18,20,26,0.82)`), 1px inner border `rgba(255,255,255,0.08)`, faint top highlight gradient, 2% noise texture, CSS `box-shadow: 0 8px 28px rgba(0,0,0,0.45)`. Acrylic as an experimental toggle. Dark default; light palette auto via `prefers-color-scheme`; both as CSS custom-property token sets in `core/tokens.css`.

**Orb + waveform**: one `<canvas>` behind orb and a 90px waveform ribbon. 60fps-without-GPU-hogging policy:
- `idle`: canvas loop OFF; CSS 4s breathing animation only.
- Active states: rAF loop; engine sends `rms` at 30Hz (`{mic, out}`), client lerps for 60fps; loop self-suspends 500ms after last frame.
- State palette (evolves fleet-5 tokens): idle slate `#6b6f78` breathe · listening emerald `#34d399` (waveform = **mic** RMS) · thinking amber `#f1c243` orbital shimmer · speaking azure `#60a5fa` (waveform = **playback** RMS — the pill "mouths" the speech) · error coral `#ff6a6a` · muted desaturated + slashed-mic glyph.
- Follow-up listening renders dimmer/slower — "still here, no rush."

**Caption line**: single 12px line under a 13px semibold state word. Port the fleet-5 marquee-with-tail-fade exactly (`app.css` lines 106–132). Policy: listening → interim STT words live, dim, solidifying on `stt.final`; thinking → final utterance, then `Running <tool>…`; speaking → current sentence with spoken-words highlighted via `tts.progress` offsets; idle → rotating hints; error → humanized message.

**Interaction model**:
- **Orb click** = context action: speaking/thinking → `interrupt`; listening → cancel capture; idle → toggle mute.
- **Body click** (non-orb) = toggle HUD.
- **Body drag**: manual drag via `startDragging()` gated on a 4px pointer-move threshold.
- **Right-click** = native context popup (mute, restart engine, open HUD, quit).

**Parking & multi-monitor**: default bottom-right of primary, 16px margin (salvage `park_widget` math). On drag-end: snap-to-edge within 24px, persist position keyed by a **monitor-layout fingerprint** (sorted monitor rects hash); unknown fingerprint → re-park default.

## 3. The HUD

**Tech: vanilla TS + Vite, no framework.** One 50-line `h()` element helper in `core/dom.ts`. Budget: total JS < 60KB gzip, HUD idle CPU < 0.5%, first paint < 150ms. Shared `shell/src/core/`: WS client with reconnect, typed protocol re-exports, tiny pub/sub store, tokens.css, humanize.ts.

**Layout** — header + three tabs (+ Doctor):

- **Header**: state chip mirroring the pill · **project-focus indicator + switcher** (dropdown → `focus.set`) · mute + interrupt buttons · **ElevenLabs credit meter**: thin progress bar of Flash chars used today vs. daily ceiling (tooltip: month total); `tier.status.degraded` → amber `local voice` badge · settings gear.
- **Live tab**: transcript feed. User bubbles: `stt.partial` dim-italic → solidify on `stt.final`. Assistant bubbles: text fills **word-by-word as spoken** — `brain.text_delta` streams pending text dim, `tts.progress` char offsets advance a highlight boundary. Tool chips inline: icon + name + one-line arg summary, spinner, click-to-expand result. Thinking shimmer row. Auto-scroll with "jump to latest".
- **Sessions tab**: day-grouped list (port `fmtDayHeader`/grouping from `earshot-product-fleet-5/src/scripts/dashboard.ts` lines 52–75), search box → `sessions.search` (substring + speaker filter), click to expand read-only transcript, per-turn copy.
- **Settings tab** (instant-save with debounced patch + "Saved" toast):
  - **Audio**: input/output pickers with live per-device meter; "Re-run echo probe".
  - **Voice**: tier selector (`tiered` / `all-local` / `all-ElevenLabs-with-degrade`); Kokoro gallery + preview; ElevenLabs voice list + preview; EL key management (never pre-filled).
  - **Wake word**: Picovoice key, keyword picker (built-ins + custom `.ppn`), sensitivity, live "Test" with detection flash.
  - **Hotkeys**: rebind rows with conflict badges.
  - **Brain**: system-prompt editor with restore-default + "start fresh chat", model select, project roots.
  - **Shell**: autostart, theme, acrylic experiment, pill reset-position.
- **Doctor** (also tray + `scripts/doctor.ps1` → engine `--doctor` JSON): venv + deps · CUDA + GPU name/VRAM · faster-whisper present + warm-transcribe latency · Kokoro present · Porcupine key valid · device enumeration · AEC probe result · claude CLI version + auth · WebView2 · WS port · keyring · autostart key. Each row pass/warn/fail + fix hint, engine stderr ring, "Copy report".

## 4. Onboarding

First run (no config file → onboarding window). Wizard:
1. **Welcome** — privacy line: "runs entirely on your PC by default."
2. **Audio devices** (required): mic picker with live RMS, output picker with test chime; **echo probe** — engine plays a chirp, measures leakage (salvage `aec_probe.py`), plain-English verdict per device pair.
3. **Wake word** (required): Picovoice access key paste (link to console.picovoice.ai; keyring storage); keyword pick; then the moment: big orb, "Say 'Hey Earshot'", flash-green on `wake.detected`.
4. **Voice** (ElevenLabs OPTIONAL): Kokoro gallery with previews (download w/ progress if missing); ElevenLabs key panel marked "optional — premium presence voice" with tiered explanation + skip.
5. **Finish**: hotkey cheat-sheet, autostart checkbox (default ON) → pill parks bottom-right and Earshot says a hello line aloud. That sentence is the acceptance test.

## 5. Repo layout, protocol source of truth, dev loop, bootstrap

(See repo root — layout implemented as designed.) Key points:
- `protocol/earshot.protocol.json` — SINGLE SOURCE OF TRUTH; `generate.ps1` → json-schema-to-typescript (gen/ts) + datamodel-code-generator (gen/py, pydantic v2); **generated code CHECKED IN**; test fails on regen-diff.
- **Dev loop** (`scripts/dev.ps1`): `uv run python -m earshot_engine --port 8517 --token dev --reload` + `npm run tauri dev` with `EARSHOT_WS` (attach mode). **`npm run dev:web` serves pill/HUD in a plain browser** against the same WS with a mock shellBridge — UI agents iterate with zero Rust; `--mock` engine flag emits scripted states/RMS so UI work needs no audio stack.
- **Bootstrap (`scripts/bootstrap.ps1`)** — extends the salvaged `Need` helper (`earshot-refactor-fleet-4/Install-Earshot.ps1` lines 27–36) to "probe → **winget install** → re-probe": MSVC Build Tools (VCTools workload, ~6GB, unattended, first) → rustup (`stable-msvc`) → uv → `uv sync` (torch/CUDA wheels) → `npm install` → `fetch_models` (whisper, Kokoro ~350MB, Porcupine params) with progress. Print the **Norton/AV advisory**: exclusions for `.cargo`, `.rustup`, repo `target\`. PS 5.1 gotchas honored: ASCII-safe/UTF-8-BOM scripts, `-Encoding utf8`, no `&&`.
- **Packaging (W4)**: NSIS via `tauri build`. Engine NOT vendored as frozen Python; installer ships shell + first-run engine bootstrap creating a uv venv under `%LOCALAPPDATA%\Earshot\engine`.

## 6. Phased delivery plan — waves for a Fable-only fleet

Every wave ends with something Gabe can **see or hear**.

**W0 — Bootstrap + skeleton pill + first spoken words** (pill breathes; Earshot speaks)
- Parallel: (a) bootstrap.ps1 + toolchain (DONE on this machine 2026-07-12); (b) protocol v1 + codegen; (c) pill UI in **browser mode** vs `--mock` engine; (d) engine skeleton: WS server + state machine + hello speech (Kokoro if fetched, SAPI fallback); (e) Rust shell: windows/park/tray/supervisor.
- Gates: protocol codegen round-trip test; WS handshake + heartbeat unit tests; `dev.ps1` → real Tauri pill parked bottom-right cycling states from the real engine; **human gate: pill visible + "Earshot online" heard aloud.** Transparency verified on the 5070 Ti day one. **Plus the engine plan's M1: `probe-aec --through-apm` go/no-go.**

**W1 — Half-duplex loop, all-local, no cloud keys** (already better than v1)
- Engine: wake (Porcupine/OWW) → VAD → faster-whisper; brain: SDK session; shell: caption pipeline + interim STT, PTT/interrupt/HUD shortcuts, single-instance, supervisor restart, humanized errors.
- Gates: scripted loopback test — inject WAV of "hey earshot, what time is it" as frames, assert `wake.detected → stt.final → brain reply → tts` audio non-empty (headless); kill-engine-mid-turn → pill error → auto-restart < 5s; **human: wake from across the room, ask, hear the answer, pill states correct.**

**W2 — Full duplex: AEC + barge-in; tiered TTS; alignment captions**
- Shell scope: playback-RMS speaking waveform, word-highlight captions, `tier.status` credit meter + degrade badge, EL key settings live.
- Gates: barge-in latency < 300ms from event timestamps; loopback test injects wake word during TTS playback; **human: talk over Earshot and it shuts up and listens.**

**W3 — HUD: live feed, sessions, focus, settings**
- Four independently-parallelizable panels + focus switcher; engine adds `sessions.list/search` + `settings.patch`.
- Gates: every setting round-trips; session search returns hits from real JSONL; **human: watch words appear as spoken; find yesterday's conversation by search.**

**W4 — Onboarding, doctor, installer, autostart, polish**
- Gates: **fresh-user path**: delete config + venv → installer/bootstrap → onboarding → "say hey earshot" → working assistant; reboot → pill auto-appears with "warming up" through the AV slow-start; Doctor all-green.

## 7. Risk register (top 5 + fallbacks)

1. **Tauri transparent/alwaysOnTop rendering on this GPU/Win11 26200** (tauri#8308 class). Mitigate: `shadow:false` + CSS shadow, small window, verified as the first W0 gate. Fallback ladder: opaque window + DWM rounded corners → pywebview shell (UI is WS-first; only shellBridge.ts ports).
2. **Rust/MSVC bootstrap friction + Norton AV** — *retired on this machine (installed 2026-07-12, verified)*; still applies to fresh machines; browser-mode UI dev keeps the fleet productive regardless.
3. **Global hotkey conflicts** (v1's Ctrl+Space vs VS Code). Mitigate: Ctrl+Alt layer defaults, per-hotkey rebinding, registration-failure badges.
4. **Engine crash-loop / zombie** (device unplug, CUDA OOM). Mitigate: heartbeat zombie-kill, backoff restart cap 5 + one-click Restart orb, stderr ring, 45s startup grace.
5. **Auto-start UX failure** (Run key disabled by AV, stuck "starting" pill). Mitigate: Doctor verifies Run key; autostart toggle; `--autostart` silent mode; grace state distinguishes "warming up" from "broken".

## Critical salvage files
- `C:\Users\gabeb\projects\earshot-archive\earshot` → `git show main:variant-b-tauri/src-tauri/tauri.conf.json` (pill window recipe), `src/sidecar.rs` + `src/secrets.rs` (spawn env; keyring)
- `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-product-fleet-5\src\scripts\app.ts` + `src\styles\app.css` — pill state machine, error humanizers, caption marquee
- `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-product-fleet-5\src\scripts\dashboard.ts` — day-grouped session viewer
- `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-product-fleet-2\src-tauri\src\tray.rs` (+ siblings) — reference Rust module decomposition
- `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-refactor-fleet-4\Install-Earshot.ps1` — `Need` probe helper for bootstrap.ps1
