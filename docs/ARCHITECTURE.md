# Earshot v2 — Architecture Charter

Approved 2026-07-12. This is the reconciled summary; full component designs live in
[design/engine.md](design/engine.md), [design/brain.md](design/brain.md),
[design/shell.md](design/shell.md). Wave plan + gates: [WAVES.md](WAVES.md).

## Why v2 exists

The v1 family (`earshot` + 10-repo `earshot-fleet-archive`, now read-only history at
`~/projects/earshot-archive/earshot` and `~/projects/earshot-archive/earshot-fleet-archive`) demonstrably ran but hit a
structural ceiling: half-duplex (mic closed during TTS + 700ms cooldown = the
self-echo bug), batch STT, fresh `claude.exe` spawn per turn, nothing spoken until the
final result — ~6-10s from end-of-speech to first audio. AEC, voice barge-in, and
sentence-streamed TTS had **zero** prior code anywhere. v2 is a from-scratch rebuild
targeting: full-duplex (AEC — it never hears itself; barge-in <300ms), <1s perceived
latency on chat turns, and a full unsandboxed Claude agent brain.

## Locked product decisions

- Product name **Earshot**; wake phrase **"hey earshot"** (Porcupine free-tier custom
  .ppn; openWakeWord "hey jarvis" as fallback impl behind the same interface).
- **Tiered two-voice TTS**: Kokoro-82M local for acks/routine (the bulk), ElevenLabs
  Flash v2.5 for presence moments. Creator plan ceiling ≈30 premium replies/day →
  char metering + auto-degrade. STT **local** (faster-whisper large-v3-turbo on the
  RTX 5070 Ti); ElevenLabs Scribe v2 Realtime = optional fallback, never always-on.
- Claude via **subscription only** (claude-agent-sdk → claude CLI OAuth); API-key
  billing made impossible by env-scrub + `total_cost_usd == 0` tripwire.
- Full conversational mouth: instant acks, governed progress narration, streamed
  speech — length-shaped by the **`<spoken>`/`<detail>` tag contract**.
- UI: always-on pill + expandable HUD. Agent scope: home-anchored + voice-switchable
  project focus. Sessions: ~2h idle timeout, archived, voice-resumable.

## Topology

```
┌─ Tauri v2 shell (Rust) ──────────────────────────────────┐
│  supervisor · tray · global hotkeys · 3 windows          │
│  (pill 320×72 focus:false · hud eager-hidden · onboard)  │
│  webviews = WS clients, display-only, NO audio           │
└──────────────┬───────────────────────────────────────────┘
               │ spawns 1 child; reads hello line {port, token}
┌──────────────▼───────────────────────────────────────────┐
│  earshot-engine (Python 3.12, ONE process)               │
│  WS server 127.0.0.1:8517 (+token)                       │
│  ┌─ audio ─────────────────────────────┐ ┌─ brain ─────┐ │
│  │ 2 memcpy PortAudio callbacks        │ │ ClaudeSDK-  │ │
│  │ 10ms pump: playout→reverse_stream,  │ │ Client      │ │
│  │  mic→process_stream (WebRTC AEC3)   │ │ persistent  │ │
│  │ wake·VAD·SmartTurn·pre-roll always  │ │ session,    │ │
│  │ GPU whisper · sentencer · router    │ │ TurnBroker, │ │
│  │ playout queue · barge-in cascade    │ │ chunker,    │ │
│  └──────────────▲──────────────────────┘ │ narration   │ │
│                 └── bus.py (typed) ──────┴─────────────┘ │
│                     (brain split-out to WS client =      │
│                      documented escape hatch)            │
└───────────────────────────────────────────────┬──────────┘
                                                └─ spawns: claude CLI (subscription)
```

Key invariants:
1. **The process that plays audio is the process that cancels it.** Every playout
   frame passes `process_reverse_stream()` before the speaker; mic frames pass
   `process_stream()`. No audio in any webview (Electron/Chromium AEC is broken on
   Windows — the disqualifying research finding).
2. **The mic never closes.** States (IDLE→LISTENING→THINKING→SPEAKING→FOLLOWUP) gate
   interpretation, not capture. v1's half-duplex mute gate survives only as the last
   rung of the AEC fallback ladder (`audio.half_duplex=true`).
3. **`protocol/earshot.protocol.json` is the single source of truth** for every
   event/command; generated TS + pydantic types are checked in; a regen-diff test
   fails when they drift.
4. **Subscription auth only.** The SDK env is scrubbed of `ANTHROPIC_API_KEY`; every
   ResultMessage asserts zero cost.
5. **Streaming end to end.** Brain streams `say_delta`s; sentencer emits
   first-chunk-fast; TTS synthesizes per sentence; barge-in truncates the brain's
   context to the words actually heard (TTS alignment − device buffer remainder).

## The latency story (target <1s end-of-speech → first audio, chat turns)

200ms silence floor → Smart Turn v3 semantic endpoint (~15ms) with **speculative
GPU-whisper final decode in parallel** (≈0ms marginal) → brain TTFT (persistent
session, no per-turn spawn) → first sentence to TTS (Kokoro 150-300ms / pre-warmed
EL Flash 150-250ms TTFB) → playout prime 30-60ms. Turns that run long get: instant
ack clip at 900ms if nothing has been spoken, governed narration after 10s
(rate-limited, deduped, coalesced), and a presence-tier final answer.

## Barge-in (the signature feature)

During SPEAKING, post-AEC frames run a stricter VAD (Silero@0.7, ≥6/8 chunks over
~250ms, +6dB over idle noise floor); a Porcupine hit is an unconditional interrupt.
Cascade: flush playout (<1ms, snapshot playhead) → close EL context / cancel Kokoro →
compute words-actually-heard → `say_result{interrupted, text_spoken}` +
`client.interrupt()` → LISTENING (onset frames recovered from the 8s pre-roll ring).
False triggers (<0.25s/no text) resume the cached unspoken tail.

## Risks being actively managed

1. **AEC quality** (cross-clock devices, open speakers) — `probe-aec --through-apm`
   is the W0 go/no-go gate; fallback ladder: delay tuning → thresholds → duck −8dB →
   half-duplex.
2. **Blackwell sm_120 CUDA wheels** (ctranslate2/cuDNN) — pinned wheels, doctor GPU
   decode, small.en CPU fallback.
3. **Subscription-auth policy drift** — pinned SDK+CLI, cost tripwire, CLI-wrapper
   fallback transport, per-turn-spawn worst case (proven in v1).
4. **Tauri transparency on this GPU** — first W0 gate; pywebview plan B isolated
   behind `shellBridge.ts`.
5. **Porcupine activation friction** — openWakeWord fallback proven on this machine.
