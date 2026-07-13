"""server.py — handshake auth, envelope shape, cmd->resp echo, fan-out."""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from earshot_engine.bus import EngineState, EventBus, RmsEvent, now_ms
from earshot_engine.config import Config
from earshot_engine.server import EngineServer
from earshot_engine.state import StateMachine

TOKEN = "test-token-0123456789abcdef0123456789abcdef"  # 32+ chars per protocol


@pytest.fixture
async def rig(tmp_path, capsys):
    """A running server on an ephemeral port + its bus/machine/config."""
    bus = EventBus()
    machine = StateMachine(bus, initial=EngineState.IDLE)
    config = Config(path=tmp_path / "config.toml")
    server = EngineServer(bus=bus, config=config, machine=machine, token=TOKEN, port=0)
    await server.start()
    try:
        yield {"server": server, "bus": bus, "machine": machine, "config": config}
    finally:
        await server.close()


def url(server: EngineServer, token: str | None = TOKEN) -> str:
    query = f"/?token={token}" if token is not None else "/"
    return f"ws://127.0.0.1:{server.port}{query}"


async def recv_until(ws, pred, timeout=5.0):
    """Read envelopes until one matches pred (heartbeats interleave freely)."""
    async with asyncio.timeout(timeout):
        while True:
            msg = json.loads(await ws.recv())
            if pred(msg):
                return msg


def assert_envelope_shape(msg: dict):
    assert set(msg) == {"v", "seq", "ts", "kind", "name", "data"}
    assert msg["v"] == 1
    assert isinstance(msg["seq"], int)
    assert isinstance(msg["ts"], (int, float))
    assert msg["kind"] in ("event", "cmd", "resp")
    assert isinstance(msg["name"], str)
    assert isinstance(msg["data"], dict)


# ---------------------------------------------------------------------------
# handshake / auth
# ---------------------------------------------------------------------------


async def test_hello_line_shape(rig, capsys):
    line = rig["server"].hello_line()
    hello = json.loads(line)
    assert hello == {"event": "hello", "port": rig["server"].port, "token": TOKEN}
    assert 32 <= len(hello["token"]) <= 64
    # start() printed it to stdout exactly once
    out = capsys.readouterr().out
    assert out.count('"event": "hello"') == 1


async def test_connect_with_token_gets_state_snapshot(rig):
    async with connect(url(rig["server"])) as ws:
        first = json.loads(await asyncio.wait_for(ws.recv(), 5))
        assert_envelope_shape(first)
        assert first["kind"] == "event"
        assert first["name"] == "state"
        assert first["data"]["state"] == "idle"


async def test_connect_without_token_rejected(rig):
    with pytest.raises(InvalidStatus) as exc_info:
        async with connect(url(rig["server"], token=None)):
            pass
    assert exc_info.value.response.status_code == 401


async def test_connect_with_wrong_token_rejected(rig):
    with pytest.raises(InvalidStatus) as exc_info:
        async with connect(url(rig["server"], token="wrong-" + "x" * 32)):
            pass
    assert exc_info.value.response.status_code == 401


# ---------------------------------------------------------------------------
# heartbeat + bus fan-out
# ---------------------------------------------------------------------------


async def test_heartbeat_state_and_rms_within_2s(rig):
    async with connect(url(rig["server"])) as ws:
        names = set()
        async with asyncio.timeout(4):
            while not {"state", "rms"} <= names:
                msg = json.loads(await ws.recv())
                assert_envelope_shape(msg)
                names.add(msg["name"])


async def test_bus_event_fans_out_to_all_clients(rig):
    async with connect(url(rig["server"])) as ws1, connect(url(rig["server"])) as ws2:
        rig["bus"].publish(RmsEvent(mic=0.25, out=0.5, vad=0.75))
        for ws in (ws1, ws2):
            msg = await recv_until(
                ws, lambda m: m["name"] == "rms" and m["data"]["mic"] == 0.25
            )
            assert msg["data"] == {"mic": 0.25, "out": 0.5, "vad": 0.75}


