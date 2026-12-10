# Earshot v2

Always-on desktop Jarvis for Windows 11, being rebuilt from scratch. The target: say
**"hey earshot"** from across the room; a full Claude agent (unsandboxed, tool-using,
subscription-authed) does the work and talks back — full-duplex: it never hears itself
in the speakers (WebRTC AEC3), and you can talk over it (barge-in, <300ms). A
glassmorphic pill lives in the corner; click it for the HUD (live transcript, agent
activity, sessions, settings).

Charter and design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), full component
designs in [docs/design/](docs/design/).

## Status

Wave W0 (skeleton) is done; W1–W4 have not started. The voice loop and the agent
described above are designed, not built.

Runs today:

- **Engine** (`engine/`): loopback WebSocket server on `127.0.0.1:8517` with token auth
  and a one-line stdout hello handshake; the session state machine
  (idle / listening / thinking / speaking / follow-up / muted / error); a typed
  in-process event bus; TOML settings at `%LOCALAPPDATA%\earshot\config.toml`.
  Commands: `interrupt`, `mute.set`, `settings.get`, `settings.patch`, `devices.list`,
  and `say.text`, which speaks typed text through Windows SAPI while walking the
  states. It says "Earshot online" at startup. `--mock` cycles the states and feeds
  synthetic mic/speaker levels for UI work.
- **Shell** (`shell/`): Tauri v2 app with the pill (state, caption, level ribbon; click
  the orb to mute, unmute or interrupt), a tray menu, and a supervisor that spawns or
  attaches to the engine and restarts it with backoff. Single instance; the pill
  remembers its position.
- **Protocol** (`protocol/`): the message schema, generated TypeScript and pydantic
  types, and a drift test.
- **AEC probe** (`engine/tools/aec_probe.py`): measures speaker-to-mic echo, raw and
  through the WebRTC audio processing module; baseline in
  [docs/aec-baseline.md](docs/aec-baseline.md). A measurement tool, not the runtime
  pipeline.

Not built yet: microphone capture, wake word, voice activity detection, speech-to-text,
Kokoro/ElevenLabs speech, in-pipeline echo cancellation, barge-in, and the Claude agent
(`engine/earshot_engine/brain/` holds the interfaces; every method raises
`NotImplementedError`). The HUD and onboarding windows are placeholder pages, and
clicking the pill body does not open the HUD yet. The global hotkeys are registered,
but only `Ctrl+Alt+E` (toggle the HUD window) does anything; the push-to-talk,
interrupt and mute hotkeys are not wired to the pill yet.

## Quickstart

Requires Windows 11 and Node.js LTS (the bootstrap script checks for Node but does not
install it).

```powershell
.\scripts\bootstrap.ps1                    # MSVC Build Tools, rustup, uv via winget; uv sync; npm install
.\scripts\dev.ps1                          # engine + Tauri shell, each in its own window (-Mock for scripted states)
uv run engine/tools/say.py hello there     # the engine speaks the text; the pill walks through the states
.\scripts\test.ps1                         # engine pytest, protocol drift test, typecheck, web build, cargo check
```

Other entry points:

- `.\scripts\dev.ps1 -WebOnly` or `npm run dev:web`: the pill in a browser at
  `http://localhost:5183/pill/` (add `?demo=1` for a scripted replay that needs no
  engine).
- Engine alone, from `engine/`: `uv run earshot-engine run --port 8517 --token dev`
  (add `--mock`). Other subcommands: `devices`, `doctor`.
- `.\scripts\doctor.ps1`: Python version, dependency and config-path checks.

## Layout

- `protocol/` — `earshot.protocol.json`, the single source of truth for every
  event/command; generated TS + pydantic types are checked in, and a regen-diff test
  fails when they drift. The shell imports the generated TypeScript; the engine's
  frames in `bus.py` mirror the schema by hand.
- `engine/` — Python 3.12: WebSocket server, state machine, bus, config and SAPI speech
  today. Planned: all audio (capture/playout/AEC/VAD/wake/STT/TTS), plus the brain
  (`earshot_engine/brain/`, persistent claude-agent-sdk session).
- `shell/` — Tauri v2: pill webview (display-only; no audio), placeholder HUD and
  onboarding webviews, Rust supervisor, tray and hotkeys.
- `scripts/` — bootstrap / dev / test / doctor (PowerShell 5.1-safe).
- `docs/` — architecture charter, component designs, wave plan, AEC baseline.

## Delivery waves

W0 skeleton+first words → W1 half-duplex all-local loop → W2 full duplex (AEC +
barge-in + tiered TTS) → W3 HUD → W4 onboarding/installer. Every wave ends with
something you can see or hear; gates in [docs/WAVES.md](docs/WAVES.md).

| Wave | Status |
|------|--------|
| W0 skeleton + first words | Done |
| W1 half-duplex all-local loop | Not started |
| W2 full duplex (AEC + barge-in + tiered TTS) | Not started |
| W3 HUD | Not started |
| W4 onboarding / installer | Not started |
