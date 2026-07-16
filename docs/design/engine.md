# Earshot v2 — Part 1: Real-Time Voice Engine Implementation Plan

> Design report from the voice-engine Plan agent (2026-07-12), preserved verbatim.
> Salvage paths referenced as `scratchpad/...` now live permanently at
> `C:\Users\gabeb\projects\earshot-archive\earshot` and `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive`.

## 0. Framework decision: hand-rolled asyncio engine (NOT Pipecat)

**Firm recommendation: hand-rolled asyncio pipeline** built on `sounddevice` + `livekit.rtc` APM, stealing Pipecat's *ideas* (typed frames, interruption-as-first-class-event, Smart Turn v3 model) but not its framework.

Reasoning, in order of weight:

1. **AEC topology control is decisive.** The non-negotiable invariant — every playout frame passes `process_reverse_stream()` in the same process, 10ms-clocked, with tuned `set_stream_delay_ms()` — lives *below* Pipecat's transport abstraction. Pipecat's `LocalAudioTransport` does not do reference-signal AEC; we'd have to write a custom transport that owns capture+playout+APM anyway. At that point Pipecat provides only pipeline plumbing, and we inherit its frame scheduler between our AEC and our barge-in logic — exactly where we need single-digit-millisecond determinism and print-statement debuggability.
2. **The brain breaks Pipecat's assumptions.** Pipecat's interruption/turn model assumes chat-speed LLM services. Our brain runs 30s–5min tool turns via the Agent SDK. We'd write a custom LLM-service adapter *and* a custom transport — the two largest components — while carrying ~50 transitive deps.
3. **Salvage maps directly.** All proven-on-this-machine code (`VADCapture` endpointing, `WakeListener` shape, ElevenLabs streaming with drain-wait, `AudioController` cancel cascade) is plain sounddevice/threading code. It lifts into a hand-rolled engine nearly intact; it lifts into Pipecat not at all.
4. **What we take from Pipecat anyway:** the Smart Turn v3 checkpoint (standalone ONNX, ~12ms CPU inference, loaded with onnxruntime directly — no Pipecat dependency), and its endpointing recipe (VAD silence floor → semantic completeness check → capped extension).

Escape hatch: the module boundaries below (frames in → frames out, typed events) intentionally mirror Pipecat's processor shape, so if the hand-rolled orchestration collapses, individual stages port into Pipecat processors without rewrites.

---

## 1. Process topology, language, threading

### One Python 3.12 process: `earshot-engine`

Owns capture, playout, AEC, wake, VAD, Smart Turn, STT, TTS synthesis+routing, playout accounting, barge-in, credit metering.

**Brain interface: local WebSocket server (JSON messages), engine = server, brain + UI = clients.**
*(Coordinator reconciliation: the brain runs IN-PROCESS as asyncio task sets behind the
`bus.py` contract — see docs/ARCHITECTURE.md — with split-out to a WS client as the
documented escape hatch if the latency bench shows pump jitter. The WS server remains
for UI clients either way.)*

Original out-of-process rationale (preserved for the escape-hatch decision): GIL
contention with the 10ms frame clock; independent crash/restart domains; the UI gets
a free tap on the same event stream; the fleet-2 stdio protocol pain (UTF-8/cp1252
corruption, Windows stdin buffering — `earshot-refactor-fleet-2/.../earshot_sidecar.py:922-965`)
is why WS over stdin/stdout JSON: no console encoding layer at all.

### Threading model

Three real-time-ish threads + one asyncio loop + executor pool:

| Thread | Role | Rule |
|---|---|---|
| PortAudio capture callback | memcpy mic block → lock-free ring buffer | zero Python logic beyond copy |
| PortAudio playout callback | memcpy from output ring → device (silence on underrun) | zero Python logic beyond copy |
| **Audio pump thread (the 10ms clock)** | The heart. Every 10ms tick: (1) pop next 10ms playout frame from `PlayoutQueue` (or silence), push to output ring, *simultaneously* resample a copy 24k→16k and call `apm.process_reverse_stream()`; (2) pop 10ms mic frame from input ring, resample to 16k if needed, call `apm.process_stream()`; (3) push clean frame + current playhead sample count to asyncio via `loop.call_soon_threadsafe`; (4) every ~1s, recompute `set_stream_delay_ms(output_latency + input_latency)` from stream-reported latencies. | no allocation in steady state; preallocated buffers |
| asyncio main loop | state machine, WS server, ElevenLabs WS, TTS orchestration, detectors' feeders | all detector/STT inference dispatched to executor |
| ThreadPoolExecutor | Silero VAD (ONNX CPU), Porcupine, Smart Turn (ONNX CPU), faster-whisper (GPU, releases GIL), Kokoro synth | bounded queue, drop-oldest for detectors |

