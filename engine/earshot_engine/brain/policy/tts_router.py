"""Tier decision + CreditLedger (brain.md §2.3). W0 stub.

Every speech item carries a tier: ack_cue -> local clip; tool_note -> Kokoro;
sentence_chunk -> Kokoro unless a presence moment (turn > 45s, explicit
"good voice" request — sticky, or greeting of the day) upgrades it to
ElevenLabs Flash. Tier decided at the FIRST chunk of the final answer (no
mid-reply voice switch). CreditLedger persists to
%LOCALAPPDATA%/earshot2/credits.json: daily reply allowance (default 20) +
monthly char budget (default 180k); below 15% remaining -> auto-degrade to
Kokoro with a one-time spoken notice; EL API failure -> silent Kokoro
fallback.
"""

from __future__ import annotations

from ...bus import VoiceTier


class CreditLedger:
    """Persisted ElevenLabs spend tracking. W0 stub."""

    DAILY_REPLY_ALLOWANCE = 20
    MONTHLY_CHAR_BUDGET = 180_000
    DEGRADE_AT_REMAINING = 0.15

    def record_chars(self, count: int) -> None:
        raise NotImplementedError("CreditLedger lands in W1/W2 (brain.md §2.3)")

    def degraded(self) -> bool:
        raise NotImplementedError("CreditLedger lands in W1/W2 (brain.md §2.3)")


class TierRouter:
    """Per-utterance voice-tier decision. W0 stub."""

    PRESENCE_TURN_SECONDS = 45.0

    def __init__(self, ledger: CreditLedger) -> None:
        self._ledger = ledger

    def decide(
        self,
        *,
        turn_duration_s: float,
        explicit_premium: bool,
        is_greeting: bool,
    ) -> VoiceTier:
        raise NotImplementedError("TierRouter lands in W2 (brain.md §2.3)")
