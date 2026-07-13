"""bus.py contract tests — round-trip every registered frame + EventBus."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from earshot_engine import bus as B

# ---------------------------------------------------------------------------
# One sample payload per frame class. test_every_frame_has_a_sample enforces
# that adding a frame to a registry without adding a sample here fails.
# ---------------------------------------------------------------------------

SAMPLES: dict[type[B.Frame], dict] = {
    # events
    B.StateEvent: {"state": "listening", "since": 1752300000000.0, "followup": False, "detail": "x"},
    B.RmsEvent: {"mic": 0.4, "out": 0.0, "vad": 0.9},
    B.WakeDetectedEvent: {"keyword": "hey earshot"},
    B.SttPartialEvent: {"turn_id": "t1", "text": "what's the"},
    B.SttFinalEvent: {
        "turn_id": "t1",
        "text": "what's the weather",
        "confidence": 0.93,
        "reason": "smart_turn",
        "source": "wake",
    },
    B.BrainThinkingEvent: {"turn_id": "t1"},
    B.BrainToolStartEvent: {"turn_id": "t1", "tool": "Bash", "summary": "running tests"},
    B.BrainToolEndEvent: {"turn_id": "t1", "tool": "Bash", "ok": True},
    B.BrainTextDeltaEvent: {"turn_id": "t1", "delta": "It is ", "channel": "spoken"},
    B.BrainTurnDoneEvent: {
        "turn_id": "t1",
        "spoken_summary": "done",
        "duration_ms": 4120,
        "interrupted": False,
        "tool_uses": 3,
        "queued_pending": 0,
        "errored": False,
    },
    B.AckPlayedEvent: {"turn_id": "t1", "clip_id": "acknowledge/on_it"},
    B.TtsStartEvent: {
        "utterance_id": "u1",
        "turn_id": "t1",
        "engine": "kokoro",
        "tier": "routine",
        "text": "It is sunny.",
    },
    B.TtsProgressEvent: {"utterance_id": "u1", "char_offset": 5, "ms_played": 400},
    B.TtsEndEvent: {
        "utterance_id": "u1",
        "status": "completed",
        "text_spoken": "It is sunny.",
        "chars_spoken": 12,
    },
    B.BargeInEvent: {"turn_id": "t1"},
    B.BargeInFalseEvent: {"utterance_id": "u1"},
    B.TierStatusEvent: {
        "chars_today": 800,
        "chars_month": 42000,
        "daily_reply_count": 4,
        "monthly_char_budget": 180000,
        "degraded": False,
        "mode": "tiered",
    },
    B.SessionTurnSavedEvent: {"ts_ms": 1752300000000, "session_id": "s1", "focus": "home"},
    B.FocusChangedEvent: {"focus": "gabes-platform", "cwd": "C:/x", "resumable_session": None},
    B.DeviceChangedEvent: {
        "inputs": ["USB Mic"],
        "outputs": ["Sound Blaster"],
        "selected_input": "USB Mic",
        "selected_output": None,
    },
    B.ErrorEvent: {"stage": "stt", "message": "boom", "speakable": "hm, that didn't work"},
    B.DoctorReportEvent: {
        "checks": [
            {"id": "python", "label": "Python 3.12", "status": "pass", "detail": "", "fix_hint": ""}
        ]
    },
    # cmds
    B.InterruptCmd: {},
    B.MuteSetCmd: {"muted": True},
    B.PttStartCmd: {},
    B.PttStopCmd: {},
    B.SayTextCmd: {"text": "hello"},
    B.FocusSetCmd: {"name": "gabes-platform"},
    B.SessionResumeCmd: {"session_id": None},
    B.SettingsGetCmd: {},
    B.SettingsPatchCmd: {"patch": {"tts": {"router_mode": "all_local"}}},
    B.DevicesListCmd: {},
    B.TtsPreviewCmd: {"engine": "sapi", "voice": "default", "text": "hi"},
    B.SessionsListCmd: {"limit": 10},
    B.SessionsSearchCmd: {"q": "deploy", "speaker": "user"},
    B.WakeTestCmd: {},
    B.DoctorRunCmd: {"aec": False},
    # bus frames
    B.Utterance: {
        "turn_id": "t1",
        "text": "fix the failing test",
        "confidence": 0.88,
        "source": "followup",
        "interrupting": True,
    },
    B.Say: {"utterance_id": "u1", "turn_id": "t1", "voice_class": "presence"},
    B.SayDelta: {"utterance_id": "u1", "delta": "The fix "},
    B.SayEnd: {"utterance_id": "u1"},
    B.CancelSay: {"utterance_id": None},
    B.Ack: {"turn_id": "t1", "clip_bank": "acknowledge"},
    B.NoAck: {"turn_id": "t1"},
    B.SetPolicy: {"router_mode": "all_local", "follow_up_ms": 9000, "ack_delay_ms": None},
    B.SayResult: {
        "utterance_id": "u1",
        "status": "interrupted",
        "text_spoken": "The fix was",
        "chars_spoken": 11,
    },
    B.BargeIn: {"turn_id": "t1"},
    B.BargeInFalse: {"utterance_id": "u1"},
    B.EndSession: {},
}

ALL_REGISTERED = (
    list(B.EVENT_TYPES.items())
    + list(B.CMD_TYPES.items())
    + list(B.BUS_TYPES.items())
)


def test_every_frame_has_a_sample():
    missing = [t.__name__ for _, t in ALL_REGISTERED if t not in SAMPLES]
    assert not missing, f"add SAMPLES entries for: {missing}"


def test_registries_are_disjoint_and_named():
    names = [n for n, _ in ALL_REGISTERED]
    assert len(names) == len(set(names)), "duplicate wire name across registries"
    for name, typ in ALL_REGISTERED:
        assert B.wire_name(typ) == name


@pytest.mark.parametrize("name,typ", ALL_REGISTERED, ids=[n for n, _ in ALL_REGISTERED])
def test_envelope_roundtrip(name, typ):
    """Frame -> envelope -> JSON -> envelope -> frame, unchanged."""
    frame = typ(**SAMPLES[typ])
    env = B.make_envelope(frame, seq=42)
    raw = env.model_dump_json()
    env2, frame2 = B.parse_envelope(raw)
    assert env2.v == 1
    assert env2.seq == 42
    assert env2.name == name
    assert env2.kind == env.kind
    assert isinstance(env2.ts, float)
    assert type(frame2) is typ
    assert frame2 == frame


def test_resp_roundtrip():
    resp = B.RespData(reply_to=7, ok=False, result={"a": 1}, error="nope")
    env = B.make_envelope(resp, seq=8, name="settings.get")
    env2, frame2 = B.parse_envelope(env.model_dump_json())
    assert env2.kind == "resp"
    assert env2.name == "settings.get"
    assert frame2 == resp


def test_parse_unknown_cmd_name_returns_none_frame():
    env = B.Envelope(seq=1, ts=B.now_ms(), kind="cmd", name="bogus.cmd", data={})
    env2, frame = B.parse_envelope(env.model_dump_json())
    assert env2.name == "bogus.cmd"
    assert frame is None


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        B.RmsEvent(mic=0.1, out=0.1, vad=0.1, bogus=1)  # type: ignore[call-arg]


def test_rms_bounds_enforced():
    with pytest.raises(ValidationError):
        B.RmsEvent(mic=1.5, out=0.0, vad=0.0)


# ---------------------------------------------------------------------------
# EventBus
# ---------------------------------------------------------------------------


async def test_eventbus_subscribe_by_type():
    bus = B.EventBus()
    states = bus.subscribe(B.StateEvent)
    everything = bus.subscribe()

    state = B.StateEvent(state=B.EngineState.IDLE, since=B.now_ms())
    rms = B.RmsEvent(mic=0.1, out=0.0, vad=0.0)
    bus.publish(state)
    bus.publish(rms)

    assert await asyncio.wait_for(states.get(), 1) == state
    assert states.empty(), "type-filtered sub must not see RmsEvent"
    assert await asyncio.wait_for(everything.get(), 1) == state
    assert await asyncio.wait_for(everything.get(), 1) == rms


async def test_eventbus_drain_and_close():
    bus = B.EventBus()
    sub = bus.subscribe(B.RmsEvent)
    bus.publish(B.RmsEvent(mic=0.5, out=0.0, vad=0.5))

    async def consume():
        frame = await sub.get()
        assert isinstance(frame, B.RmsEvent)

    consumer = asyncio.create_task(consume())
    await asyncio.wait_for(bus.drain(), 1)
    await consumer
    assert sub.empty()

    sub.close()
    bus.publish(B.RmsEvent(mic=0.1, out=0.0, vad=0.1))  # no subscriber left
    await asyncio.wait_for(bus.drain(), 1)


async def test_eventbus_async_iteration_stops_on_close():
    bus = B.EventBus()
    sub = bus.subscribe(B.StateEvent)
    bus.publish(B.StateEvent(state=B.EngineState.IDLE, since=0.0))
    sub.close()
    seen = [frame async for frame in sub]
    assert len(seen) == 1
