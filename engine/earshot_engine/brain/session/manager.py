"""SessionManager — exactly one active ClaudeSDKClient (brain.md §3). W0 stub.

Focus is a property of the session: switching focus ends the current client
(recording session_id/focus/ts in the registry) and starts a new one with
``cwd=<project dir>`` (or resumes that focus's previous session if idle
< 2h). Home anchor: ``cwd=%USERPROFILE%``, ``add_dirs=[~/projects]``.
Idle timeout 2h -> archive to state/sessions.json; "pick up where we left
off" resumes the archived id. Rotate-on-edit: any system-prompt/config/model
change means a NEW session id (the CLI freezes the prompt at creation —
salvaged lesson).
"""

from __future__ import annotations

from ..transport.base import BrainTransport


class SessionManager:
    """Owns the single live transport + the archived-session registry. W0 stub."""

    IDLE_TIMEOUT_S = 2 * 60 * 60

    def __init__(self) -> None:
        self._active: BrainTransport | None = None

    async def start_session(self, *, focus: str | None, resume_session_id: str | None = None) -> None:
        raise NotImplementedError("SessionManager lands in W1 (brain.md §3)")

    async def switch_focus(self, focus: str) -> None:
        raise NotImplementedError("SessionManager lands in W1 (brain.md §3)")

    async def archive_idle(self) -> None:
        raise NotImplementedError("SessionManager lands in W1 (brain.md §3)")

    def resumable_session_for(self, focus: str) -> str | None:
        raise NotImplementedError("SessionManager lands in W1 (brain.md §3)")
