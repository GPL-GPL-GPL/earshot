# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "numpy>=1.26",
#   "sounddevice>=0.4.7",
#   "livekit>=1.0",
# ]
# ///
"""
Speaker-to-mic echo leakage probe for Earshot v2 — the W0 AEC go/no-go tool.

Lifted from v1 variant-b-codex (`git show
origin/factory-reset-backup-2026-07-08:variant-b-codex/src-tauri/sidecar/aec_probe.py`
in ~/projects/earshot-archive/earshot) and extended with `--through-apm`.

Two modes:

  RAW (default) — the original v1 measurement, near-verbatim: play a known
  reference burst (seeded noise, or a chirp with --signal chirp) through the
  speakers while recording the mic in one synchronized duplex stream
  (sd.playrec). Reports leakage level over the room baseline, best delay
  estimate, and reference<->capture correlation.

  --through-apm — the W0 go/no-go extension. Mirrors the runtime engine
  topology from docs/design/engine.md: two independent streams (mic in,
  speakers out, potentially different clock domains), a pump that feeds every
  10ms playout frame to livekit.rtc AudioProcessingModule
  process_reverse_stream() and every 10ms mic frame through process_stream()
  (echo_cancellation=True), with set_stream_delay_ms() refreshed ~1Hz from the
  streams' reported latencies. Both the RAW mic frames and the POST-APM frames
  are kept from the same acoustic event, so the report is a direct
  apples-to-apples echo-reduction measurement: raw leakage vs post-APM
  residual (ERLE dB), residual correlation, and delay-estimate stability
  across 500ms windows.

livekit import note (verified 2026-07-12, livekit pip package v1.x): the APM
lives at `livekit.rtc.AudioProcessingModule` exactly as designed —
constructor kwargs echo_cancellation/noise_suppression/high_pass_filter/
auto_gain_control, frames are int16 `livekit.rtc.AudioFrame`s that MUST be
exactly 10ms, processed in place.

Run (isolated env, no project venv needed):
    uv run engine/tools/aec_probe.py --list
    uv run engine/tools/aec_probe.py
    uv run engine/tools/aec_probe.py --through-apm
    uv run engine/tools/aec_probe.py --through-apm --in USB --out "Sound Blaster"

This is a measurement tool, not runtime AEC. It plays an audible ~2-3s burst
through the real speakers — that is the point.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import queue
import sys
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import sounddevice as sd  # type: ignore

FRAME_MS = 10
APM_RATES = (8000, 16000, 32000, 48000)  # WebRTC APM accepted sample rates


# ---------------------------------------------------------------------------
# Signal + math helpers (rms/db_ratio/make_reference lifted from v1)
# ---------------------------------------------------------------------------

def rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples.astype(np.float64)))))


def db_ratio(value: float, reference: float) -> float:
    if value <= 0 or reference <= 0:
        return -120.0
    return float(20.0 * math.log10(value / reference))


def _shape(samples: np.ndarray, sample_rate: int, volume: float) -> np.ndarray:
    """RMS-normalize to `volume`, apply 40ms edge ramps, clip."""
    samples = samples.astype(np.float32)
    samples -= float(np.mean(samples))
    current_rms = rms(samples)
    if current_rms > 0:
        samples = samples * (volume / current_rms)
    ramp_len = max(1, int(sample_rate * 0.04))
    ramp = np.linspace(0.0, 1.0, ramp_len, dtype=np.float32)
    samples[:ramp_len] *= ramp
    samples[-ramp_len:] *= ramp[::-1]
    return np.clip(samples, -0.95, 0.95).astype(np.float32)


def make_reference(sample_rate: int, seconds: float, volume: float, signal: str) -> np.ndarray:
    n = int(sample_rate * seconds)
    if signal == "chirp":
        t = np.arange(n, dtype=np.float64) / sample_rate
        f0, f1 = 200.0, min(4000.0, sample_rate / 2 * 0.9)
        phase = 2.0 * np.pi * (f0 * t + (f1 - f0) * t * t / (2.0 * seconds))
        raw = np.sin(phase)
    else:  # seeded noise — the original v1 reference
        rng = np.random.default_rng(1729)
        raw = rng.normal(0.0, 1.0, n)
    return _shape(raw, sample_rate, volume)


def xcorr_best_delay(
    reference: np.ndarray,
    captured: np.ndarray,
    sample_rate: int,
    min_delay_ms: float,
    max_delay_ms: float,
) -> dict[str, float]:
    """FFT cross-correlation; exact normalized corr + gain at the best lag.

    Same measurement as v1's stepped best_delay (dot-product corr/gain), just
    computed at 1-sample resolution via FFT. Negative lags allowed (capture
    stream epoch later than reference epoch — e.g. slow-starting USB mics).
    """
    ref = reference.astype(np.float64) - float(np.mean(reference))
    cap = captured.astype(np.float64) - float(np.mean(captured))
    lo = max(-(len(ref) - sample_rate // 2), int(sample_rate * min_delay_ms / 1000))
    hi = min(len(cap) - sample_rate // 2, int(sample_rate * max_delay_ms / 1000))
    if hi <= lo:
        return {"delay_ms": 0.0, "correlation": 0.0, "gain": 0.0}

    nfft = 1 << int(np.ceil(np.log2(len(cap) + len(ref))))
    # c[k] = sum_i ref[i] * cap[i + k]; negative k wraps circularly
    corr_full = np.fft.irfft(
        np.conj(np.fft.rfft(ref, nfft)) * np.fft.rfft(cap, nfft), nfft
    )
    lags = np.arange(lo, hi + 1)
    k = int(lags[np.argmax(np.abs(corr_full[lags % nfft]))])

    if k >= 0:
        x = ref[: min(len(ref), len(cap) - k)]
        y = cap[k : k + len(x)]
    else:
        y = cap[: min(len(cap), len(ref) + k)]
        x = ref[-k : -k + len(y)]
    x_energy = float(np.dot(x, x))
    y_energy = float(np.dot(y, y))
    if x_energy <= 0 or y_energy <= 0:
        return {"delay_ms": k * 1000.0 / sample_rate, "correlation": 0.0, "gain": 0.0}
    dot = float(np.dot(x, y))
    return {
        "delay_ms": k * 1000.0 / sample_rate,
        "correlation": dot / math.sqrt(x_energy * y_energy),
        "gain": dot / x_energy,
    }


def windowed_delays(
    reference: np.ndarray,
    captured: np.ndarray,
    sample_rate: int,
    center_delay_ms: float,
    window_s: float = 0.5,
    search_ms: float = 15.0,
) -> list[dict[str, float]]:
    """Per-window delay/corr around a known coarse delay — stability measure."""
    win = int(window_s * sample_rate)
    search = int(search_ms * sample_rate / 1000)
    d0 = int(center_delay_ms * sample_rate / 1000)
    out: list[dict[str, float]] = []
    start = 0
    while start + win <= len(reference):
        ref_w = (reference[start : start + win]).astype(np.float64)
        ref_w -= ref_w.mean()
        cap_lo = start + d0 - search
        cap_hi = start + d0 + search + win
        if cap_lo < 0 or cap_hi > len(captured):
            start += win
            continue
        cap_seg = captured[cap_lo:cap_hi].astype(np.float64)
        cap_seg -= cap_seg.mean()
        c = np.correlate(cap_seg, ref_w, mode="valid")  # lag axis: d0-search..d0+search
        k = int(np.argmax(np.abs(c)))
        y = cap_seg[k : k + win]
        denom = math.sqrt(float(np.dot(ref_w, ref_w)) * float(np.dot(y, y)))
        corr = float(c[k]) / denom if denom > 0 else 0.0
        out.append(
            {
                "t_s": round(start / sample_rate, 2),
                "delay_ms": (d0 - search + k) * 1000.0 / sample_rate,
                "correlation": corr,
            }
        )
        start += win
    return out


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

def list_devices() -> None:
    default_in, default_out = sd.default.device
    hostapis = sd.query_hostapis()
    print(f"{'idx':>4}  {'in':>3} {'out':>3}  {'rate':>7}  hostapi              name")
    for idx, dev in enumerate(sd.query_devices()):
        marks = ""
        if idx == default_in:
            marks += " [default in]"
        if idx == default_out:
            marks += " [default out]"
        ha = hostapis[dev["hostapi"]]["name"]
        print(
            f"{idx:>4}  {dev['max_input_channels']:>3} {dev['max_output_channels']:>3}"
            f"  {int(dev['default_samplerate']):>7}  {ha:<20} {dev['name']}{marks}"
        )


def resolve_device(spec: str | None, kind: str) -> int | None:
    """Resolve --in/--out: None = system default, integer = index, else
    case-insensitive name substring (WASAPI matches preferred)."""
    if spec is None:
        return None
    chan_key = "max_input_channels" if kind == "input" else "max_output_channels"
    devices = sd.query_devices()
    if spec.strip().lstrip("-").isdigit():
        idx = int(spec)
        if 0 <= idx < len(devices) and devices[idx][chan_key] > 0:
            return idx
        raise SystemExit(f"device index {idx} is not a usable {kind} device")
    hostapis = sd.query_hostapis()
    matches = [
        i
        for i, d in enumerate(devices)
        if d[chan_key] > 0 and spec.lower() in d["name"].lower()
    ]
    if not matches:
        raise SystemExit(f"no {kind} device matching {spec!r} (use --list)")
    wasapi = [i for i in matches if "WASAPI" in hostapis[devices[i]["hostapi"]]["name"]]
    chosen = (wasapi or matches)[0]
    if len(matches) > 1:
        names = ", ".join(f"{i}:{devices[i]['name']}" for i in matches)
        print(f"note: {kind} {spec!r} matched multiple ({names}); using {chosen}", file=sys.stderr)
    return chosen


def extra_settings_for(dev: int | None) -> Any:
    """WASAPI shared-mode auto-convert, so a 16k stream opens on devices whose
    mix rate is 44.1/48k (PaErrorCode -9997 otherwise). None for other APIs."""
    if dev is None:
        return None
    hostapis = sd.query_hostapis()
    if "WASAPI" in hostapis[sd.query_devices(dev)["hostapi"]]["name"]:
        return sd.WasapiSettings(auto_convert=True)
    return None


def resolved_pair(in_dev: int | None, out_dev: int | None) -> tuple[int, int] | None:
    """(input, output) index pair for duplex playrec; None = both defaults."""
    if in_dev is None and out_dev is None:
        return None
    default_in, default_out = sd.default.device
    return (
        in_dev if in_dev is not None else default_in,
        out_dev if out_dev is not None else default_out,
    )


# ---------------------------------------------------------------------------
# RAW mode — lifted v1 probe (synchronized duplex playrec)
# ---------------------------------------------------------------------------

def record_baseline(sample_rate: int, seconds: float, in_dev: int | None) -> np.ndarray:
    # Record 0.5s extra and drop the head: slow-starting USB mics deliver
    # silence/garbage for the first few hundred ms, which would understate the
    # room noise floor and inflate every "over baseline" figure.
    warmup = int(sample_rate * 0.5)
    recording = sd.rec(
        int(sample_rate * seconds) + warmup,
        samplerate=sample_rate,
        channels=1,
        dtype="float32",
        device=in_dev,
        extra_settings=extra_settings_for(in_dev),
    )
    sd.wait()
    return np.asarray(recording[warmup:, 0], dtype=np.float32)


def raw_verdict(correlation: float, playback_over_baseline_db: float, echo_gain_db: float) -> str:
    # lifted verbatim from v1
    if abs(correlation) >= 0.35 and echo_gain_db > -28:
        return "high echo risk"
    if abs(correlation) >= 0.2 and playback_over_baseline_db > 8:
        return "moderate echo risk"
    return "low echo risk"


def run_raw(args: argparse.Namespace, in_dev: int | None, out_dev: int | None) -> dict[str, Any]:
    sr = args.sample_rate
    reference = make_reference(sr, args.seconds, args.volume, args.signal)
    print("Recording room baseline...", flush=True)
    baseline = record_baseline(sr, args.baseline_seconds, in_dev)
    print("Playing reference and recording microphone (audible burst)...", flush=True)
    recording = sd.playrec(
        reference.reshape(-1, 1),
        samplerate=sr,
        channels=1,
        dtype="float32",
        device=resolved_pair(in_dev, out_dev),
        extra_settings=(
            None
            if in_dev is None and out_dev is None
            else (extra_settings_for(in_dev), extra_settings_for(out_dev))
        ),
    )
    sd.wait()
    captured = np.asarray(recording[:, 0], dtype=np.float32)

    delay = xcorr_best_delay(reference, captured, sr, 0.0, args.max_delay_ms)
    baseline_rms = rms(baseline)
    captured_rms = rms(captured)
    echo_gain_db = db_ratio(abs(delay["gain"]), 1.0)
    playback_over_baseline_db = db_ratio(captured_rms, baseline_rms)
    stability = windowed_delays(reference, captured, sr, delay["delay_ms"])

    return {
        "mode": "raw",
        "sample_rate": sr,
        "seconds": args.seconds,
        "volume": args.volume,
        "signal": args.signal,
        "baseline_rms": baseline_rms,
        "captured_rms": captured_rms,
        "playback_over_baseline_db": playback_over_baseline_db,
        "best_delay_ms": delay["delay_ms"],
        "correlation": delay["correlation"],
        "estimated_echo_gain_db": echo_gain_db,
        "delay_windows": stability,
        "verdict": raw_verdict(delay["correlation"], playback_over_baseline_db, echo_gain_db),
        "input_device": str(sd.query_devices(in_dev, kind=None if in_dev is not None else "input")["name"]),
        "output_device": str(sd.query_devices(out_dev, kind=None if out_dev is not None else "output")["name"]),
    }


# ---------------------------------------------------------------------------
# --through-apm mode — runtime-topology probe
# ---------------------------------------------------------------------------

class Chunker:
    """Rebuffer arbitrary callback block sizes into exact 10ms frames."""

    def __init__(self, frame_samples: int) -> None:
        self.frame = frame_samples
        self.buf = np.empty(0, dtype=np.int16)

    def push(self, block: np.ndarray) -> list[np.ndarray]:
        self.buf = np.concatenate([self.buf, block])
        out = []
        while len(self.buf) >= self.frame:
            out.append(self.buf[: self.frame].copy())
            self.buf = self.buf[self.frame :]
        return out


def dump_wav(path: Path, samples_f32: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes((np.clip(samples_f32, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes())


def apm_verdict(erle_db: float, residual_over_baseline_db: float, residual_corr: float) -> str:
    """Map to the fallback ladder in docs/design/engine.md risk 1."""
    if residual_over_baseline_db <= 3.0 and abs(residual_corr) < 0.10:
        return "APM sufficient — residual at/near room noise floor; plain thresholds should hold"
    if erle_db >= 15.0 and abs(residual_corr) < 0.25:
        return "APM largely sufficient — residual audible to the algorithm; use raised barge-in thresholds (ladder rung c)"
    if erle_db >= 8.0:
        return "marginal — expect barge-in false triggers; plan duck mode -8dB (ladder rung d)"
    return "poor — duck mode required, half-duplex fallback (ladder rung e) is a live possibility"


def run_apm(args: argparse.Namespace, in_dev: int | None, out_dev: int | None) -> dict[str, Any]:
    try:
        from livekit import rtc  # noqa: PLC0415 — lazy: raw mode must work without it
    except ImportError as exc:
        raise SystemExit(
            f"livekit.rtc import failed ({exc}). The APM ships in the 'livekit' pip "
            "package as livekit.rtc.AudioProcessingModule (verified v1.x)."
        ) from exc

    sr = args.sample_rate
    if sr not in APM_RATES:
        raise SystemExit(f"--through-apm requires --sample-rate in {APM_RATES} (WebRTC APM frame rates)")
    frame = sr * FRAME_MS // 1000

    reference = make_reference(sr, args.seconds, args.volume, args.signal)
    print("Recording room baseline...", flush=True)
    baseline = record_baseline(sr, args.baseline_seconds, in_dev)

    # Played timeline: 300ms silent pre-roll (both pipelines flowing before
    # signal onset, like the always-on runtime pump) + reference + 500ms tail
    # so the delayed echo lands inside the capture.
    pre = int(0.3 * sr) // frame * frame
    tail = int(0.5 * sr) // frame * frame
    sig_i16 = (reference * 32767.0).astype(np.int16)
    pad = (-len(sig_i16)) % frame
    if pad:
        sig_i16 = np.concatenate([sig_i16, np.zeros(pad, np.int16)])
    timeline = np.concatenate([np.zeros(pre, np.int16), sig_i16, np.zeros(tail, np.int16)])
    total_frames = len(timeline) // frame

    apm = rtc.AudioProcessingModule(echo_cancellation=True)

    played_q: queue.Queue[np.ndarray] = queue.Queue()
    capt_q: queue.Queue[np.ndarray] = queue.Queue()
    out_done = False
    cb_status: list[str] = []
    first_in_cb: list[float] = []
    first_out_cb: list[float] = []

    def out_cb(outdata: np.ndarray, frames: int, _time, status) -> None:
        nonlocal out_done
        if not first_out_cb:
            first_out_cb.append(time.monotonic())
        if status:
            cb_status.append(f"out:{status}")
        start = out_cb.pos  # type: ignore[attr-defined]
        chunk = timeline[start : start + frames]
        outdata[: len(chunk), 0] = chunk
        if len(chunk) < frames:
            outdata[len(chunk) :, 0] = 0
        played_q.put(chunk.copy())
        out_cb.pos = start + frames  # type: ignore[attr-defined]
        if out_cb.pos >= len(timeline):  # type: ignore[attr-defined]
            out_done = True
            raise sd.CallbackStop

    out_cb.pos = 0  # type: ignore[attr-defined]

    def in_cb(indata: np.ndarray, _frames: int, _time, status) -> None:
        if not first_in_cb:
            first_in_cb.append(time.monotonic())
        if status:
            cb_status.append(f"in:{status}")
        capt_q.put(indata[:, 0].copy())

    def to_frame(block: np.ndarray) -> "rtc.AudioFrame":
        return rtc.AudioFrame(
            data=block.tobytes(), sample_rate=sr, num_channels=1, samples_per_channel=len(block)
        )

    raw_frames: list[np.ndarray] = []
    post_frames: list[np.ndarray] = []
    played_chunker, capt_chunker = Chunker(frame), Chunker(frame)
    delay_hints: list[int] = []

    print("Playing reference and recording through APM (audible burst)...", flush=True)
    # blocksize=0 (default) lets PortAudio pick a robust host block size; the
    # Chunkers cut exact 10ms frames for the APM either way.
    in_stream = sd.InputStream(
        samplerate=sr, device=in_dev, channels=1, dtype="int16", blocksize=args.blocksize,
        callback=in_cb, extra_settings=extra_settings_for(in_dev),
    )
    out_stream = sd.OutputStream(
        samplerate=sr, device=out_dev, channels=1, dtype="int16", blocksize=args.blocksize,
        callback=out_cb, extra_settings=extra_settings_for(out_dev),
    )
    # Capture well past the played timeline: slow-starting mics (the Creative
    # webcam mic needs ~0.6s after start before it produces samples — measured
    # on this machine) shift the whole echo late in the capture index space.
    capture_target = total_frames + 300  # +3s tail
    t_in_start = time.monotonic()
    try:
        in_stream.start()
        # Warm up the input BEFORE starting playout, so the capture epoch
        # precedes the playout epoch and the echo lands fully inside the
        # capture. (Without this the index lag goes negative and the tail of
        # the burst is lost.)
        warm_deadline = time.monotonic() + 5.0
        while not first_in_cb and time.monotonic() < warm_deadline:
            time.sleep(0.01)
        input_warmup_ms = ((first_in_cb[0] - t_in_start) * 1000.0) if first_in_cb else None
        if not first_in_cb:
            cb_status.append("in:no frames within 5s of start")
        out_stream.start()

        in_lat = float(in_stream.latency)
        out_lat = float(out_stream.latency)

        def refresh_delay() -> None:
            hint = int(round((in_lat + out_lat) * 1000.0))
            apm.set_stream_delay_ms(hint)
            delay_hints.append(hint)

        refresh_delay()
        deadline = time.monotonic() + capture_target * FRAME_MS / 1000.0 + 10.0
        last_hint = time.monotonic()
        # The pump: hardware-paced 10ms frames. Reverse (playout) side first,
        # then the mic side — the same ordering as the runtime audio pump.
        while len(raw_frames) < capture_target:
            if time.monotonic() > deadline:
                cb_status.append("pump:timeout waiting for capture frames")
                break
            try:
                block = played_q.get(timeout=0.05)
                for fblock in played_chunker.push(block):
                    apm.process_reverse_stream(to_frame(fblock))
            except queue.Empty:
                pass
            while len(raw_frames) < capture_target:
                try:
                    block = capt_q.get_nowait()
                except queue.Empty:
                    break
                for fblock in capt_chunker.push(block):
                    raw_frames.append(fblock)
                    af = to_frame(fblock)
                    apm.process_stream(af)
                    post_frames.append(np.frombuffer(bytes(af.data), dtype=np.int16))
            if time.monotonic() - last_hint >= 1.0:
                refresh_delay()
                last_hint = time.monotonic()
    finally:
        for s in (in_stream, out_stream):
            try:
                s.stop()
                s.close()
            except Exception:  # noqa: BLE001 — best-effort teardown
                pass

    raw = np.concatenate(raw_frames).astype(np.float32) / 32768.0
    post = np.concatenate(post_frames).astype(np.float32) / 32768.0

    if args.dump:
        dump_dir = Path(args.dump)
        dump_wav(dump_dir / "baseline.wav", baseline, sr)
        dump_wav(dump_dir / "played.wav", timeline.astype(np.float32) / 32768.0, sr)
        dump_wav(dump_dir / "raw.wav", raw, sr)
        dump_wav(dump_dir / "post.wav", post, sr)
        print(f"dumped WAVs to {dump_dir}", flush=True)

    # --- analysis ---------------------------------------------------------
    # Coarse index lag of the echo in the raw capture, relative to the played
    # timeline. NOTE: two independent streams → this includes the stream
    # start gap (input warmed up first) in addition to render latency +
    # acoustic path, so it is NOT the AEC path delay; use it for alignment
    # and drift, and the per-window trace for stability.
    delay = xcorr_best_delay(
        timeline.astype(np.float32) / 32768.0, raw, sr, -1000.0, max(3000.0, args.max_delay_ms)
    )
    d_samples = int(delay["delay_ms"] * sr / 1000)

    sig_start, sig_len = pre, len(sig_i16)
    conv_skip = int(args.convergence_skip * sr)
    ref_f = timeline.astype(np.float32) / 32768.0

    def span(x: np.ndarray, start: int, length: int) -> np.ndarray:
        return x[max(0, start) : min(len(x), start + length)]

    # full echo span in the capture (skip 250ms onset ramp)
    ramp = int(0.25 * sr)
    raw_full = span(raw, sig_start + d_samples + ramp, sig_len - ramp)
    post_full = span(post, sig_start + d_samples + ramp, sig_len - ramp)
    # converged span (APM given `convergence_skip` seconds to adapt)
    raw_conv = span(raw, sig_start + d_samples + conv_skip, sig_len - conv_skip)
    post_conv = span(post, sig_start + d_samples + conv_skip, sig_len - conv_skip)

    baseline_rms = rms(baseline)
    raw_rms_conv, post_rms_conv = rms(raw_conv), rms(post_conv)
    erle_full = db_ratio(rms(raw_full), rms(post_full))
    erle_conv = db_ratio(raw_rms_conv, post_rms_conv)

    # residual coherence with the reference over the converged span
    ref_conv = span(ref_f, sig_start + conv_skip, sig_len - conv_skip)
    res = xcorr_best_delay(
        ref_conv, post[sig_start + conv_skip :], sr,
        delay["delay_ms"] - 20, delay["delay_ms"] + 20,
    )
    raw_stability = windowed_delays(ref_f[sig_start : sig_start + sig_len], raw[sig_start:], sr, delay["delay_ms"])
    # stability over windows where the matched filter actually locked
    # (|corr| >= 0.15) — unlocked windows are estimator noise, not drift
    delays = [w["delay_ms"] for w in raw_stability if abs(w["correlation"]) >= 0.15]

    raw_over_baseline = db_ratio(raw_rms_conv, baseline_rms)
    residual_over_baseline = db_ratio(post_rms_conv, baseline_rms)

    return {
        "mode": "through-apm",
        "livekit_version": importlib.metadata.version("livekit"),
        "sample_rate": sr,
        "seconds": args.seconds,
        "volume": args.volume,
        "signal": args.signal,
        "input_device": str(sd.query_devices(in_dev, kind=None if in_dev is not None else "input")["name"]),
        "output_device": str(sd.query_devices(out_dev, kind=None if out_dev is not None else "output")["name"]),
        "stream_latency_ms": {"input": in_lat * 1000.0, "output": out_lat * 1000.0},
        "apm_delay_hint_ms": delay_hints[-1] if delay_hints else None,
        "input_warmup_ms": input_warmup_ms,
        "start_skew_cb_ms": (
            (first_out_cb[0] - first_in_cb[0]) * 1000.0 if first_in_cb and first_out_cb else None
        ),
        "baseline_rms": baseline_rms,
        "raw_rms_converged": raw_rms_conv,
        "post_rms_converged": post_rms_conv,
        "raw_over_baseline_db": raw_over_baseline,
        "residual_over_baseline_db": residual_over_baseline,
        "erle_full_db": erle_full,
        "erle_converged_db": erle_conv,
        "raw_correlation": delay["correlation"],
        "residual_correlation": res["correlation"],
        "measured_delay_ms": delay["delay_ms"],
        "delay_windows": raw_stability,
        "locked_windows": len(delays),
        "delay_spread_ms": (max(delays) - min(delays)) if delays else None,
        "delay_std_ms": float(np.std(delays)) if delays else None,
        "callback_issues": cb_status,
        "verdict": apm_verdict(erle_conv, residual_over_baseline, res["correlation"]),
    }


# ---------------------------------------------------------------------------


def print_human(result: dict[str, Any]) -> None:
    print()
    if result["mode"] == "raw":
        print("AEC leakage probe (raw — no processing)")
        print(f"  in : {result['input_device']}")
        print(f"  out: {result['output_device']}")
        print(f"  verdict: {result['verdict']}")
        print(f"  baseline RMS: {result['baseline_rms']:.6f}")
        print(f"  captured RMS: {result['captured_rms']:.6f}")
        print(f"  playback over baseline: {result['playback_over_baseline_db']:.1f} dB")
        print(f"  best delay: {result['best_delay_ms']:.1f} ms")
        print(f"  correlation: {result['correlation']:.3f}")
        print(f"  estimated echo gain: {result['estimated_echo_gain_db']:.1f} dB")
    else:
        print("AEC probe — through livekit.rtc APM (echo_cancellation=True)")
        print(f"  in : {result['input_device']}")
        print(f"  out: {result['output_device']}")
        print(f"  verdict: {result['verdict']}")
        print(f"  baseline RMS: {result['baseline_rms']:.6f}")
        print(f"  raw echo over baseline:      {result['raw_over_baseline_db']:.1f} dB")
        print(f"  post-APM residual over base: {result['residual_over_baseline_db']:.1f} dB")
        print(f"  echo reduction (ERLE) full/converged: "
              f"{result['erle_full_db']:.1f} / {result['erle_converged_db']:.1f} dB")
        print(f"  correlation raw -> residual: {result['raw_correlation']:.3f} -> "
              f"{result['residual_correlation']:.3f}")
        print(f"  measured index lag: {result['measured_delay_ms']:.1f} ms "
              f"(incl. stream start gap; APM hint {result['apm_delay_hint_ms']} ms; "
              f"stream latencies in {result['stream_latency_ms']['input']:.0f} / "
              f"out {result['stream_latency_ms']['output']:.0f} ms; "
              f"input warmup {result['input_warmup_ms']:.0f} ms)"
              if result["input_warmup_ms"] is not None else
              f"  measured index lag: {result['measured_delay_ms']:.1f} ms")
        if result["delay_std_ms"] is not None:
            print(f"  delay stability: spread {result['delay_spread_ms']:.1f} ms, "
                  f"std {result['delay_std_ms']:.2f} ms over {result['locked_windows']}/"
                  f"{len(result['delay_windows'])} locked windows")
        if result["callback_issues"]:
            print(f"  callback issues: {result['callback_issues']}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure speaker-to-mic echo leakage, raw or through WebRTC APM.")
    parser.add_argument("--list", action="store_true", help="List audio devices and exit.")
    parser.add_argument("--in", dest="in_dev", default=None, metavar="SUBSTR",
                        help="Input device: name substring or index (default: system default).")
    parser.add_argument("--out", dest="out_dev", default=None, metavar="SUBSTR",
                        help="Output device: name substring or index (default: system default).")
    parser.add_argument("--through-apm", action="store_true",
                        help="Run mic frames through livekit.rtc AudioProcessingModule and report raw vs residual.")
    parser.add_argument("--sample-rate", type=int, default=16000)
    parser.add_argument("--seconds", type=float, default=3.0, help="Reference burst length.")
    parser.add_argument("--baseline-seconds", type=float, default=1.0)
    parser.add_argument("--volume", type=float, default=0.18, help="Reference RMS in float scale.")
    parser.add_argument("--max-delay-ms", type=int, default=500)
    parser.add_argument("--signal", choices=("noise", "chirp"), default="noise")
    parser.add_argument("--convergence-skip", type=float, default=1.0,
                        help="Seconds of echo given to the APM to converge before the 'converged' stats window.")
    parser.add_argument("--blocksize", type=int, default=0,
                        help="Host stream blocksize in samples for --through-apm (0 = PortAudio-chosen; "
                             "160 forces true 10ms host buffers, flaky on MME).")
    parser.add_argument("--dump", default=None, metavar="DIR",
                        help="--through-apm only: write baseline/played/raw/post WAVs to DIR for offline analysis.")
    parser.add_argument("--json", action="store_true", help="Print only JSON output.")
    args = parser.parse_args()

    if args.list:
        list_devices()
        return

    in_dev = resolve_device(args.in_dev, "input")
    out_dev = resolve_device(args.out_dev, "output")

    try:
        result = run_apm(args, in_dev, out_dev) if args.through_apm else run_raw(args, in_dev, out_dev)
    except sd.PortAudioError as exc:
        print(f"PortAudio error: {exc}\nTry --list and explicit --in/--out (exclusive-mode locks are a known cause).",
              file=sys.stderr)
        raise SystemExit(2) from exc

    if args.json:
        print(json.dumps(result, indent=2))
        return
    print_human(result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