async def test_state_transition_broadcast(rig):
    async with connect(url(rig["server"])) as ws:
        rig["machine"].to(EngineState.LISTENING, detail="test wake")
        msg = await recv_until(
            ws, lambda m: m["name"] == "state" and m["data"]["state"] == "listening"
        )
        assert msg["data"]["detail"] == "test wake"


# ---------------------------------------------------------------------------
# cmd -> resp
# ---------------------------------------------------------------------------


def cmd_envelope(seq: int, name: str, data: dict | None = None) -> str:
    return json.dumps(
        {"v": 1, "seq": seq, "ts": now_ms(), "kind": "cmd", "name": name, "data": data or {}}
    )


async def test_settings_get_echoes_seq(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(7, "settings.get"))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp")
        assert_envelope_shape(msg)
        assert msg["name"] == "settings.get"
        assert msg["data"]["reply_to"] == 7
        assert msg["data"]["ok"] is True
        assert msg["data"]["result"]["settings"]["server"]["port"] > 0
        assert msg["data"]["result"]["settings"]["tts"]["router_mode"] == "tiered"


async def test_settings_patch_applies_and_persists(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(
            cmd_envelope(9, "settings.patch", {"patch": {"tts": {"follow_up_ms": 9000}}})
        )
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 9)
        assert msg["data"]["ok"] is True
        assert msg["data"]["result"]["settings"]["tts"]["follow_up_ms"] == 9000
    assert rig["config"].tts.follow_up_ms == 9000
    assert rig["config"].path.is_file(), "settings.patch must persist to TOML"


async def test_settings_patch_unknown_key_fails_closed(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(10, "settings.patch", {"patch": {"tts": {"bogus": 1}}}))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 10)
        assert msg["data"]["ok"] is False
        assert "bogus" in msg["data"]["error"]


async def test_mute_set_cycles_state(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(11, "mute.set", {"muted": True}))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 11)
        assert msg["data"]["ok"] is True
        assert msg["data"]["result"]["state"] == "muted"

        await ws.send(cmd_envelope(12, "mute.set", {"muted": False}))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 12)
        assert msg["data"]["ok"] is True
        assert msg["data"]["result"]["state"] == "idle"

        # unmuting while already idle is an invalid transition -> ok:false
        await ws.send(cmd_envelope(13, "mute.set", {"muted": False}))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 13)
        assert msg["data"]["ok"] is False
        assert "invalid state transition" in msg["data"]["error"]


async def test_interrupt_acks(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(14, "interrupt"))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 14)
        assert msg["data"]["ok"] is True


async def test_devices_list_shape(rig):
    """Real sounddevice enumeration; shape always matches device.changed."""
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(15, "devices.list"))
        msg = await recv_until(
            ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 15, timeout=15
        )
        if msg["data"]["ok"]:
            result = msg["data"]["result"]
            assert isinstance(result["inputs"], list)
            assert isinstance(result["outputs"], list)
            assert "selected_input" in result and "selected_output" in result
        else:
            assert msg["data"]["error"]  # honest failure on audio-less machines


async def test_unimplemented_and_unknown_cmds(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(16, "sessions.list", {"limit": 5}))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 16)
        assert msg["data"]["ok"] is False
        assert "not implemented" in msg["data"]["error"]

        await ws.send(cmd_envelope(17, "bogus.cmd"))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 17)
        assert msg["data"]["ok"] is False
        assert "unknown cmd" in msg["data"]["error"]


async def test_malformed_payload_gets_error_resp(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send(cmd_envelope(18, "mute.set", {"muted": "yes-ish"}))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 18)
        assert msg["data"]["ok"] is False
        assert "mute.set" in msg["data"]["error"]


async def test_malformed_envelope_is_dropped_not_fatal(rig):
    async with connect(url(rig["server"])) as ws:
        await ws.send("this is not json")
        await ws.send(json.dumps({"nope": True}))
        # connection survives and still answers cmds
        await ws.send(cmd_envelope(19, "settings.get"))
        msg = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 19)
        assert msg["data"]["ok"] is True
