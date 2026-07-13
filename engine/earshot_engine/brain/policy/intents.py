"""Local (no-model) intent classifier (brain.md §2.5/§2.6). W0 stub.

Regex/keyword intents handled in <10ms with zero tokens: cancel
(stop/never mind/cancel/forget it/shut up), continue ("keep going"),
focus switch ("work on <name>"), resume ("pick up where we left off"),
queue management ("clear the queue"), voice-tier request ("read it in the
good voice"). Everything else is NONE and goes to the model.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class IntentKind(enum.StrEnum):
    NONE = "none"
    CANCEL = "cancel"
    CONTINUE = "continue"
    FOCUS_SWITCH = "focus_switch"
    RESUME_SESSION = "resume_session"
    CLEAR_QUEUE = "clear_queue"
    VOICE_TIER = "voice_tier"
    AMENDMENT = "amendment"


@dataclass(frozen=True, slots=True)
class Intent:
    kind: IntentKind
    argument: str = ""  # e.g. the project name for FOCUS_SWITCH


def classify(text: str) -> Intent:
    """Classify one finalized utterance. Pure and synchronous by design."""
    raise NotImplementedError("intent classifier lands in W1 (brain.md §2.6)")
