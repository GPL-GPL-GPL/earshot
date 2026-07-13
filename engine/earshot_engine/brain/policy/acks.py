"""AckPolicy — TTFA timer, clip-bank selection, suppression (brain.md §2.1).

W0 stub. Don't ack instantly: start a 900ms timer at dispatch; if no
speakable sentence has reached TTS by then, play a clip from the
'acknowledge' bank. Action-verb utterances (fix/run/build/deploy/...) ack
immediately. Never ack twice in one turn; barge-in or a new final transcript
kills a playing ack and permanently disarms this turn's timer. Clip banks
(acknowledge/queued/stopped/resumed/error) are pre-synthesized WAVs in
%LOCALAPPDATA%/earshot2/ack_cache/ — the engine plays them, this policy only
picks them (bus frames Ack/NoAck).
"""

from __future__ import annotations

from ...bus import ClipBank


class AckPolicy:
    """Decides if/when/which ack clip a turn gets. W0 stub."""

    TTFA_TIMER_MS = 900

    def on_dispatch(self, turn_id: str, text: str, *, now: float) -> None:
        """Start (or immediately fire) the ack timer for this turn."""
        raise NotImplementedError("AckPolicy lands in W1 (brain.md §2.1)")

    def on_first_speech(self, turn_id: str, *, now: float) -> None:
        """First speakable sentence reached TTS — cancel the pending timer."""
        raise NotImplementedError("AckPolicy lands in W1 (brain.md §2.1)")

    def on_suppress(self, turn_id: str) -> None:
        """Barge-in/new transcript: kill + permanently disarm for this turn."""
        raise NotImplementedError("AckPolicy lands in W1 (brain.md §2.1)")

    def pick_clip(self, bank: ClipBank) -> str:
        """Random rotation within a clip bank; returns a clip id."""
        raise NotImplementedError("AckPolicy lands in W1 (brain.md §2.1)")
