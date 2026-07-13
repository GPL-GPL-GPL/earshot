"""NarrationGovernor — PreToolUse hook -> governed tool notes (brain.md §2.4).

W0 stub. Rules: silent until turn age > 10s; >= 12s between spoken notes;
dedupe consecutive same-tool notes; coalesce bursts (>=3 tool calls in a
window -> "running a few commands"). Templates from tool_name + tool_input
(Edit/Write -> "editing app dot py"; Bash classified by command head;
WebSearch -> "searching the web for ..."). Notes are lowest priority and
droppable — never spoken over a final-answer chunk, never queued when stale.
The hook callback must never block or raise (returns {} always — Risk R4).
"""

from __future__ import annotations


class NarrationGovernor:
    """Turns raw tool-use events into rare, humanized spoken notes. W0 stub."""

    SILENT_THRESHOLD_S = 10.0
    MIN_GAP_S = 12.0
    COALESCE_BURST = 3

    def __init__(self) -> None:
        self._turn_started_at: float | None = None

    def on_turn_start(self, *, now: float) -> None:
        raise NotImplementedError("NarrationGovernor lands in W1 (brain.md §2.4)")

    def on_pre_tool_use(self, tool_name: str, tool_input: dict, *, now: float) -> str | None:
        """Return a speakable note, or None to stay silent (the common case)."""
        raise NotImplementedError("NarrationGovernor lands in W1 (brain.md §2.4)")

    def on_post_tool_use(self, tool_name: str, ok: bool, *, now: float) -> None:
        """Record failures for the turn log only — never spoken."""
        raise NotImplementedError("NarrationGovernor lands in W1 (brain.md §2.4)")