Mic and speakers are **different physical devices** on this machine (USB mic / Sound Blaster out), so no duplex stream — two independent streams with independent clocks. AEC3's delay estimator absorbs the drift; the pump's periodic `set_stream_delay_ms` keeps it in the estimator's search window.

### Sample-rate plan

- **Capture:** open input at the device's native rate in WASAPI shared mode (most robust against driver quirks), downsample to **16k mono** in the pump (soxr). 16k is what everything downstream wants: APM, Porcupine (512-sample frames), Silero (512-sample/32ms chunks), whisper, Smart Turn.
- **Playout:** **24k mono** end-to-end. ElevenLabs `pcm_24000`, Kokoro is natively 24k, ack clips stored 24k. Output stream opened at 24k shared mode (Windows engine resamples to device mix rate).
- **Reverse feed:** each 24k playout frame is copied and resampled 24k→16k (fixed 2:3 polyphase) before `process_reverse_stream()`. AEC runs entirely in the 16k domain.
- Detector re-chunking: 10ms/160-sample clean frames are accumulated into 512-sample blocks for Porcupine/Silero (they tick every 32ms).

### Device selection / hot-swap

- Config: substring match per direction (`input_device = "USB"`, `output_device = "Sound Blaster"`), with `earshot-engine devices` to list. Belt-and-suspenders: attempt Communications-category capture (see Risk 3) so Win11 Voice Clarity stacks under our APM.
- Hot-swap: a watcher polls the resolved device list every 2s and listens for stream error callbacks; on change/death it tears down both streams, calls PortAudio re-init (`sd._terminate()/_initialize()` — required, PortAudio caches the device list), rebuilds, resets APM state, emits `device_changed` event. Mid-utterance state is abandoned (turn is cancelled cleanly, brain notified).

---

## 2. Pipeline design

### The always-on mic chain

Unlike v1 (mic closed during TTS + 700ms cooldown — the half-duplex gate at `git show origin/factory-reset-backup-2026-07-08:variant-b-tauri/src-tauri/sidecar/earshot_sidecar.py` lines 788–809/928–942), **the mic chain never closes**. The state machine gates *interpretation* of clean frames, not their existence. Wake + VAD + an 8s pre-roll ring run in every state.

### Frame flow

```
mic (WASAPI shared, native rate) ──► capture cb ──► in-ring ─┐
                                                             │  AUDIO PUMP (10ms clock)
                                                             ▼
                              soxr→16k ──► APM.process_stream() ──► clean 16k frames ──► asyncio
                                              ▲                                            │
                     set_stream_delay_ms(in_lat+out_lat)                                   │
                                              │                                            ▼
speakers (24k shared) ◄── playout cb ◄── out-ring ◄── PlayoutQueue          re-chunk to 512-sample blocks
                                           │          (flushable,                          │
                                           │           playhead-tracked)     ┌────────────┼──────────────┐
                                           └─ copy → soxr 24k→16k            ▼            ▼              ▼
                                              → APM.process_reverse_stream() Porcupine   Silero VAD    8s pre-roll
                                                                             (always)    (always)       ring (always)
                                                                                           │
                                                                          endpoint machine + Smart Turn v3
                                                                                           │
                                                                              streaming STT (faster-whisper GPU)
TTS side:
 brain ──► say/say_delta ──► sentencer ──► voice router (policy + credit meter)
     ├──► ElevenLabs Flash v2.5 WS (pre-warmed, sync_alignment, flush, close_context) ─► 24k PCM + char alignment ─┐
     ├──► Kokoro-82M local (per-sentence, 24k PCM) ────────────────────────────────────────────────────────────────┤
     └──► ack clip cache (pre-synth WAV, 24k) ──────────────────────────────────────────────────────────────────────┴─► PlayoutQueue
```

