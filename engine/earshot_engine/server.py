"""Loopback WS server — the engine's single client-facing surface.

* Listens on 127.0.0.1 only; auth = ``?token=...`` query param checked during
  the HTTP upgrade (bad/missing token -> 401, no WS session).
* At boot prints EXACTLY ONE stdout line — the handshake the shell parses
  (protocol "handshake" section): ``{"event":"hello","port":...,"token":"..."}``.
  Nothing else the engine writes may touch stdout in ``run`` mode.
* Fans out every bus event as an ``event`` envelope to all clients; answers
  ``cmd`` envelopes with ``resp`` envelopes (``data.reply_to`` echoes the
  cmd's ``seq``).
* Heartbeat: re-broadcasts the current state (and an rms frame if none has
  been published recently) at least every 2s so clients can detect a hung
  engine.

W0 cmd surface: interrupt, mute.set, settings.get, settings.patch,
devices.list (real, via sounddevice), say.text (SAPI demo speech — replaced
by the brain dispatch in W1). Everything else in the protocol answers
``ok:false, error:"...not implemented in W0..."``.
"""

from __future__ import annotations

import asyncio
import http
import itertools
import json
import secrets
import sys
import time
from typing import Any, Awaitable, Callable

from pydantic import ValidationError
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .bus import (
    CMD_TYPES,
    EVENT_TYPES,
    NAME_BY_TYPE,
    CancelSay,
    DevicesListCmd,
    Envelope,
    EventBus,
    Frame,
    InterruptCmd,
    MuteSetCmd,
    RespData,
    RmsEvent,
    SayStatus,
    SayTextCmd,
    SettingsGetCmd,
    SettingsPatchCmd,
    TtsEndEvent,
    TtsEngine,
    TtsStartEvent,
    VoiceTier,
    now_ms,
)
from .config import Config
from .state import EngineState, InvalidTransition, StateMachine
from .tts_hello import speak

HEARTBEAT_INTERVAL_S = 1.5  # protocol promise: state/rms at least every 2s


def make_token() -> str:
    """48 hex chars — inside the protocol handshake's 32..64 length bounds."""
    return secrets.token_hex(24)


