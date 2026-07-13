"""Brain facade — the ONLY import surface for the rest of the engine.

Async event API between the voice engine, the UI, and the brain internals
(brain.md §5). The engine talks to the brain exclusively through bus frames
(bus.py contract):

  in:  Utterance {turn_id, text, confidence, source, interrupting},
       BargeIn {turn_id}, BargeInFalse {utterance_id},
       SayResult {utterance_id, status, text_spoken, chars_spoken}
  out: Say / SayDelta / SayEnd / CancelSay, Ack / NoAck, SetPolicy,
       EndSession, plus WS events (brain.thinking, brain.text_delta, ...)

W0 stub: constructing a Brain is allowed (wiring code can hold one); calling
any lifecycle method raises NotImplementedError.
"""

from __future__ import annotations

from ..bus import EventBus
from .config import BrainConfig


class Brain:
    """Facade over transport + policy + session (all W1)."""

    def __init__(self, bus: EventBus, config: BrainConfig | None = None) -> None:
        self._bus = bus
        self._config = config or BrainConfig()

    async def start(self) -> None:
        """Start the session (auth probe, transport connect, bus subscriptions)."""
        raise NotImplementedError("Brain lands in W1 (brain.md §5 build order)")

    async def stop(self) -> None:
        """Archive the session and release the transport."""
        raise NotImplementedError("Brain lands in W1 (brain.md §5 build order)")
