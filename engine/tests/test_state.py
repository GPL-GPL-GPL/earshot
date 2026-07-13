"""state.py — exhaustive transition-table tests (valid + invalid + emission)."""

from __future__ import annotations

import pytest

from earshot_engine.bus import EngineState, EventBus, StateEvent, now_ms
from earshot_engine.state import TRANSITIONS, InvalidTransition, StateMachine

S = EngineState
ALL_STATES = list(EngineState)
ALL_PAIRS = [(src, dst) for src in ALL_STATES for dst in ALL_STATES]


def test_table_covers_every_state():
    assert set(TRANSITIONS) == set(ALL_STATES)


def test_no_self_transitions_in_table():
    for src, dsts in TRANSITIONS.items():
        assert src not in dsts, f"{src} -> {src} must not be allowed"


def test_expected_happy_path_is_allowed():
    # the §2 diagram: boot -> wake -> endpoint -> first audio -> drained -> expiry
    path = [S.STARTING, S.IDLE, S.LISTENING, S.THINKING, S.SPEAKING, S.FOLLOWUP, S.IDLE]
    for src, dst in zip(path, path[1:]):
        assert dst in TRANSITIONS[src], f"happy path broken: {src} -> {dst}"


def test_signature_transitions_allowed():
    assert S.LISTENING in TRANSITIONS[S.SPEAKING]  # barge-in
    assert S.LISTENING in TRANSITIONS[S.FOLLOWUP]  # followup onset, no wake
    assert S.IDLE in TRANSITIONS[S.LISTENING]  # no_speech_timeout
    for src in ALL_STATES:
        if src in (S.ERROR,):
            continue
        assert S.ERROR in TRANSITIONS[src], f"{src} must be able to fail"
    assert TRANSITIONS[S.ERROR] == frozenset({S.IDLE})


@pytest.mark.parametrize(
    "src,dst", ALL_PAIRS, ids=[f"{a.value}->{b.value}" for a, b in ALL_PAIRS]
)
def test_every_pair(src: EngineState, dst: EngineState):
    """Allowed pairs transition + emit; disallowed pairs raise + stay put."""
    bus = EventBus()
    sub = bus.subscribe(StateEvent)
    machine = StateMachine(bus, initial=src)

    if dst in TRANSITIONS[src]:
        before = now_ms()
        event = machine.to(dst, detail="test")
        assert machine.state is dst
        assert event.state is dst
        assert event.detail == "test"
        assert event.followup is (dst is S.FOLLOWUP)
        assert event.since >= before - 5  # fresh timestamp (unix ms)
        assert sub.get_nowait() == event, "transition must publish on the bus"
        assert sub.empty()
    else:
        with pytest.raises(InvalidTransition) as exc_info:
            machine.to(dst)
        assert exc_info.value.src is src
        assert exc_info.value.dst is dst
        assert machine.state is src, "failed transition must not change state"
        assert sub.empty(), "failed transition must not publish"


def test_snapshot_matches_current_state():
    machine = StateMachine(EventBus(), initial=S.FOLLOWUP)
    snap = machine.snapshot(detail="hb")
    assert snap.state is S.FOLLOWUP
    assert snap.followup is True
    assert snap.detail == "hb"
    assert snap.since == machine.since


def test_can_agrees_with_table():
    for src in ALL_STATES:
        machine = StateMachine(EventBus(), initial=src)
        for dst in ALL_STATES:
            assert machine.can(dst) == (dst in TRANSITIONS[src])
