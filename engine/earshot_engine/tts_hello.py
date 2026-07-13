"""W0-only hello speech via Windows SAPI (PowerShell System.Speech).

This is how the W0 human gate — "Earshot online" heard aloud — is met before
any real TTS exists. Replaced by the ``tts/`` package (Kokoro/ElevenLabs
router) in W1; ``speak()`` loosely matches the future router's entry point
(text in, spoken out, no queueing).

Incantation lineage: the PowerShell ``System.Speech`` + stdin
``[Console]::In.ReadToEnd()`` recipe is lifted from the proven salvage
``speak_system`` (earshot-fleet-archive/earshot-product-fleet-5/src-tauri/
sidecar/earshot_sidecar.py, lines 542-557), hardened with CREATE_NO_WINDOW
(no console flash from a windowless engine) and a UTF-8 env per the fleet-2
Windows-encoding lessons (design doc engine.md §1).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

HELLO_TEXT = "Earshot online. The skeleton is standing."

_SPEAK_TIMEOUT_S = 60.0


def speak_blocking(text: str, *, rate: float = 1.0, voice: str | None = None) -> bool:
    """Speak ``text`` through Windows SAPI. Blocking; returns success.

    Never raises — the hello line is best-effort and must not take the
    engine down. Non-Windows platforms return False (honest no-op).
    """
    if sys.platform != "win32":
        return False
    if not text.strip():
        return False

    # SAPI rate is -10..10; our rate is a 1.0-centered multiplier.
    sapi_rate = max(-10, min(10, int(round((rate - 1.0) * 10))))
    rate_clause = f"$s.Rate = {sapi_rate}; " if sapi_rate != 0 else ""
    voice_clause = (
        "try { $s.SelectVoice(" + _ps_quote(voice) + ") } catch {}; " if voice else ""
    )
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        + rate_clause
        + voice_clause
        + "$s.Speak([Console]::In.ReadToEnd())"
    )

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            input=text.encode("utf-8"),
            capture_output=True,
            timeout=_SPEAK_TIMEOUT_S,
            creationflags=creationflags,
            env=env,
        )
        return proc.returncode == 0
    except Exception as exc:
        print(f"tts_hello: SAPI speech failed: {exc}", file=sys.stderr)
        return False


async def speak(text: str, *, rate: float = 1.0, voice: str | None = None) -> bool:
    """Async wrapper — runs the blocking SAPI call in a worker thread."""
    return await asyncio.to_thread(speak_blocking, text, rate=rate, voice=voice)


def _ps_quote(value: str) -> str:
    """Single-quote a string for PowerShell (double embedded quotes)."""
    return "'" + value.replace("'", "''") + "'"
