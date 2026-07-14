"""say.text — W0 demo speech path: state walk + tts events + resp echo.

The resp (sent directly by the cmd path) and bus events (fanned out by the
pump task) have no relative ordering guarantee on the wire, so these tests
collect frames until the resp lands and assert on the whole set.
"""

from __future__ import annotations

import asyncio
import json

from websockets.asyncio.client import connect

from earshot_engine.bus import EngineState, now_ms

from test_server import recv_until, rig, url  # noqa: F401  (rig fixture)


def say_envelope(seq: int, text: str) -> str:
    return json.dumps(
        {"v": 1, "seq": seq, "ts": now_ms(), "kind": "cmd", "name": "say.text", "data": {"text": text}}
    )


async def collect_through_resp(ws, reply_to: int, timeout: float = 5.0) -> list[dict]:
    """Read frames until the resp for ``reply_to`` arrives, then drain briefly
    so bus events published before the resp (but pumped after) are included."""
    frames: list[dict] = []
    async with asyncio.timeout(timeout):
        while True:
            msg = json.loads(await ws.recv())
            frames.append(msg)
            if msg["kind"] == "resp" and msg["data"]["reply_to"] == reply_to:
                break
    while True:
        try:
            async with asyncio.timeout(0.25):
                frames.append(json.loads(await ws.recv()))
        except TimeoutError:
            return frames


def by_name(frames: list[dict], name: str) -> list[dict]:
    return [f for f in frames if f["kind"] == "event" and f["name"] == name]


async def test_say_text_speaks_and_walks_states(rig, monkeypatch):  # noqa: F811
    spoken: list[str] = []

    async def fake_speak(text: str, **_kw) -> bool:
        spoken.append(text)
        return True

    monkeypatch.setattr("earshot_engine.server.speak", fake_speak)

    async with connect(url(rig["server"])) as ws:
        await ws.send(say_envelope(42, "testing one two"))
        frames = await collect_through_resp(ws, reply_to=42)

    resp = next(f for f in frames if f["kind"] == "resp")
    assert resp["data"]["ok"] is True
    assert resp["data"]["result"]["chars_spoken"] == len("testing one two")

    (start,) = by_name(frames, "tts.start")
    assert start["data"]["text"] == "testing one two"
    assert start["data"]["engine"] == "sapi"
    (end,) = by_name(frames, "tts.end")
    assert end["data"]["status"] == "completed"

    states = [f["data"]["state"] for f in by_name(frames, "state")]
    for expected in ("listening", "thinking", "speaking", "idle"):
        assert expected in states, f"missing state {expected!r} in {states}"

    assert spoken == ["testing one two"]
    assert rig["machine"].state is EngineState.IDLE


async def test_say_text_rejected_when_busy(rig, monkeypatch):  # noqa: F811
    async def fake_speak(_text: str, **_kw) -> bool:  # must not be reached
        raise AssertionError("speak called while busy")

    monkeypatch.setattr("earshot_engine.server.speak", fake_speak)
    rig["machine"].to(EngineState.LISTENING)

    async with connect(url(rig["server"])) as ws:
        await ws.send(say_envelope(7, "should not speak"))
        resp = await recv_until(ws, lambda m: m["kind"] == "resp" and m["data"]["reply_to"] == 7)
        assert resp["data"]["ok"] is False
        assert "busy" in resp["data"]["error"]
    assert rig["machine"].state is EngineState.LISTENING


async def test_say_text_failed_speech_still_returns_to_idle(rig, monkeypatch):  # noqa: F811
    async def fake_speak(_text: str, **_kw) -> bool:
        return False

    monkeypatch.setattr("earshot_engine.server.speak", fake_speak)

    async with connect(url(rig["server"])) as ws:
        await ws.send(say_envelope(9, "doomed"))
        frames = await collect_through_resp(ws, reply_to=9)

    resp = next(f for f in frames if f["kind"] == "resp")
    assert resp["data"]["ok"] is False
    (end,) = by_name(frames, "tts.end")
    assert end["data"]["status"] == "failed"
    assert rig["machine"].state is EngineState.IDLE
