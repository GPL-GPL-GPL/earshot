"""TurnBroker — dispatch/steer/queue/merge/cancel (brain.md §2.7). W0 stub.

Replaces v1's drop-mid-turn behavior. States: IDLE -> DISPATCHED -> ACTIVE
<-> SPEAKING -> IDLE. On a final transcript while a turn is live: cancel
intents interrupt; amendments ("also/and/actually/wait/...") steer into the
live stream via ``client.query()``; new topics go to a depth-2 local FIFO
(utterances within 5s merge). Invariants for the W1 property tests: never
drop an utterance, never double-dispatch.
"""

from __future__ import annotations

import enum

from ..transport.base import BrainTransport


class BrokerState(enum.StrEnum):
    IDLE = "idle"
    DISPATCHED = "dispatched"
    ACTIVE = "active"
    SPEAKING = "speaking"


class TurnBroker:
    """Routes finalized utterances into the live Claude session. W0 stub."""

    QUEUE_DEPTH = 2
    MERGE_WINDOW_S = 5.0

    def __init__(self, transport: BrainTransport) -> None:
        self._transport = transport
        self._state = BrokerState.IDLE

    @property
    def state(self) -> BrokerState:
        return self._state

    async def on_final_transcript(self, text: str, *, ts_ms: float, confidence: float) -> None:
        """Classify (cancel/amendment/new topic) and dispatch/steer/queue."""
        raise NotImplementedError("TurnBroker lands in W1 (brain.md §2.7)")

    async def on_turn_done(self, turn_id: str) -> None:
        """Dispatch the queue head (with the [queued while...] prefix)."""
        raise NotImplementedError("TurnBroker lands in W1 (brain.md §2.7)")

    async def cancel_all(self) -> None:
        """'stop everything': flush queue + interrupt the live turn."""
        raise NotImplementedError("TurnBroker lands in W1 (brain.md §2.7)")
