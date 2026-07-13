# AEC baseline — W0 go/no-go measurement

Run 2026-07-13 on the real rig via `uv run engine/tools/aec_probe.py` (raw) and
`--through-apm` (livekit 1.1.13 AudioProcessingModule, echo_cancellation=True).
16 kHz, 3 s seeded-noise burst at volume 0.18, default devices.

## Verdict: **GO** — "APM sufficient — residual at/near room noise floor; plain thresholds should hold"

## Devices (actual rig — supersedes the "Sound Blaster" note in CLAUDE.md)

| role | device | transport |
|---|---|---|
| capture (default in) | Microphone (Creative Live! Cam Sync 1080p V2) | USB |
| playout (default out) | Speakers (Scarlett Solo 4th Gen) | USB |

Two independent USB devices → different clock domains, so charter risk #1
(clock drift between capture and playout) is real on this rig and the APM
delay-hint plumbing matters.

## Numbers

| measurement | raw | through-APM |
|---|---|---|
| room baseline RMS | 0.002633 | 0.002817 |
| burst over baseline | +0.7 dB | +1.6 dB |
| post-APM residual over baseline | — | **−9.4 dB** |
| ERLE (full / converged) | — | 9.2 / **11.0 dB** |
| reference↔capture correlation | 0.017 | 0.016 → 0.018 |
| estimated raw echo gain | −71.2 dB | — |
| stream latency (in / out) | — | 26 / 182 ms |
| APM delay hint fed | — | 208 ms |
| callback issues | — | none |

## Reading

- **Acoustic coupling is minimal to begin with**: at volume 0.18 the raw burst
  raised the mic signal only ~0.7–1.6 dB over the room floor, with correlation
  at noise level (~0.02). The webcam mic barely hears the Scarlett's output in
  this physical setup.
- **The APM pipeline works end-to-end**: two independent streams, 10 ms frame
  pump, `process_reverse_stream`/`process_stream`, delay hint from reported
  stream latencies. Residual came out ~9 dB *below* the room baseline
  (aggressive noise suppression on top of AEC), ERLE ~11 dB converged.
- **Caveats**: because there was so little echo to cancel, the ERLE figure is
  a lower-confidence estimate, and the delay estimator never locked
  (`locked_windows: 0` — nothing to lock onto). If the physical setup changes
  (open speakers near the mic, higher playback volume), re-run
  `uv run engine/tools/aec_probe.py --through-apm` and re-check before
  trusting barge-in thresholds. W2's in-pipeline AEC + barge-in cascade should
  still be validated against the loopback test that injects wake-words during
  TTS playback (W2 gate).

## Repro

```powershell
uv run engine/tools/aec_probe.py --list          # device table
uv run engine/tools/aec_probe.py                 # raw leakage
uv run engine/tools/aec_probe.py --through-apm   # the go/no-go number
```
