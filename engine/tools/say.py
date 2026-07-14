# /// script
# requires-python = ">=3.12"
# dependencies = ["websockets>=13"]
# ///
"""Send say.text to a running engine and wait for the reply.

    uv run engine/tools/say.py hello there, this is earshot speaking

Targets ws://127.0.0.1:8517/?token=dev (the dev.ps1 loop) unless EARSHOT_WS
is set. The engine speaks the text via SAPI; the pill walks
listening -> thinking -> speaking while it talks.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import websockets

DEFAULT_WS = "ws://127.0.0.1:8517/?token=dev"


async def main() -> int:
    text = " ".join(sys.argv[1:]).strip() or "Hello. This is Earshot, speaking on demand."
    url = os.environ.get("EARSHOT_WS", DEFAULT_WS)
    async with websockets.connect(url) as ws:
        await ws.send(
            json.dumps(
                {
                    "v": 1,
                    "seq": 1,
                    "ts": int(time.time() * 1000),
                    "kind": "cmd",
                    "name": "say.text",
                    "data": {"text": text},
                }
            )
        )
        # resp arrives after speech finishes (the handler awaits SAPI)
        async with asyncio.timeout(120):
            while True:
                msg = json.loads(await ws.recv())
                if msg["kind"] == "resp" and msg["data"].get("reply_to") == 1:
                    if msg["data"]["ok"]:
                        print(f"spoken ({msg['data']['result']['chars_spoken']} chars)")
                        return 0
                    print(f"error: {msg['data']['error']}", file=sys.stderr)
                    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
