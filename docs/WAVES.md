# Delivery waves

Every wave ends with something Gabe can see or hear. Gates are binding — a wave isn't
done until its gates pass. Status updated as waves complete.

## W0 — Bootstrap + skeleton + first spoken words  `DONE (2026-07-13)`
- [x] Toolchain: MSVC Build Tools (VC workload), rustup stable-msvc 1.97, uv —
      installed + verified 2026-07-12.
- [x] Repo + charter docs (ARCHITECTURE, design/, WAVES) committed.
- [x] Salvage repos restored to ~/projects (earshot sparse-checkout, fleet-archive).
- [x] `protocol/earshot.protocol.json` v1 + codegen (TS + pydantic, checked in,
      regen-diff test — in the test gate as its own step).
- [x] Engine skeleton: WS server + hello handshake + state machine + hello speech
      (SAPI fallback ok; Kokoro if models fetched). `--mock` mode for UI dev.
- [x] Pill UI in browser mode (dev:web) against mock engine: all states + orb +
      caption render. (`shell/src/core/protocol.ts` re-exports `protocol/gen/ts`
      with compile-time drift guards.)
- [x] Rust shell: 3 windows, park bottom-right, tray, supervisor spawn/attach.
      (Attach path live-verified; spawn command verified standalone — identical
      spawn line, hello parse, tree-kill.)
- [x] `scripts/`: bootstrap.ps1 (Need+winget), dev.ps1, dev:web, test.ps1.
- [x] **aec_probe lifted + `--through-apm` extension; baseline run on real devices —
      the AEC go/no-go number: GO (docs/aec-baseline.md, ERLE ~11 dB converged,
      residual −9.4 dB below room floor).**
- **Gates:** protocol regen round-trip green ✓; WS handshake + heartbeat tests
  green ✓ (144 engine tests); real Tauri pill parked bottom-right cycling states
  from the real engine ✓; **human gate: pill visible + "Earshot online" heard
  aloud — confirmed by Gabe 2026-07-13.**

## W1 — Half-duplex loop, all-local, zero cloud keys (already beats v1)
Wake (Porcupine/OWW) → VAD/SmartTurn endpoint → GPU whisper → SDK brain (auth
tripwire) → sentencer → Kokoro streamed speech. Shell: caption pipeline, interim STT,
PTT/interrupt/HUD-toggle hotkeys, single-instance, restart policy, humanized errors.
- **Gates:** scripted WAV loopback test (wake→stt.final→reply→audio non-empty,
  headless); kill-engine-mid-turn → pill error → auto-restart <5s; **human: wake from
  across the room, ask, hear the answer, pill states correct end-to-end.**

## W2 — Full duplex: AEC + barge-in; tiered TTS; alignment captions
AEC in-pipeline; barge-in cascade + ack suppression + false-trigger recovery; ack
clips + narration governor; EL Flash presence tier + credit meter; word-highlight
captions from alignment.
- **Gates:** barge-in <300ms from event timestamps; loopback test injects wake word
  DURING TTS playback; **human: talk over Earshot — it shuts up and listens.**

## W3 — HUD
Live tab (interim STT, word-as-spoken highlight, tool chips, `<detail>` stream) ·
Sessions tab (day-grouped, search) · Settings (devices/voice/wake/hotkeys/brain/
shell) · Doctor tab · focus switcher.
- **Gates:** settings round-trip (patch→ack→rehydrate equal); session search hits
  real JSONL; **human: watch words appear as spoken; find yesterday's conversation.**

## W4 — Onboarding, doctor, installer, autostart, polish
Wizard (devices+echo probe → Picovoice key + "say hey earshot" → Kokoro gallery +
optional ElevenLabs → hotkeys + autostart) · NSIS bundle · Run-key autostart ·
hello-on-login · theme polish.
- **Gates:** fresh-user path (delete config+venv → bootstrap → onboarding → working
  assistant); reboot → pill auto-appears through AV slow-start; Doctor all-green.

## User to-dos (needed before W1/W2 gates)
- Create free Picovoice account at console.picovoice.ai; train "hey earshot" .ppn
  (Windows platform); note the AccessKey. (W1 can run on openWakeWord "hey jarvis"
  meanwhile.)
- Have the ElevenLabs API key ready for W2 (app is fully functional all-local
  without it).
