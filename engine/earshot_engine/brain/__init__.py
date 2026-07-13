"""The brain — Claude agent + conversation policy (W0: SCAFFOLD ONLY).

Layout mirrors docs/design/brain.md §5. Nothing in here is functional in W0;
every body raises NotImplementedError. The only import surface for the rest
of the engine is :mod:`earshot_engine.brain.api` — do not reach into
transport/policy/session from outside this package.

Implementation lands in W1 (transport + chunker + broker first, per the
build order in brain.md §5).
"""
