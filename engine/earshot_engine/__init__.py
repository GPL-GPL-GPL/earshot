"""earshot-engine — the Earshot v2 voice engine (W0 skeleton).

One Python process that owns audio, detection, STT, TTS, and the brain.
W0 ships only the plumbing: typed bus contract, config, state machine,
WS server with hello handshake, SAPI hello speech, and the brain scaffold.
See docs/ARCHITECTURE.md and docs/design/engine.md.
"""

__version__ = "0.0.1"
