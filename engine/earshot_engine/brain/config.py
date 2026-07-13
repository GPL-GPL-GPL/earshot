"""Brain policy thresholds — all user-tunable (brain.md §5). Declarative only.

Defaults are the design-doc constants; this dataclass is real (it is just
data), but nothing consumes it until the policy modules land in W1.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class BrainConfig:
    # §2.1 acks
    ack_timer_ms: int = 900
    # §2.4 narration
    narration_silent_threshold_s: float = 10.0
    narration_min_gap_s: float = 12.0
    narration_coalesce_burst: int = 3
    # §2.7 queueing
    queue_depth: int = 2
    merge_window_s: float = 5.0
    # §3 sessions
    idle_timeout_s: int = 2 * 60 * 60
    # §2.3 budgets
    daily_reply_allowance: int = 20
    monthly_char_budget: int = 180_000
    degrade_at_remaining: float = 0.15
