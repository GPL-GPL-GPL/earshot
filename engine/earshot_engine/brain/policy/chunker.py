"""SentenceChunker + <spoken>/<detail> tag gate (brain.md §2.2). W0 stub.

The latency and cost heart. Consumes streamed text deltas; only <spoken>
content becomes sentence chunks for TTS; <detail> streams to the UI; untagged
mid-turn text is display-only ("raw"). Rules: emit on sentence boundary
(. ! ? ; + space/EOL), min 25 chars, hard flush 1.2s after last emit,
first-chunk-fast (first comma/clause past 40 chars). Scrub pass strips
markdown, replaces URLs with "a link — it's on screen". The tag scanner MUST
handle tags split across deltas (``<spo`` + ``ken>`` — golden-test case).
Missing tags entirely -> speak first 2 sentences + "— there's more on
screen." and bump the compliance counter.
"""

from __future__ import annotations

from dataclasses import dataclass

from ...bus import DeltaChannel


@dataclass(frozen=True, slots=True)
class Chunk:
    """One speakable/displayable piece of a turn's text stream."""

    turn_id: str
    seq: int
    text: str
    channel: DeltaChannel  # "spoken" -> TTS, "detail"/"raw" -> screen only
    is_final: bool = False


class SentenceChunker:
    """Stateful per-turn delta -> Chunk splitter. W0 stub."""

    MIN_CHARS = 25
    FIRST_CHUNK_FAST_CHARS = 40
    FLUSH_AFTER_S = 1.2

    def __init__(self, turn_id: str) -> None:
        self._turn_id = turn_id

    def feed(self, delta: str, *, now: float) -> list[Chunk]:
        """Consume one text delta; return zero or more completed chunks."""
        raise NotImplementedError("SentenceChunker lands in W1 (brain.md §2.2)")

    def flush(self, *, now: float) -> list[Chunk]:
        """End of turn: emit whatever is buffered (tag-fallback path included)."""
        raise NotImplementedError("SentenceChunker lands in W1 (brain.md §2.2)")
