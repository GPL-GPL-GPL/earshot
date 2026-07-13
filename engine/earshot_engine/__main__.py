"""earshot-engine CLI — run | devices | doctor | probe-aec | bench (W0).

``run`` boots the WS server, prints the single stdout hello line, speaks
"Earshot online. The skeleton is standing." via SAPI, and serves until
Ctrl+C. ``--mock`` adds scripted state cycles + a synthetic 30Hz rms sine so
UI development has something alive to render without any audio hardware.

Stdout discipline in ``run``: the hello handshake line is the ONLY stdout
output (the shell parses it); all logging goes to stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import platform
import signal
import sys

from . import __version__
from .bus import EngineState, EventBus, RmsEvent
from .config import Config, config_dir, default_config_path
from .server import EngineServer, make_token
from .state import InvalidTransition, StateMachine
from .tts_hello import HELLO_TEXT, speak_blocking

S = EngineState

# (target state, dwell seconds after arriving) — every hop is in TRANSITIONS
_MOCK_SCRIPT: list[tuple[EngineState, float]] = [
    (S.LISTENING, 2.5),
    (S.THINKING, 2.0),
    (S.SPEAKING, 3.0),
    (S.FOLLOWUP, 2.0),
    (S.IDLE, 2.0),
]


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        # fleet-2 lesson: never trust the console codepage (engine.md §1)
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    parser = argparse.ArgumentParser(prog="earshot-engine", description=__doc__)
    parser.add_argument("--version", action="version", version=f"earshot-engine {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="start the engine (WS server + state machine)")
    run_p.add_argument("--mock", action="store_true", help="scripted state cycles + 30Hz synthetic rms")
    run_p.add_argument("--port", type=int, default=None, help="WS port (default: config, 8517)")
    run_p.add_argument(
        "--token",
        default=None,
        help="auth token for WS clients (default: generated 48-hex; short dev tokens allowed)",
    )

    sub.add_parser("devices", help="list audio devices (sounddevice)")
    sub.add_parser("doctor", help="environment checks (W0 stub table)")
    sub.add_parser("probe-aec", help="AEC go/no-go probe (NOT IMPLEMENTED in W0)")
    sub.add_parser("bench", help="per-stage latency table (NOT IMPLEMENTED in W0)")

    args = parser.parse_args(argv)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "devices":
        return _cmd_devices()
    if args.command == "doctor":
        return _cmd_doctor()
    if args.command == "probe-aec":
        print(
            "probe-aec: not implemented in the W0 skeleton.\n"
            "The real probe is tools/aec_probe.py --through-apm (lift from salvage\n"
            "variant-b-codex, extend per docs/design/engine.md §5) — it is a separate\n"
            "W0 work item and the AEC go/no-go gate.",
            file=sys.stderr,
        )
        return 2
    if args.command == "bench":
        print(
            "bench: not implemented in the W0 skeleton. Lands with the audio pump\n"
            "(per-stage latency table + underrun counter, docs/design/engine.md §5).",
            file=sys.stderr,
        )
        return 2
    parser.error(f"unknown command {args.command!r}")
    return 2


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def _cmd_run(args: argparse.Namespace) -> int:
    if sys.platform == "win32" and hasattr(signal, "SIGBREAK"):
        # CTRL_BREAK_EVENT (what supervisors can actually send on Windows)
        # takes the same clean-shutdown path as Ctrl+C.
        signal.signal(signal.SIGBREAK, _raise_keyboard_interrupt)
    try:
        asyncio.run(_run_async(args))
    except KeyboardInterrupt:
        print("earshot-engine: shutting down.", file=sys.stderr)
    return 0


def _raise_keyboard_interrupt(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


async def _run_async(args: argparse.Namespace) -> None:
    config = Config.load()
    if args.port is not None:
        config.server.port = args.port
    token = args.token or make_token()

    bus = EventBus()
    machine = StateMachine(bus)
    server = EngineServer(bus=bus, config=config, machine=machine, token=token)
    await server.start()  # prints the one hello line
    machine.to(S.IDLE, detail="engine skeleton ready")

    tasks = [asyncio.create_task(_speak_hello(), name="hello-speech")]
    if args.mock:
        print("earshot-engine: mock mode — scripted states + synthetic rms", file=sys.stderr)
        tasks.append(asyncio.create_task(_mock_state_cycle(machine), name="mock-states"))
        tasks.append(asyncio.create_task(_mock_rms(bus, machine), name="mock-rms"))

    try:
        await asyncio.Event().wait()  # serve until KeyboardInterrupt
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await server.close()


async def _speak_hello() -> None:
    spoke = await asyncio.to_thread(speak_blocking, HELLO_TEXT)
    if spoke:
        print(f"earshot-engine: spoke hello via SAPI: {HELLO_TEXT!r}", file=sys.stderr)
    else:
        print("earshot-engine: SAPI hello speech unavailable (continuing silent)", file=sys.stderr)


async def _mock_state_cycle(machine: StateMachine) -> None:
    """IDLE -> LISTENING -> THINKING -> SPEAKING -> FOLLOWUP -> IDLE, forever."""
    await asyncio.sleep(2.0)  # initial IDLE dwell
    while True:
        if machine.state is not S.IDLE:
            # a real cmd (e.g. mute.set) moved the machine — wait it out
            await asyncio.sleep(1.0)
            continue
        for target, dwell in _MOCK_SCRIPT:
            try:
                machine.to(target, detail="mock cycle")
            except InvalidTransition:
                break  # external transition interleaved; resync from IDLE
            await asyncio.sleep(dwell)


async def _mock_rms(bus: EventBus, machine: StateMachine) -> None:
    """Synthetic 30Hz rms sine so the pill's orb shows life without audio.

    Deadline-paced: Windows timer granularity (~15.6ms) makes a naive
    sleep(1/30) run at ~22Hz; sleeping toward an absolute deadline keeps the
    average at 30Hz.
    """
    import time as _time

    t = 0.0
    step = 1.0 / 30.0
    next_deadline = _time.monotonic()
    while True:
        mic = 0.55 + 0.4 * math.sin(2.0 * math.pi * 0.4 * t)
        speaking = machine.state is S.SPEAKING
        out = (0.5 + 0.45 * math.sin(2.0 * math.pi * 0.9 * t)) if speaking else 0.0
        active = machine.state in (S.LISTENING, S.FOLLOWUP, S.SPEAKING)
        vad = mic if active else mic * 0.1
        bus.publish(
            RmsEvent(
                mic=max(0.0, min(1.0, mic)),
                out=max(0.0, min(1.0, out)),
                vad=max(0.0, min(1.0, vad)),
            )
        )
        t += step
        next_deadline += step
        delay = next_deadline - _time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        else:
            await asyncio.sleep(0)  # behind schedule: yield, don't burst-block


# ---------------------------------------------------------------------------
# devices / doctor
# ---------------------------------------------------------------------------


def _cmd_devices() -> int:
    import sounddevice as sd

    devices = sd.query_devices()
    try:
        default_in, default_out = sd.default.device
    except Exception:
        default_in, default_out = -1, -1
    apis = sd.query_hostapis()
    print(f"{'idx':>3}  {'io':<7} {'default':<8} {'hostapi':<20} name")
    for idx, dev in enumerate(devices):
        io = []
        if dev.get("max_input_channels", 0) > 0:
            io.append("in")
        if dev.get("max_output_channels", 0) > 0:
            io.append("out")
        marks = []
        if idx == default_in:
            marks.append("IN")
        if idx == default_out:
            marks.append("OUT")
        api_name = apis[dev["hostapi"]]["name"] if 0 <= dev.get("hostapi", -1) < len(apis) else "?"
        print(f"{idx:>3}  {'/'.join(io) or '-':<7} {','.join(marks) or '-':<8} {api_name:<20} {dev['name']}")
    return 0


def _cmd_doctor() -> int:
    """W0 stub table: python version, W0 deps importable, config path writable.

    The full doctor (devices open test, Porcupine, CUDA decode, APM, Kokoro,
    ElevenLabs, --aec) lands in later waves — docs/design/engine.md §5.
    """
    rows: list[tuple[str, str, str]] = []

    py_ok = sys.version_info[:2] >= (3, 12)
    rows.append(("python", platform.python_version(), "pass" if py_ok else "fail"))

    for mod in ("websockets", "numpy", "sounddevice", "pydantic"):
        try:
            imported = __import__(mod)
            version = getattr(imported, "__version__", "?")
            rows.append((f"dep:{mod}", str(version), "pass"))
        except Exception as exc:
            rows.append((f"dep:{mod}", f"import failed: {exc}", "fail"))

    try:
        config_dir().mkdir(parents=True, exist_ok=True)
        probe = config_dir() / ".doctor-write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        rows.append(("config-path", str(default_config_path()), "pass"))
    except Exception as exc:
        rows.append(("config-path", f"{default_config_path()}: {exc}", "fail"))

    width = max(len(r[0]) for r in rows)
    for check, detail, status in rows:
        print(f"[{status.upper():^4}] {check:<{width}}  {detail}")
    print(
        "\n(W0 stub table — device-open, wake, CUDA/whisper, APM, TTS and --aec "
        "checks land in W1+; see docs/design/engine.md §5.)"
    )
    return 0 if all(status == "pass" for _, _, status in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