class EngineServer:
    def __init__(
        self,
        *,
        bus: EventBus,
        config: Config,
        machine: StateMachine,
        token: str,
        host: str | None = None,
        port: int | None = None,
    ) -> None:
        self._bus = bus
        self._config = config
        self._machine = machine
        self._token = token
        self._host = host if host is not None else config.server.host
        self._port = port if port is not None else config.server.port
        self._clients: set[ServerConnection] = set()
        self._seq = itertools.count(1)
        self._server: Server | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._sub = None
        self._hello_printed = False
        self._last_rms_broadcast = 0.0
        self._handlers: dict[str, Callable[[Any], Awaitable[dict[str, Any]]]] = {
            "interrupt": self._cmd_interrupt,
            "mute.set": self._cmd_mute_set,
            "settings.get": self._cmd_settings_get,
            "settings.patch": self._cmd_settings_patch,
            "devices.list": self._cmd_devices_list,
            "say.text": self._cmd_say_text,
        }

    @property
    def port(self) -> int:
        return self._port

    @property
    def token(self) -> str:
        return self._token

    def hello_line(self) -> str:
        return json.dumps({"event": "hello", "port": self._port, "token": self._token})

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> int:
        """Bind, start heartbeat + bus fan-out, print the one hello line."""
        self._server = await serve(
            self._handler, self._host, self._port, process_request=self._auth
        )
        # resolve the real port (tests bind port 0)
        self._port = self._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self._sub = self._bus.subscribe(*EVENT_TYPES.values())
        self._tasks = [
            asyncio.create_task(self._pump_bus(), name="ws-bus-pump"),
            asyncio.create_task(self._heartbeat(), name="ws-heartbeat"),
        ]
        if not self._hello_printed:
            print(self.hello_line(), flush=True)  # THE handshake line — stdout, once
            self._hello_printed = True
        return self._port

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        if self._sub is not None:
            self._sub.close()
            self._sub = None
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- auth + connection handling -------------------------------------------

    def _auth(self, connection: ServerConnection, request: Any):
        """Reject the HTTP upgrade unless ?token= matches (constant-time)."""
        from urllib.parse import parse_qs, urlsplit

        supplied = (parse_qs(urlsplit(request.path).query).get("token") or [""])[0]
        if not supplied or not secrets.compare_digest(supplied, self._token):
            return connection.respond(
                http.HTTPStatus.UNAUTHORIZED, "unauthorized: missing or bad token\n"
            )
        return None

    async def _handler(self, ws: ServerConnection) -> None:
        self._clients.add(ws)
        try:
            # immediate state snapshot so a fresh client renders instantly
            await ws.send(self._event_json(self._machine.snapshot()))
            async for raw in ws:
                await self._on_message(ws, raw)
        except ConnectionClosed:
            pass
        finally:
            self._clients.discard(ws)

    # -- inbound ---------------------------------------------------------------

    async def _on_message(self, ws: ServerConnection, raw: str | bytes) -> None:
        try:
            env = Envelope.model_validate_json(raw)
        except ValidationError as exc:
            print(f"engine.server: dropping malformed envelope: {exc}", file=sys.stderr)
            return
        if env.kind != "cmd":
            # clients only send cmds; events/resps from clients are ignored
            return
        resp = await self._dispatch_cmd(env)
        try:
            await ws.send(self._envelope_json("resp", env.name, resp.model_dump(mode="json")))
        except ConnectionClosed:
            pass

    async def _dispatch_cmd(self, env: Envelope) -> RespData:
        cmd_type = CMD_TYPES.get(env.name)
        if cmd_type is None:
            return RespData(reply_to=env.seq, ok=False, error=f"unknown cmd: {env.name}")
        try:
            cmd = cmd_type.model_validate(env.data)
        except ValidationError as exc:
            return RespData(reply_to=env.seq, ok=False, error=f"bad {env.name} payload: {exc}")
        handler = self._handlers.get(env.name)
        if handler is None:
            return RespData(
                reply_to=env.seq,
                ok=False,
                error=f"cmd {env.name!r} is not implemented in the W0 skeleton",
            )
        try:
            result = await handler(cmd)
            return RespData(reply_to=env.seq, ok=True, result=result)
        except InvalidTransition as exc:
            return RespData(reply_to=env.seq, ok=False, error=str(exc))
        except Exception as exc:  # never let a cmd kill the connection
            return RespData(reply_to=env.seq, ok=False, error=f"{type(exc).__name__}: {exc}")

    # -- cmd handlers ------------------------------------------------------------

    async def _cmd_interrupt(self, _cmd: InterruptCmd) -> dict[str, Any]:
        # W0: no playout exists yet; publish the cancel frame so the (future)
        # TTS side and the brain both see it. State is not touched here — the
        # barge-in cascade owns that in W2.
        self._bus.publish(CancelSay(utterance_id=None))
        return {}

    async def _cmd_mute_set(self, cmd: MuteSetCmd) -> dict[str, Any]:
        if cmd.muted:
            self._machine.to(EngineState.MUTED, detail="mute.set")
        else:
            self._machine.to(EngineState.IDLE, detail="unmuted")
        return {"state": self._machine.state.value}

    async def _cmd_settings_get(self, _cmd: SettingsGetCmd) -> dict[str, Any]:
        return {"settings": self._config.to_dict()}

    async def _cmd_settings_patch(self, cmd: SettingsPatchCmd) -> dict[str, Any]:
        self._config.patch(cmd.patch)  # raises ValueError on unknown keys
        self._config.save()
        return {"settings": self._config.to_dict()}

    async def _cmd_devices_list(self, _cmd: DevicesListCmd) -> dict[str, Any]:
        return await asyncio.to_thread(_query_devices, self._config)

    async def _cmd_say_text(self, cmd: SayTextCmd) -> dict[str, Any]:
        """W0 demo speech: typed text -> SAPI, driving the real state walk.

        The design routes say.text through the brain as utterance{source:
        hud_text}; W0 has no brain loop, so this speaks directly and walks
        IDLE -> LISTENING -> THINKING -> SPEAKING -> IDLE so the pill renders
        the turn honestly. The brain dispatch replaces this in W1.
        """
        text = cmd.text.strip()
        if not text:
            raise ValueError("say.text: empty text")
        if self._machine.state is not EngineState.IDLE:
            raise RuntimeError(
                f"engine busy ({self._machine.state.value}); try again when idle"
            )
        utterance_id = f"u-{secrets.token_hex(4)}"
        turn_id = f"t-{secrets.token_hex(4)}"
        for hop in (EngineState.LISTENING, EngineState.THINKING, EngineState.SPEAKING):
            self._machine.to(hop, detail="say.text")
        self._bus.publish(
            TtsStartEvent(
                utterance_id=utterance_id,
                turn_id=turn_id,
                engine=TtsEngine.SAPI,
                tier=VoiceTier.ROUTINE,
                text=text,
            )
        )
        ok = await speak(text)
        self._bus.publish(
            TtsEndEvent(
                utterance_id=utterance_id,
                status=SayStatus.COMPLETED if ok else SayStatus.FAILED,
                text_spoken=text if ok else "",
                chars_spoken=len(text) if ok else 0,
            )
        )
        self._machine.to(EngineState.IDLE, detail="say.text done")
        if not ok:
            raise RuntimeError("SAPI speech failed (see engine stderr)")
        return {"utterance_id": utterance_id, "chars_spoken": len(text)}

    # -- outbound -----------------------------------------------------------------

    def _envelope_json(self, kind: str, name: str, data: dict[str, Any]) -> str:
        env = Envelope(seq=next(self._seq), ts=now_ms(), kind=kind, name=name, data=data)  # type: ignore[arg-type]
        return env.model_dump_json()

    def _event_json(self, frame: Frame) -> str:
        return self._envelope_json("event", NAME_BY_TYPE[type(frame)], frame.model_dump(mode="json"))

    async def _broadcast(self, text: str) -> None:
        dead: list[ServerConnection] = []
        for ws in list(self._clients):
            try:
                await ws.send(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    async def _pump_bus(self) -> None:
        """Fan every WS-visible bus event out to all clients."""
        assert self._sub is not None
        async for frame in self._sub:
            name = NAME_BY_TYPE.get(type(frame))
            if name is None:
                continue
            if isinstance(frame, RmsEvent):
                self._last_rms_broadcast = time.monotonic()
            await self._broadcast(self._envelope_json("event", name, frame.model_dump(mode="json")))

    async def _heartbeat(self) -> None:
        while True:
            await self._broadcast(self._event_json(self._machine.snapshot()))
            if time.monotonic() - self._last_rms_broadcast > 2.0:
                await self._broadcast(self._event_json(RmsEvent(mic=0.0, out=0.0, vad=0.0)))
            await asyncio.sleep(HEARTBEAT_INTERVAL_S)


def _query_devices(config: Config) -> dict[str, Any]:
    """Real device enumeration (matches the device.changed event shape)."""
    import sounddevice as sd  # lazy: PortAudio init only when asked

    devices = sd.query_devices()
    inputs = [d["name"] for d in devices if d.get("max_input_channels", 0) > 0]
    outputs = [d["name"] for d in devices if d.get("max_output_channels", 0) > 0]

    def pick(names: list[str], needle: str) -> str | None:
        if needle:
            for name in names:
                if needle.lower() in name.lower():
                    return name
        return None

    return {
        "inputs": inputs,
        "outputs": outputs,
        "selected_input": pick(inputs, config.audio.input_device),
        "selected_output": pick(outputs, config.audio.output_device),
    }