### State machine

States (naming informed by variant-b-codex `lifecycle.rs` Lifecycle enum, collapsed for full-duplex):

```
IDLE ──wake fired──► LISTENING ──endpoint──► THINKING ──first TTS audio──► SPEAKING ──playout drained──► FOLLOWUP ──window expires──► IDLE
  ▲                      │                       │                            │                             │
  │                      │ no_speech_timeout     │ user speech (followup/     │ barge-in ──► LISTENING      │ VAD onset ──► LISTENING
  └──────────────────────┘   (8s) → IDLE         │  interrupt, brain decides) │ "hey earshot" → hard int.   │  (no wake needed)
                                                 └────────────────────────────┘
```

- **IDLE (wake-armed):** Porcupine on clean frames. Wake fires → transition LISTENING, and seed the STT buffer from the pre-roll ring starting ~300ms before the wake fire (Porcupine triggers at phrase *end*; this catches run-on commands like "hey earshot what's the weather" said in one breath).
- **LISTENING:** streaming STT active, partial transcripts emitted to UI. Endpointing (below) → THINKING; final transcript sent as `utterance`.
- **THINKING:** brain owns the turn. Mic still interpreted: user speech is transcribed and sent as `utterance{source: followup, interrupting: true}` — brain policy decides whether to abort/queue. Ack timer runs (§4).
- **SPEAKING:** full-duplex. Barge-in detector armed (§3). Porcupine also armed — "hey earshot" during playback is an unconditional hard interrupt.
- **FOLLOWUP:** playout fully drained → hold LISTENING-without-wake for `follow_up_ms` (default 7000, brain can tune via `set_policy`). VAD speech onset starts a new turn immediately (no wake phrase). Expiry → IDLE. Brain can send `end_session` to skip straight to IDLE.

### Endpointing policy (kills the old 1.5s tail)

Adapted from fleet-2 `VADCapture` (`earshot-refactor-fleet-2/.../earshot_sidecar.py:227-372` — pre-speech / in-speech / timeout states kept verbatim in spirit) with Smart Turn layered in:

