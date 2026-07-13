"""THE CONTRACT — typed message frames + in-process pub/sub.

Every frame here mirrors ``protocol/earshot.protocol.json`` (v1), the single
source of truth (ARCHITECTURE.md invariant 3):

* WS **events** (engine/brain -> clients) and **cmds** (clients -> engine)
  ride the ``Envelope`` ``{v, seq, ts, kind, name, data}``.
* **Bus frames** (brain <-> engine) are in-process only; they ride the same
  envelope only if the brain is ever split out (documented escape hatch).

This file is written first and other workstreams import from it. If you
change a frame here, change the protocol JSON (and vice versa) — the
protocol codegen workstream owns the regen-diff test that catches drift.
"""

from __future__ import annotations

import asyncio
import enum
import time
from typing import Any, AsyncIterator, Literal

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL_VERSION = 1


def now_ms() -> float:
    """Unix time in milliseconds (the protocol's ``ts`` unit)."""
    return time.time() * 1000.0


# ---------------------------------------------------------------------------
# Enums (protocol "enums" section)
# ---------------------------------------------------------------------------


class EngineState(enum.StrEnum):
    STARTING = "starting"
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    FOLLOWUP = "followup"
    MUTED = "muted"
    ERROR = "error"


class VoiceTier(enum.StrEnum):
    ACK = "ack"
    ROUTINE = "routine"
    PRESENCE = "presence"


class TtsEngine(enum.StrEnum):
    KOKORO = "kokoro"
    ELEVENLABS = "elevenlabs"
    SAPI = "sapi"


class UtteranceSource(enum.StrEnum):
    WAKE = "wake"
    PTT = "ptt"
    FOLLOWUP = "followup"
    BARGEIN = "bargein"
    HUD_TEXT = "hud_text"


class SayStatus(enum.StrEnum):
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class EndpointReason(enum.StrEnum):
    SMART_TURN = "smart_turn"
    SILENCE_CAP = "silence_cap"
    MAX_SECONDS = "max_seconds"
    MANUAL_STOP = "manual_stop"
    NO_SPEECH_TIMEOUT = "no_speech_timeout"


class RouterMode(enum.StrEnum):
    TIERED = "tiered"
    ALL_LOCAL = "all_local"
    ALL_ELEVEN_DEGRADE = "all_eleven_degrade"


ClipBank = Literal["acknowledge", "queued", "stopped", "resumed", "error"]
DeltaChannel = Literal["spoken", "detail", "raw"]
CheckStatus = Literal["pass", "warn", "fail"]


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------


class Envelope(BaseModel):
    """WS wire envelope — protocol "envelope" section."""

    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = PROTOCOL_VERSION
    seq: int
    ts: float
    kind: Literal["event", "cmd", "resp"]
    name: str
    data: dict[str, Any]


