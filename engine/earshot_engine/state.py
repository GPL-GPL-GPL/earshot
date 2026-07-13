"""The session state machine — gates *interpretation*, never capture.

ARCHITECTURE.md invariant 2: the mic never closes; these states decide what
clean frames *mean*. Diagram (docs/design/engine.md §2):

    IDLE --wake--> LISTENING --endpoint--> THINKING --first TTS audio-->
    SPEAKING --playout drained--> FOLLOWUP --window expires--> IDLE

plus barge-in (SPEAKING -> LISTENING), followup onset (FOLLOWUP -> LISTENING),
no-speech timeout (LISTENING -> IDLE), MUTED (user command, reachable from any
running state), and ERROR (reachable from everywhere, recovers to IDLE).

Every successful transition publishes a :class:`StateEvent` on the bus, which
the WS server fans out to the pill/HUD.
"""

from __future__ import annotations

from .bus import EngineState, EventBus, StateEvent, now_ms

S = EngineState

#: Allowed transitions. Keys are exhaustive over EngineState (tested).
TRANSITIONS: dict[EngineState, frozenset[EngineState]] = {
    S.STARTING: frozenset({S.IDLE, S.ERROR}),
    S.IDLE: frozenset({S.LISTENING, S.MUTED, S.ERROR}),
    # LISTENING -> IDLE: no_speech_timeout / manual cancel
    S.LISTENING: frozenset({S.THINKING, S.IDLE, S.MUTED, S.ERROR}),
    # THINKING -> LISTENING: turn aborted for an interrupting utterance;
    # THINKING -> IDLE: turn cancelled / brain end_session before speech
    S.THINKING: frozenset({S.SPEAKING, S.LISTENING, S.IDLE, S.MUTED, S.ERROR}),
    # SPEAKING -> LISTENING: barge-in cascade step 5 (engine.md §3);
    # SPEAKING -> IDLE: end_session while speaking
    S.SPEAKING: frozenset({S.FOLLOWUP, S.LISTENING, S.IDLE, S.MUTED, S.ERROR}),
    # FOLLOWUP -> LISTENING: VAD onset, no wake needed
    S.FOLLOWUP: frozenset({S.LISTENING, S.IDLE, S.MUTED, S.ERROR}),
    S.MUTED: frozenset({S.IDLE, S.ERROR}),
    S.ERROR: frozenset({S.IDLE}),
}


class InvalidTransition(RuntimeError):
    """Raised for a transition not present in :data:`TRANSITIONS`."""

    def __init__(self, src: EngineState, dst: EngineState) -> None:
        super().__init__(f"invalid state transition: {src.value} -> {dst.value}")
        self.src = src
        self.dst = dst


class StateMachine:
    """Holds the current :class:`EngineState`; emits a bus event per change.

    ``initial`` exists for tests (drive the machine into any state); the real
    engine always boots in STARTING.
    """

    def __init__(self, bus: EventBus, *, initial: EngineState = S.STARTING) -> None:
        self._bus = bus
        self._state = initial
        self._since = now_ms()

    @property
    def state(self) -> EngineState:
        return self._state

    @property
    def since(self) -> float:
        """Unix ms when the current state was entered."""
        return self._since

    def can(self, dst: EngineState) -> bool:
        return dst in TRANSITIONS[self._state]

    def snapshot(self, detail: str = "") -> StateEvent:
        """Current state as a StateEvent (heartbeats, on-connect snapshot)."""
        return StateEvent(
            state=self._state,
            since=self._since,
            followup=self._state is S.FOLLOWUP,
            detail=detail,
        )

    def to(self, dst: EngineState, *, detail: str = "") -> StateEvent:
        """Transition, or raise :class:`InvalidTransition` (state unchanged).

        Self-transitions are invalid by design — re-announcing a state is the
        heartbeat's job, not a transition.
        """
        if dst not in TRANSITIONS[self._state]:
            raise InvalidTransition(self._state, dst)
        self._state = dst
        self._since = now_ms()
        event = self.snapshot(detail=detail)
        self._bus.publish(event)
        return event
