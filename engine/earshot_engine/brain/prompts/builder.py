"""Renders system_v2.md; prompt hash keys session rotation (brain.md §5). W0 stub.

Template variables: ``{focus_block}``, ``{turn_log_path}``, ``{projects_list}``.
The hash of the RENDERED prompt keys rotate-on-edit: if it changes, the
SessionManager must start a new session id (the CLI freezes the system prompt
at session creation — salvaged lesson, brain.md §3).
"""

from __future__ import annotations

from pathlib import Path

SYSTEM_PROMPT_PATH = Path(__file__).with_name("system_v2.md")


def render_system_prompt(*, focus_block: str, turn_log_path: str, projects_list: str) -> str:
    """Load system_v2.md and substitute the three template variables."""
    raise NotImplementedError("prompt builder lands in W1 (brain.md §5 build order)")


def prompt_hash(rendered: str) -> str:
    """Stable hash of the rendered prompt (keys session rotation)."""
    raise NotImplementedError("prompt builder lands in W1 (brain.md §5 build order)")
