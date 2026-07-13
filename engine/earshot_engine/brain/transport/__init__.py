"""Brain transports — how turns reach Claude (brain.md §1).

PRIMARY: sdk_transport (ClaudeSDKClient, in-process). FALLBACK: cli_transport
(persistent ``claude -p`` stream-json wrapper, port of salvage claude_cli.rs).
Both implement :class:`earshot_engine.brain.transport.base.BrainTransport`.
"""
