"""ProjectRegistry — ~/projects scan + fuzzy voice-name resolution (brain.md §3).

W0 stub. Scans ``~/projects`` at startup and on demand (dir name, is-git,
has-CLAUDE.md), keeps a voice alias map ("call this project *platform*"),
and resolves fuzzy spoken names ("work on gabes platform") to project dirs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Project:
    name: str
    path: Path
    is_git: bool
    has_claude_md: bool


class ProjectRegistry:
    """Voice-name -> project resolution. W0 stub."""

    def __init__(self, projects_root: Path | None = None) -> None:
        self._root = projects_root or (Path.home() / "projects")

    def scan(self) -> list[Project]:
        raise NotImplementedError("ProjectRegistry lands in W1 (brain.md §3)")

    def resolve(self, spoken_name: str) -> Project | None:
        raise NotImplementedError("ProjectRegistry lands in W1 (brain.md §3)")

    def add_alias(self, alias: str, project_name: str) -> None:
        raise NotImplementedError("ProjectRegistry lands in W1 (brain.md §3)")
