"""Turn log — %LOCALAPPDATA%/earshot2/turns.jsonl (brain.md §3). W0 stub.

Port + extension of salvage fleet-5 ``session_log.rs`` TurnRecord: one JSON
line per turn, append-only, best-effort writes, corruption-tolerant reads
(bad lines skipped, never fatal). The system prompt tells the agent this
path exists, so "what did we do yesterday" is a Read/Grep away.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True, slots=True)
class TurnRecord:
    ts_ms: int
    session_id: str
    focus: str
    user: str
    spoken: str
    tool_uses: int
    duration_ms: int
    interrupted: bool
    tts_tier: str
    model: str


class TurnLog:
    """Append-only JSONL writer/reader for TurnRecords. W0 stub."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path  # None -> %LOCALAPPDATA%/earshot2/turns.jsonl

    def append(self, record: TurnRecord) -> None:
        raise NotImplementedError("TurnLog lands in W1 (brain.md §3)")

    def read_all(self) -> Iterator[TurnRecord]:
        """Yields valid records; silently skips corrupt lines."""
        raise NotImplementedError("TurnLog lands in W1 (brain.md §3)")
