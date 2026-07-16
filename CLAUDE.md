# CLAUDE.md — earshot2

Always-on desktop Jarvis for Windows 11 (full-duplex voice + unsandboxed Claude agent
brain). Read before touching anything:

1. **docs/ARCHITECTURE.md** — the approved charter: topology, invariants, latency
   story, barge-in design, risks. Binding.
2. **docs/WAVES.md** — delivery waves W0-W4 with gates and live status checkboxes.
   Work = the first unchecked box.
3. **docs/design/{engine,brain,shell}.md** — full component designs (module tables,
   thresholds, salvage line numbers). Implementation follows these.
4. **protocol/earshot.protocol.json** — single source of truth for every message.
   Change it → regenerate gen/ts + gen/py (`protocol/generate.ps1`) → regen-diff
   test must pass. Never hand-edit generated files.

## Hard rules
- **Subscription auth only**: the brain scrubs `ANTHROPIC_API_KEY` from the SDK env
  and asserts `total_cost_usd == 0` on every result. Never introduce API-key billing.
- **No audio in webviews.** All capture/playout lives in the Python engine (AEC
  topology invariant). The UI is display-only over the WS protocol.
- **The mic never closes** in the engine design — state gates interpretation, not
  capture. `audio.half_duplex=true` is the last-resort fallback only.
- **W0-W4 discipline**: skeleton before polish; every wave ends with something Gabe
  can see or hear; gates in WAVES.md are binding.
- **Fable-only subagents** for this project (owner directive), ultra orchestration
  authorized.
- Salvage repos at `~/projects/earshot-archive/earshot` (sparse checkout — some files only via
  `git show main:<path>` or `git show origin/factory-reset-backup-2026-07-08:<path>`)
  and `~/projects/earshot-archive/earshot-fleet-archive` are READ-ONLY references.

## Machine facts (2026-07-12)
Win11 Home 26200 · RTX 5070 Ti (Blackwell sm_120 — pin ctranslate2/cuDNN wheels) ·
Python 3.12.10 · Node 26.4 · uv 0.11.28 · Rust 1.97 stable-msvc + MSVC Build Tools
(installed 2026-07-12) · claude CLI 2.1.205 at ~/.local/bin · WebView2 present ·
Creative Live! Cam webcam mic in + Scarlett Solo 4th Gen out — two USB devices,
different clock domains (AEC risk #1; baseline GO, see docs/aec-baseline.md) · Norton AV
(slow spawns; 45s startup grace exists for a reason). PowerShell 5.1 is the system
shell: no `&&`, UTF-8-BOM script encoding.

## Dev loop (once W0 lands)
`scripts/bootstrap.ps1` (idempotent toolchain+deps) → `scripts/dev.ps1` (engine +
tauri dev; `-Mock` for UI-only) → `scripts/test.ps1` (pytest + typecheck + build +
cargo check). Engine standalone: `uv run earshot-engine run --port 8517 --token dev`.

## Session log / owner to-dos
- **W0 DONE 2026-07-13** — integration session reconciled the fleet's parallel
  output: shell protocol.ts now re-exports protocol/gen/ts (compile-time drift
  guards), tauri CLI dep + frontendDist/devUrl fixed, regen-diff test added to
  the gate. scripts/test.ps1 green 5/5. Live gate passed (pill parked +
  cycling, hello heard — human-confirmed). AEC baseline GO: docs/aec-baseline.md.
  Known W0 rough edges: Ctrl+Alt+Space conflicts with another app's hotkey
  (registration warns, non-fatal); supervisor *spawn* path verified standalone,
  shell live-run only in attach mode so far. Next: W1.
- Owner to-dos before W1/W2 gates: free Picovoice account + "hey earshot" .ppn
  (console.picovoice.ai, Windows platform); ElevenLabs key at hand (app is fully
  functional all-local without it).
