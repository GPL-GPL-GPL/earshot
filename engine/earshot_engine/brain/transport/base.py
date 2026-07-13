"""BrainTransport protocol + TurnEvent dataclasses (brain.md §5, transport/base).

A transport turns dispatched user text into an ordered stream of TurnEvents.
Everything above the transport (broker, chunker, narration, session manager)
is transport-agnostic — that is the whole point of this seam (brain.md §1
fallback chain: SDK -> persistent CLI wrapper -> per-turn spawn).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# TurnEvents — what a transport emits while a turn runs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TextDelta:
    """Streamed assistant text (from StreamEvent text_delta)."""

    turn_id: str
    text: str


@dataclass(frozen=True, slots=True)
class ThinkingDelta:
    """Streamed thinking text — display only, never spoken."""

    turn_id: str
    text: str


@dataclass(frozen=True, slots=True)
class ToolUse:
    """A tool invocation started (feeds the NarrationGovernor)."""

    turn_id: str
    tool: str
    summary: str


@dataclass(frozen=True, slots=True)
class FinalText:
    """The complete assistant message text for the turn."""

    turn_id: str
    text: str


@dataclass(frozen=True, slots=True)
class TurnDone:
    """Turn finished. ``total_cost_usd`` MUST be 0/None — subscription-auth
    tripwire (ARCHITECTURE invariant 4); transports assert it."""

    turn_id: str
    duration_ms: int
    tool_uses: int
    interrupted: bool
    total_cost_usd: float | None


@dataclass(frozen=True, slots=True)
class Error:
    """Transport-level failure for this turn (speakable message built upstream)."""

    turn_id: str
    message: str


TurnEvent = TextDelta | ThinkingDelta | ToolUse | FinalText | TurnDone | Error


# ---------------------------------------------------------------------------
# The transport seam
# ---------------------------------------------------------------------------


@runtime_checkable
class BrainTransport(Protocol):
    """One long-lived Claude session behind an async event stream."""

    async def start(self) -> None:
        """Connect/spawn; run the auth probe (zero-cost tripwire)."""
        ...

    async def send_user_message(self, text: str, *, turn_id: str) -> None:
        """Dispatch user text into the live session (streaming input mode)."""
        ...

    def events(self) -> AsyncIterator[TurnEvent]:
        """Ordered TurnEvents across turns; ends only when the transport closes."""
        ...

    async def interrupt(self) -> None:
        """Stop the in-flight turn at a safe boundary (then drain — brain.md §2.5)."""
        ...

    async def close(self) -> None:
        """End the session; the session id stays resumable."""
        ...
