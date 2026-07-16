"""FALLBACK transport: persistent ``claude -p`` stream-json wrapper (stub).

Only finished if the SDK path breaks (brain.md §1 "keep warm, don't build
twice"). It ports the proven recipe from salvage
``git show main:variant-b-tauri/src-tauri/src/claude_cli.rs`` (in
C:/Users/gabeb/projects/earshot-archive/earshot): ``claude -p --output-format stream-json
--verbose --include-partial-messages --input-format stream-json``, uuid5
session ids, resume-then-session-id retry, rotate-session-on-prompt-edit,
graceful degrade when ``--include-partial-messages`` is rejected, and the
``~/.local/bin/claude.exe`` Windows path fallback. Worst-case degraded mode:
the per-turn spawn recipe (proven in v1, 1-3s spawn cost, no interrupt).
"""

from __future__ import annotations

from typing import AsyncIterator

from .base import BrainTransport, TurnEvent


class CliTransport(BrainTransport):
    """Persistent CLI wrapper. NOT IMPLEMENTED — build only if the SDK path fails."""

    def __init__(self, *, cwd: str | None = None, system_prompt: str | None = None) -> None:
        self._cwd = cwd
        self._system_prompt = system_prompt

    async def start(self) -> None:
        raise NotImplementedError("CliTransport is the R1 fallback; not built unless needed")

    async def send_user_message(self, text: str, *, turn_id: str) -> None:
        raise NotImplementedError("CliTransport is the R1 fallback; not built unless needed")

    def events(self) -> AsyncIterator[TurnEvent]:
        raise NotImplementedError("CliTransport is the R1 fallback; not built unless needed")

    async def interrupt(self) -> None:
        raise NotImplementedError("CliTransport is the R1 fallback; not built unless needed")

    async def close(self) -> None:
        raise NotImplementedError("CliTransport is the R1 fallback; not built unless needed")
