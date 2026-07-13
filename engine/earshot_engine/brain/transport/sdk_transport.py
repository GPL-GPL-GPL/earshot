"""PRIMARY transport: ClaudeSDKClient wrapper (W0 stub — lands in W1).

Planned shape (brain.md §1):
* ``ClaudeSDKClient`` in streaming-input mode, ``include_partial_messages=True``,
  ``permission_mode="bypassPermissions"``, in-process ``PreToolUse`` hooks
  bridged to the NarrationGovernor.
* **Auth guardrails**: scrub ``ANTHROPIC_API_KEY``/``ANTHROPIC_AUTH_TOKEN``
  from the env passed via ``ClaudeAgentOptions.env`` so the CLI can only
  resolve subscription OAuth; startup probe = one tiny turn asserting
  ``ResultMessage.total_cost_usd`` is 0/absent (Risk R1).
* ``interrupt()`` then drain ``receive_response()`` before the next query.
* Graceful degrade when partial messages regress: speak from the final
  ``<spoken>`` block (Risk R2).

The ``claude-agent-sdk`` dependency is deliberately absent in W0.
"""

from __future__ import annotations

from typing import AsyncIterator

from .base import BrainTransport, TurnEvent


class SdkTransport(BrainTransport):
    """ClaudeSDKClient-backed transport. NOT IMPLEMENTED in W0."""

    def __init__(self, *, cwd: str | None = None, system_prompt: str | None = None) -> None:
        self._cwd = cwd
        self._system_prompt = system_prompt

    async def start(self) -> None:
        raise NotImplementedError("SdkTransport lands in W1 (brain.md build order step 1)")

    async def send_user_message(self, text: str, *, turn_id: str) -> None:
        raise NotImplementedError("SdkTransport lands in W1")

    def events(self) -> AsyncIterator[TurnEvent]:
        raise NotImplementedError("SdkTransport lands in W1")

    async def interrupt(self) -> None:
        raise NotImplementedError("SdkTransport lands in W1")

    async def close(self) -> None:
        raise NotImplementedError("SdkTransport lands in W1")