class Frame(BaseModel):
    """Base for every typed payload (events, cmds, resps, bus frames)."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Events (protocol "events" section) — engine/brain -> clients
# ---------------------------------------------------------------------------


class StateEvent(Frame):
    state: EngineState
    since: float
    followup: bool = False
    detail: str = ""


class RmsEvent(Frame):
    mic: float = Field(ge=0.0, le=1.0)
    out: float = Field(ge=0.0, le=1.0)
    vad: float = Field(ge=0.0, le=1.0)


class WakeDetectedEvent(Frame):
    keyword: str


class SttPartialEvent(Frame):
    turn_id: str
    text: str


class SttFinalEvent(Frame):
    turn_id: str
    text: str
    confidence: float
    reason: EndpointReason
    source: UtteranceSource


class BrainThinkingEvent(Frame):
    turn_id: str


class BrainToolStartEvent(Frame):
    turn_id: str
    tool: str
    summary: str


class BrainToolEndEvent(Frame):
    turn_id: str
    tool: str
    ok: bool


class BrainTextDeltaEvent(Frame):
    turn_id: str
    delta: str
    channel: DeltaChannel


class BrainTurnDoneEvent(Frame):
    turn_id: str
    spoken_summary: str
    duration_ms: int
    interrupted: bool
    tool_uses: int
    queued_pending: int
    errored: bool = False


class AckPlayedEvent(Frame):
    turn_id: str
    clip_id: str


class TtsStartEvent(Frame):
    utterance_id: str
    turn_id: str
    engine: TtsEngine
    tier: VoiceTier
    text: str


class TtsProgressEvent(Frame):
    utterance_id: str
    char_offset: int
    ms_played: int


class TtsEndEvent(Frame):
    utterance_id: str
    status: SayStatus
    text_spoken: str
    chars_spoken: int


class BargeInEvent(Frame):
    turn_id: str


class BargeInFalseEvent(Frame):
    utterance_id: str


class TierStatusEvent(Frame):
    chars_today: int
    chars_month: int
    daily_reply_count: int
    monthly_char_budget: int
    degraded: bool
    mode: RouterMode


class SessionTurnSavedEvent(Frame):
    ts_ms: int
    session_id: str
    focus: str


class FocusChangedEvent(Frame):
    focus: str
    cwd: str
    resumable_session: str | None = None


class DeviceChangedEvent(Frame):
    inputs: list[str]
    outputs: list[str]
    selected_input: str | None = None
    selected_output: str | None = None


class ErrorEvent(Frame):
    stage: str
    message: str
    speakable: str = ""


class DoctorCheck(Frame):
    id: str
    label: str
    status: CheckStatus
    detail: str = ""
    fix_hint: str = ""


class DoctorReportEvent(Frame):
    checks: list[DoctorCheck]


EVENT_TYPES: dict[str, type[Frame]] = {
    "state": StateEvent,
    "rms": RmsEvent,
    "wake.detected": WakeDetectedEvent,
    "stt.partial": SttPartialEvent,
    "stt.final": SttFinalEvent,
    "brain.thinking": BrainThinkingEvent,
    "brain.tool_start": BrainToolStartEvent,
    "brain.tool_end": BrainToolEndEvent,
    "brain.text_delta": BrainTextDeltaEvent,
    "brain.turn_done": BrainTurnDoneEvent,
    "ack.played": AckPlayedEvent,
    "tts.start": TtsStartEvent,
    "tts.progress": TtsProgressEvent,
    "tts.end": TtsEndEvent,
    "bargein": BargeInEvent,
    "bargein.false": BargeInFalseEvent,
    "tier.status": TierStatusEvent,
    "session.turn_saved": SessionTurnSavedEvent,
    "focus.changed": FocusChangedEvent,
    "device.changed": DeviceChangedEvent,
    "error": ErrorEvent,
    "doctor.report": DoctorReportEvent,
}


# ---------------------------------------------------------------------------
# Commands (protocol "commands" section) — clients -> engine/brain
# ---------------------------------------------------------------------------


class InterruptCmd(Frame):
    pass


class MuteSetCmd(Frame):
    muted: bool


class PttStartCmd(Frame):
    pass


class PttStopCmd(Frame):
    pass


class SayTextCmd(Frame):
    text: str


class FocusSetCmd(Frame):
    name: str


class SessionResumeCmd(Frame):
    session_id: str | None = None


class SettingsGetCmd(Frame):
    pass


class SettingsPatchCmd(Frame):
    patch: dict[str, Any]


class DevicesListCmd(Frame):
    pass


class TtsPreviewCmd(Frame):
    engine: TtsEngine
    voice: str
    text: str


class SessionsListCmd(Frame):
    limit: int = 50


class SessionsSearchCmd(Frame):
    q: str
    speaker: Literal["any", "user", "earshot"] = "any"


class WakeTestCmd(Frame):
    pass


class DoctorRunCmd(Frame):
    aec: bool = False


CMD_TYPES: dict[str, type[Frame]] = {
    "interrupt": InterruptCmd,
    "mute.set": MuteSetCmd,
    "ptt.start": PttStartCmd,
    "ptt.stop": PttStopCmd,
    "say.text": SayTextCmd,
    "focus.set": FocusSetCmd,
    "session.resume": SessionResumeCmd,
    "settings.get": SettingsGetCmd,
    "settings.patch": SettingsPatchCmd,
    "devices.list": DevicesListCmd,
    "tts.preview": TtsPreviewCmd,
    "sessions.list": SessionsListCmd,
    "sessions.search": SessionsSearchCmd,
    "wake.test": WakeTestCmd,
    "doctor.run": DoctorRunCmd,
}


# ---------------------------------------------------------------------------
# Resp (protocol "resp" section)
# ---------------------------------------------------------------------------


class RespData(Frame):
    """Answers a cmd by echoing its ``seq`` in ``reply_to``."""

    reply_to: int
    ok: bool
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


# ---------------------------------------------------------------------------
# Bus frames (protocol "bus" section) — in-process brain <-> engine
# ---------------------------------------------------------------------------


class Utterance(Frame):
    """engine -> brain: a finalized user utterance."""

    turn_id: str
    text: str
    confidence: float
    source: UtteranceSource
    interrupting: bool = False


class Say(Frame):
    """brain -> engine: open a spoken utterance (deltas follow)."""

    utterance_id: str
    turn_id: str
    voice_class: VoiceTier


class SayDelta(Frame):
    utterance_id: str
    delta: str


class SayEnd(Frame):
    utterance_id: str


class CancelSay(Frame):
    """``utterance_id=None`` cancels whatever is currently being spoken."""

    utterance_id: str | None = None


class Ack(Frame):
    turn_id: str
    clip_bank: ClipBank


class NoAck(Frame):
    turn_id: str


class SetPolicy(Frame):
    """brain -> engine: partial policy update (None = leave unchanged)."""

    router_mode: RouterMode | None = None
    follow_up_ms: int | None = None
    ack_delay_ms: int | None = None


class SayResult(Frame):
    """engine -> brain: what was actually heard (barge-in truncation input)."""

    utterance_id: str
    status: SayStatus
    text_spoken: str
    chars_spoken: int


class BargeIn(Frame):
    """engine -> brain (bus mirror of the ``bargein`` WS event)."""

    turn_id: str


class BargeInFalse(Frame):
    """engine -> brain (bus mirror of the ``bargein.false`` WS event)."""

    utterance_id: str


class EndSession(Frame):
    pass


BUS_TYPES: dict[str, type[Frame]] = {
    "utterance": Utterance,
    "say": Say,
    "say_delta": SayDelta,
    "say_end": SayEnd,
    "cancel_say": CancelSay,
    "ack": Ack,
    "no_ack": NoAck,
    "set_policy": SetPolicy,
    "say_result": SayResult,
    "bargein_bus": BargeIn,
    "bargein_false_bus": BargeInFalse,
    "end_session": EndSession,
}


# name lookup across all registries (RespData handled by kind, not name)
NAME_BY_TYPE: dict[type[Frame], str] = {
    **{t: n for n, t in EVENT_TYPES.items()},
    **{t: n for n, t in CMD_TYPES.items()},
    **{t: n for n, t in BUS_TYPES.items()},
}


def wire_name(frame_type: type[Frame]) -> str:
    """Protocol wire name for a frame class. Raises KeyError if unregistered."""
    return NAME_BY_TYPE[frame_type]


def make_envelope(
    frame: Frame,
    seq: int,
    *,
    kind: Literal["event", "cmd", "resp"] | None = None,
    name: str | None = None,
    ts: float | None = None,
) -> Envelope:
    """Wrap a typed frame in the WS envelope, inferring kind from the registry."""
    if name is None:
        name = wire_name(type(frame))
    if kind is None:
        t = type(frame)
        if t in EVENT_TYPES.values() or t in BUS_TYPES.values():
            kind = "event"
        elif t in CMD_TYPES.values():
            kind = "cmd"
        elif t is RespData:
            kind = "resp"
        else:  # pragma: no cover - registry guards this
            raise KeyError(f"cannot infer envelope kind for {t.__name__}")
    return Envelope(
        seq=seq,
        ts=now_ms() if ts is None else ts,
        kind=kind,
        name=name,
        data=frame.model_dump(mode="json"),
    )


def parse_envelope(raw: str | bytes) -> tuple[Envelope, Frame | None]:
    """Parse a WS message into (envelope, typed frame).

    The frame is ``None`` when the name is not in the registry for that kind
    (caller decides whether that is an error). Pydantic ValidationError
    propagates for malformed envelopes/payloads.
    """
    env = Envelope.model_validate_json(raw)
    frame_type: type[Frame] | None
    if env.kind == "event":
        frame_type = EVENT_TYPES.get(env.name) or BUS_TYPES.get(env.name)
    elif env.kind == "cmd":
        frame_type = CMD_TYPES.get(env.name)
    else:
        frame_type = RespData
    frame = frame_type.model_validate(env.data) if frame_type is not None else None
    return env, frame


# ---------------------------------------------------------------------------
# EventBus — small asyncio pub/sub (single-loop; not thread-safe)
# ---------------------------------------------------------------------------

_CLOSED = object()


class Subscription:
    """A queue of frames matching the subscribed types. Async-iterable."""

    def __init__(self, bus: "EventBus", types: tuple[type, ...]) -> None:
        self._bus = bus
        self._types = types
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._closed = False

    def _offer(self, frame: Frame) -> None:
        if self._closed:
            return
        if not self._types or isinstance(frame, self._types):
            self._queue.put_nowait(frame)

    async def get(self) -> Frame:
        item = await self._queue.get()
        if item is _CLOSED:
            raise asyncio.CancelledError("subscription closed")
        return item

    def get_nowait(self) -> Frame:
        item = self._queue.get_nowait()
        if item is _CLOSED:
            raise asyncio.QueueEmpty("subscription closed")
        return item

    def empty(self) -> bool:
        return self._queue.empty()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._bus._unsubscribe(self)
            self._queue.put_nowait(_CLOSED)

    def __aiter__(self) -> AsyncIterator[Frame]:
        return self

    async def __anext__(self) -> Frame:
        item = await self._queue.get()
        if item is _CLOSED:
            raise StopAsyncIteration
        return item


class EventBus:
    """In-process pub/sub for :class:`Frame` instances.

    Single asyncio loop only — ``publish`` is ``put_nowait`` under the hood.
    Audio threads must hop through ``loop.call_soon_threadsafe(bus.publish, f)``
    (that wiring lands with the audio pump in W1).
    """

    def __init__(self) -> None:
        self._subs: list[Subscription] = []

    def subscribe(self, *types: type) -> Subscription:
        """Subscribe to frames by class (subclasses match). No types = all."""
        sub = Subscription(self, tuple(types))
        self._subs.append(sub)
        return sub

    def _unsubscribe(self, sub: Subscription) -> None:
        if sub in self._subs:
            self._subs.remove(sub)

    def publish(self, frame: Frame) -> None:
        for sub in list(self._subs):
            sub._offer(frame)

    async def drain(self) -> None:
        """Yield to the loop until every live subscription queue is empty.

        Hangs if a subscriber never consumes — use only in tests/shutdown
        where consumers are known to be running.
        """
        while any(not s.empty() for s in self._subs if not s._closed):
            await asyncio.sleep(0)
