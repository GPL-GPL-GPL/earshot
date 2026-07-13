# Earshot v2

Always-on desktop Jarvis for Windows 11. Say **"hey earshot"** from across the room;
a full Claude agent (unsandboxed, tool-using, subscription-authed) does the work and
talks back — full-duplex: it never hears itself in the speakers (WebRTC AEC3), and
you can talk over it (barge-in, <300ms). A glassmorphic pill lives in the corner;
click it for the HUD (live transcript, agent activity, sessions, settings).

Successor to `earshot` + `earshot-fleet-archive` (read-only history). Charter and
design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), full component designs in
[docs/design/](docs/design/).

## Quickstart (target)

```powershell
.\scripts\bootstrap.ps1   # toolchain + deps + models (long first run)
.\scripts\dev.ps1         # engine + shell, hot reload
# say "hey earshot"
```

## Layout

- `protocol/` — `earshot.protocol.json`, the single source of truth for every
  event/command; generated TS + pydantic types are checked in.
- `engine/` — Python 3.12: all audio (capture/playout/AEC/VAD/wake/STT/TTS),
  plus the brain (`earshot_engine/brain/`, persistent claude-agent-sdk session).
- `shell/` — Tauri v2: pill + HUD + onboarding webviews (display-only; no audio),
  Rust supervisor.
- `scripts/` — bootstrap / dev / test / build (PowerShell 5.1-safe).
- `docs/` — architecture charter, component designs, wave plan.

## Delivery waves

W0 skeleton+first words → W1 half-duplex all-local loop → W2 full duplex (AEC +
barge-in + tiered TTS) → W3 HUD → W4 onboarding/installer. Every wave ends with
something you can see or hear; gates in [docs/WAVES.md](docs/WAVES.md).