1. In-speech: Silero prob ≥ 0.5 resets silence timer.
2. Silence ≥ **200ms** → run Smart Turn v3 on the last ≤8s of the utterance (ONNX CPU, ~15ms). Simultaneously kick a *speculative* final STT decode (§4).
3. Smart Turn "complete" ≥ 0.5 → **endpoint now** (~220ms after true end of speech).
4. "Incomplete" → keep listening; re-check at 400ms, 800ms, 1400ms of silence; **hard cap 2000ms** → endpoint regardless (never worse than v1's 1.5s+batch).
5. `no_speech_timeout_ms=8000` from LISTENING with no speech → cancel to IDLE (salvage default). `max_utterance_s=60` safety cap.

---

## 3. Barge-in semantics (precise)

### Detection (during SPEAKING only)

Input: **post-AEC clean frames**. Because residual echo leaks (open speakers across the room), detection is stricter than normal VAD:

- Silero threshold raised to **0.7** (vs 0.5 in LISTENING).
- **Debounce: sustained speech ≥ 250ms** — concretely, ≥ 6 of the last 8 Silero chunks (32ms each) above threshold.
- Energy guard: post-AEC RMS of the candidate must exceed the rolling noise floor (tracked during IDLE) by ≥ 6dB. This rejects AEC residual "breathing."
- The debounce window's audio is *not lost*: frames from onset are already in the pre-roll ring and are prepended to the STT buffer on trigger.
- Wake-word path bypasses all of this: Porcupine hit during SPEAKING = immediate hard interrupt (Porcupine is far more echo-robust than VAD).

### Cancellation cascade — exact ordering

On barge-in trigger at time T:

1. **Flush local playout (synchronous, <1ms):** clear `PlayoutQueue` and the output ring buffer. Snapshot `playhead = samples_played_of_current_utterance` and `device_remainder = frames still in device buffer (≈ output stream latency)`. Audible audio stops within one device period (~10–30ms). *This is first because it's the only step the user can hear.*
2. **Kill the producer:** ElevenLabs — send `close_context` for the active context on the multi-context WS (connection stays warm); Kokoro — cancel the synth task; sentencer — drop queued sentences. (Cascade shape lifted from variant-b-codex `AudioController.cancel_tts()` — `git show origin/factory-reset-backup-2026-07-08:variant-b-codex/src-tauri/sidecar/earshot_sidecar.py` lines 94–110 — adapted from process-kill to context-close.)
3. **Compute "words actually heard":** `heard_duration = (playhead − device_remainder) / 24000`. For ElevenLabs utterances, walk the accumulated `sync_alignment` char timeline; take chars with `start_time ≤ heard_duration − 60ms` (perception epsilon), truncate back to the last completed word boundary. For Kokoro utterances: per-sentence granularity — sentences fully played are "heard"; the in-flight sentence is estimated proportionally by `heard_samples_of_chunk / chunk_samples` mapped onto its text, truncated to word boundary.
4. **Notify brain:** `say_result{utterance_id, status: "interrupted", text_spoken: "<truncated text>", chars_spoken}` followed by `bargein{turn_id}`. Brain truncates the assistant message in its context to `text_spoken`.
5. **Transition SPEAKING → LISTENING**, STT buffer seeded from onset frames. Normal endpointing resumes.

Steps 1–2 complete inside ~20ms; 3–5 inside ~50ms.

### Ack-suppression case

User talks over an ack clip ("on it…"): step 1 only (flush the clip). **Do not** send `bargein`/interrupt to the brain — it is mid-tool-turn and has produced nothing to truncate. The new speech is endpointed normally and delivered as `utterance{source: followup, interrupting: true}`; the ack timer for this turn is permanently disarmed (no re-ack). If the brain's real reply later arrives while the user is still mid-sentence, engine holds it queued until LISTENING resolves.

### False-trigger recovery

If barge-in triggers but STT finalizes to empty/garbage (<0.25s speech or no text — salvage `too_short` guard, fleet-2 line 788): send `bargein_false{utterance_id}`; brain may re-issue the remainder (`say` with the untruncated tail). Engine keeps the unspoken tail text cached for 30s to make resume cheap.

---

## 4. Latency engineering

### Budget: end-of-speech → first audio, chat turns, target <1s

| Stage | Budget | How |
|---|---|---|
| Silence floor before endpoint check | 200ms | fixed hangover |
| Smart Turn v3 inference | 15–25ms | ONNX CPU, ~12ms model + overhead |
| Final STT decode | **~0ms marginal** (≤150ms worst) | *speculative decode* starts at 200ms-silence in parallel with Smart Turn; on "complete," the result is usually already in hand |
| Brain first speakable sentence | 300–700ms | brain's budget; engine requires streamed `say_delta` |
| Voice route + synth TTFB | Kokoro 150–300ms / EL Flash pre-warmed 150–250ms | first sentence only; WS pre-warmed at turn start, `chunk_length_schedule=[50,120,160,290]`, `flush:true` at sentence end |
| Playout prime | 30–60ms | 3–6 frames before unmuting queue |
| **Engine-controlled total** | **~400–650ms** | + brain's first-token time |

### Streaming STT on the GPU

`faster-whisper` with **large-v3-turbo, int8_float16, CUDA** (fits trivially in 16GB; utterance-length decode in 100–300ms). Pattern: **rolling full re-decode**, not LocalAgreement — buffer the utterance; every 600ms decode the whole buffer (`beam_size=1`, `condition_on_previous_text=False`, no `vad_filter` — we already gate) and emit a partial; at endpoint the speculative decode *is* the final. Utterances >25s: partials decode only the trailing 25s window; final decodes everything. Interface (`stt/base.py`): `start_utterance() / feed(frames) / on_partial(cb) / finalize() -> Transcript` — ElevenLabs Scribe v2 Realtime WS slots behind the same interface as the optional cloud fallback (never always-on).

### TTS tiering + credit conservation

- **Voice router** (`tts/router.py`): policy-driven, input = `voice_class` hint from brain (`ack | routine | presence`) + meter state + user mode. Modes: `tiered` (default: acks+routine→Kokoro, presence→ElevenLabs), `all_local`, `all_eleven_degrade` (ElevenLabs until soft cap, then degrade). Never hardcoded.
- **Credit meter** (`metering.py`): counts chars actually sent to ElevenLabs, persisted per-day/per-month (`%LOCALAPPDATA%\earshot2\meter.json`). Soft cap 80% of monthly (~160k chars) → presence-only; hard cap → all-Kokoro. Exposed as `meter` events to UI.
- **Ack clips:** pre-synthesized once via ElevenLabs in the product voice (~10 clips × ~30 chars, one-time), cached as 24k WAVs, played locally — zero runtime credits, zero TTFB. Ack policy: timer fires at ~900ms after `utterance` dispatch if no `say` has arrived AND brain hasn't sent explicit `ack`/`no_ack`; suppressed for turns the brain flags as chat-fast.
- **Sentencer** (`tts/sentencer.py`): splits `say_delta` stream at sentence punctuation, or at first comma/clause past 40 chars for the *first* chunk only (first-sentence-fast), then whole sentences.

---

## 5. Module/file plan — package `earshot_engine`

All bus message types frozen in `bus.py` first — that file is the inter-workstream contract.

```
engine/
  pyproject.toml                  # deps: sounddevice, numpy, soxr, onnxruntime, pvporcupine,
                                  #  faster-whisper, livekit (rtc), websockets, kokoro/misaki, elevenlabs
  earshot_engine/
    __main__.py        (~80)   CLI: run | doctor | devices | probe-aec | bench  (+ fleet-2 UTF-8 stdio fix)
    config.py          (~150)  dataclass/TOML config: devices, thresholds, router mode, ports
    bus.py             (~120)  typed events + frame dataclasses; asyncio pub/sub   ← CONTRACT, write first
    state.py           (~250)  session state machine (IDLE/LISTENING/THINKING/SPEAKING/FOLLOWUP)
    audio/
      duplex.py        (~400)  in/out streams, rings, 10ms pump thread, APM wiring, playhead
      apm.py           (~120)  livekit.rtc AudioProcessingModule wrapper, delay updater
      resample.py       (~60)  soxr wrappers (native→16k, 24k→16k)
      devices.py       (~150)  enumerate/select-by-substring, hot-swap watcher, PortAudio reinit
    detect/
      vad.py           (~100)  Silero v6 wrapper — ADAPTED from fleet-2 _SileroVAD (lines 180-224;
                               note: v4 h/c state → v5/v6 single state tensor, schema change required)
      wake.py          (~100)  Porcupine wrapper; threshold/cooldown/rate-limit logic LIFTED from
                               fleet-2 WakeListener (lines 387-500); openWakeWord fallback behind same interface
      smart_turn.py    (~120)  Smart Turn v3 ONNX (HF checkpoint), 8s window prep
      endpoint.py      (~200)  endpointing machine — ADAPTED from fleet-2 VADCapture (lines 227-372):
                               decoupled from sounddevice (frames via bus), Smart Turn gate added, 200ms floor
    stt/
      base.py           (~40)  STT interface (start/feed/partial/finalize)
      whisper_local.py (~200)  faster-whisper GPU, rolling re-decode partials, speculative final
      scribe_ws.py     (~150)  OPTIONAL ElevenLabs Scribe v2 Realtime (off by default)
    tts/
      base.py           (~60)  TTS interface; AlignedChunk (pcm, char_times) type
      eleven_ws.py     (~300)  Flash v2.5 multi-context WS: pre-warm, sync_alignment accumulation,
                               flush, close_context cancel; drain-accounting insight from fleet-2
                               speak_elevenlabs (lines 619-630) reborn as playhead math
      kokoro_local.py  (~150)  Kokoro-82M per-sentence synth (24k)
      router.py        (~150)  policy-driven voice routing + degrade ladder
      acks.py           (~80)  ack clip cache (one-time EL synth, local WAV playback)
      sentencer.py      (~80)  delta → sentence chunks, first-chunk-fast rule
    playout.py         (~150)  PlayoutQueue: 10ms framing, playhead tracking, flush-and-report;
                               chunked-write shape from variant-c tts.py Speaker loop, ring-based
    bargein.py         (~150)  detector (thresholds/debounce) + cancellation cascade (§3)
    server.py          (~250)  WS server: UI clients (+brain if split out), auth by localhost token
    metering.py         (~80)  char meter, persistence, caps
    doctor.py          (~200)  see below
  tools/
    aec_probe.py       LIFTED near-verbatim from variant-b-codex/src-tauri/sidecar/aec_probe.py
                       (backup branch), EXTENDED with --through-apm mode: run the same noise probe
                       with frames passed through APM and report residual correlation → direct
                       AEC-quality measurement. RUN FIRST on this machine, before any other work.
    record_fixture.py  capture labeled WAVs for the test corpus
  tests/
    fixtures/          recorded WAVs: clean speech, silence, TTS-leakage@volume, double-talk
    test_endpoint.py   synthetic VAD-prob sequences → assert endpoint timing/reasons
    test_bargein.py    fake clock + scripted frames → assert cascade order & playhead math
    test_alignment.py  recorded sync_alignment JSON → truncation correctness incl. word boundaries
    test_state.py      full state-machine transition table
    test_sentencer.py / test_router.py / test_meter.py
```

Total new code ≈ 3.5–4k LOC. **What is explicitly NOT salvaged:** the half-duplex mute gate (`_mute_begin`/`_is_muted`) — it is the documented failure mode — but it survives as the config escape hatch `audio.half_duplex = true` (last rung of the AEC ladder, per backup-branch `AEC.md`).

### `earshot-engine doctor`

Checks, each with pass/warn/fail + remedy text: device enumeration & selected-device open test (16k/24k); Porcupine key + `.ppn` load; CUDA visible + ctranslate2 GPU load + 1s test decode; Silero/Smart Turn ONNX load; livekit APM import + 100-frame process test; Kokoro model + G2P; ElevenLabs key + WS handshake + remaining-quota fetch; meter file writable; `--aec` runs the extended probe (raw leakage vs post-APM residual) and prints the ladder verdict.

### Test strategy

Unit tests are all fixture/fake-clock driven — no live audio in CI. The endpoint and barge-in machines take injected frame+probability sequences (this is why `endpoint.py`/`bargein.py` are decoupled from sounddevice). Live validation = `doctor --aec` + `bench` (per-stage latency table with synthetic input) + a scripted `smoke` mode that plays a fixture through the speakers and asserts wake→listen→endpoint on this machine.

---

## 6. Risk register (this machine)

| # | Risk | Likelihood | Fallback ladder |
|---|---|---|---|
| 1 | **AEC quality**: across-the-room open speakers, mic and output on *different clock domains* (USB mic vs Sound Blaster), reverberant room. AEC3 delay estimator may hunt; residual echo trips barge-in VAD. | High — make-or-break | (a) `probe-aec --through-apm` FIRST; (b) tune `set_stream_delay_ms` from measured latencies at 1Hz; (c) raise barge-in threshold/debounce (config-exposed); (d) *duck mode*: −8dB TTS gain while VAD tentatively above threshold; (e) last rung: `half_duplex=true` mute gate (still better than v1 — everything else is faster) |
| 2 | **GPU whisper on Blackwell (sm_120)**: ctranslate2 CUDA wheels + cuDNN 9 version skew; fresh venv. | Medium | Pin `ctranslate2>=4.6` + `nvidia-cublas-cu12`/`nvidia-cudnn-cu12` wheels; `doctor` does a real GPU decode; fallback 1: `small.en int8` CPU (adds ~300–500ms, proven in salvage at base.en); fallback 2: Scribe v2 Realtime (paid, optional) |
| 3 | **Communications-mode capture not settable**: sounddevice/PortAudio does not expose WASAPI stream category, so Win11 Voice Clarity may never engage on our stream. | High (API gap is real) | Treat OS AEC as bonus only — APM is primary by design. Optional later: ctypes `IAudioClient2.SetClientProperties` shim or setting the mic as Default Communications Device; `doctor --aec` A/B-measures whether any OS AEC is active |
| 4 | **Porcupine**: free tier requires online activation + periodic license re-validation; custom "hey earshot" `.ppn` trained per-platform in the Picovoice console; user must create the account. | Medium | `wake.py` is an interface: fallback impl = openWakeWord `hey_jarvis` — proven on this exact machine in salvage (fleet-2 lines 387–500), models auto-download solved there. Ship both; config selects |
| 5 | **sounddevice/WASAPI quirks**: 16k open failure on some drivers, PortAudio's stale device list on hot-plug, GC pauses causing callback underruns, four candidate mics confusing default selection. | Medium | Open at native rate + soxr (never ask the driver for 16k); memcpy-only callbacks + preallocated buffers; explicit substring device config, never "default"; hot-swap watcher does full PortAudio reinit; underrun counter in `bench`/status events |
| 6 | **Kokoro on Windows**: misaki/espeak-ng G2P install friction. | Low-Med | Piper path salvageable from variant-c `tts.py::Speaker` (streaming, interruptible, proven); SAPI as absolute last resort (salvage `speak_system`) |

---

## 7. Interfaces (engine ↔ brain ↔ UI)

Engine→brain events: `utterance {turn_id, text, lang, source: wake|followup|bargein, interrupting}`, `bargein {turn_id}`, `bargein_false {utterance_id}`, `say_result {utterance_id, status: completed|interrupted, text_spoken, chars_spoken}`, `state {state, since}`.
Brain→engine: `say {utterance_id, turn_id, voice_class: ack|routine|presence}` + `say_delta {utterance_id, delta}` + `say_end {utterance_id}` (streamed — required for latency), `cancel_say`, `ack {turn_id}` / `no_ack {turn_id}`, `set_policy {router_mode, follow_up_ms, ack_delay_ms, ...}`, `end_session`.
**Hard requirements on brain:** stream text deltas (don't batch), classify `voice_class` per utterance, truncate its assistant context using `text_spoken` on interrupt, tolerate `utterance{interrupting:true}` mid-turn.

UI (WS client, read-mostly): subscribes `state`, `vu {rms, vad}` (~10-30Hz), `partial_transcript`, `meter`, `device_changed`, `doctor_report`. Sends: `set_config`, `pause`/`resume`. **The UI must never open audio devices** (Electron AEC disqualification stands — all audio is engine-owned).

## 8. Build order (parallelizable after M1)

- **M0** (0.5d, blocks all): repo scaffold, `bus.py` + `config.py` contracts.
- **M1 — go/no-go gate:** `tools/aec_probe.py --through-apm` + `audio/` package. If post-APM residual is bad, we learn it in day 2, not week 3, and pivot down the ladder.
- Then four parallel workstreams: **A** audio core polish (`duplex/playout/devices`), **B** detection (`vad/wake/smart_turn/endpoint`), **C** TTS (`eleven_ws/kokoro/router/acks/sentencer/metering`), **D** orchestration (`state/bargein/server/doctor` + tests). Integration: B+C meet A's frame bus; D wires the cascade last.

## Key salvage files

- `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-refactor-fleet-2\src-tauri\sidecar\earshot_sidecar.py` — VADCapture 227–372, WakeListener 387–500, ElevenLabs drain-wait 619–630, Windows stdio fixes 922–965
- `C:\Users\gabeb\projects\earshot-archive\earshot` → `git show origin/factory-reset-backup-2026-07-08:variant-b-codex/src-tauri/sidecar/aec_probe.py` (lift verbatim, extend with --through-apm; run first)
- `C:\Users\gabeb\projects\earshot-archive\earshot` → `git show origin/factory-reset-backup-2026-07-08:variant-b-codex/src-tauri/sidecar/earshot_sidecar.py` (AudioController cancel cascade, lines 59–110)
- `C:\Users\gabeb\projects\earshot-archive\earshot` → `git show origin/factory-reset-backup-2026-07-08:variant-c-python/src/earshot/tts.py` (streaming interruptible playback loop shape)
- `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-refactor-fleet-4\src-tauri\sidecar\earshot_sidecar.py` (minimal protocol reference)
