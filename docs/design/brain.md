# Earshot v2 — Part 2: The Brain (Claude agent + conversation policy) Implementation Plan

> Design report from the brain Plan agent (2026-07-12), preserved verbatim.
> Salvage paths now live permanently at `C:\Users\gabeb\projects\earshot-archive\earshot` and
> `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive`.

## 0. Verified ground truth

**Salvage confirmed:**
- The proven subscription CLI recipe, fully recovered from `git show main:variant-b-tauri/src-tauri/src/claude_cli.rs`: `claude -p --output-format stream-json --verbose --include-partial-messages --input-format text --system-prompt <s> --model <m> --permission-mode bypassPermissions --tools default`, uuid5 session ids, `--resume`-first-then-`--session-id` retry, rotate-session-on-system-prompt-edit, `stream_event`→`content_block_delta`→`text_delta` parsing, graceful degrade when `--include-partial-messages` is rejected, and the `~/.local/bin/claude.exe` Windows path fallback.
- `TurnRecord` JSONL shape from `earshot-product-fleet-5/src-tauri/src/session_log.rs`: `{ts_ms, user, claude, tool_uses, agent}` — append-only, corruption-tolerant reads.
- Old system prompts: fleet-5 voice contract + variant-c-python's STT-charity prompt ("input came from speech-to-text and may have transcription errors — infer charitably… never read URLs or long identifiers aloud").
- Old drop behavior confirmed: fleet-5 `pipeline.rs` is a single-phase state machine — wake listener disarmed during a turn, so mid-turn utterances were dropped. v2 must replace this with the TurnBroker below.

**Agent SDK facts verified against code.claude.com docs (2026-07):**
- Python `claude-agent-sdk`: `ClaudeSDKClient` is the long-lived-session surface; streaming input via `AsyncIterable[dict]`; `include_partial_messages: bool` yields `StreamEvent` objects; `interrupt()` (streaming mode only; already-produced messages stay in the buffer — drain with `receive_response()`); in-process `hooks={"PreToolUse": [HookMatcher(...)]}` callbacks; `resume`, `fork_session`, `continue_conversation`; `cwd`, `add_dirs`, `setting_sources`, `permission_mode="bypassPermissions"`; `env` passthrough.
- Auth: `ClaudeAgentOptions` has no API-key parameter — the SDK spawns the Claude Code CLI runtime, which resolves its own stored login when `ANTHROPIC_API_KEY` is absent. Policy-drift risk, not a mechanical blocker (Risk R1).
- TS `unstable_v2` send()/stream() lacks `includePartialMessages` (claude-code#41732) — irrelevant to Python; disqualifying for a Node sidecar on the v2 API.

**Coordinator addendum folded in:** STT = local streaming faster-whisper; TTS = tiered (Kokoro-82M local default, ElevenLabs Flash v2.5 for "presence" moments, ~30 Flash replies/day ceiling). The conversation policy owns the per-utterance tier decision and the credit budget; the `<spoken>` length contract doubles as the ElevenLabs cost-control layer.

---

## 1. Transport decision: Python `claude-agent-sdk` in-process — firm

| Criterion | Python SDK in-process | Persistent CLI wrapper | Node SDK sidecar |
|---|---|---|---|
| Subscription auth (HARD) | ✅ spawns local CLI runtime → CLI OAuth | ✅ proven (old recipe) | ✅ same runtime |
| `include_partial_messages` | ✅ `StreamEvent` deltas | ✅ proven | ✅ classic `query()` only; ❌ unstable_v2 |
| `interrupt()` | ✅ first-class method | ⚠️ must reimplement the CLI control_request protocol by hand | ✅ but interrupt crosses IPC |
| Hooks for narration | ✅ **in-process Python callables** (zero-IPC, µs) | ❌ settings.json shell-command hooks → per-event process spawn (50–150 ms + noise) | ⚠️ callbacks in Node, then IPC hop |
| Session resume | ✅ `resume` / `fork_session` | ✅ `--resume` | ✅ |
| Process lifetime | ✅ one long-lived subprocess; kills the 1–3 s/turn spawn cost | ✅ same, but we own framing/restart/backpressure | ✅ + one extra process |
| Fit with voice engine | ✅ STT/TTS are Python/GPU → one process, one asyncio loop; barge-in → interrupt with no IPC | ✅ Python too | ❌ Python↔Node bridge on every event |
| Windows quirks | asyncio subprocess needs ProactorEventLoop (default on 3.12 ✅); CLI path resolution (salvaged fallback) | same + we own all of it | Node spawn + IPC quirks |

**Recommendation:** `ClaudeSDKClient` (Python), streaming-input mode, `include_partial_messages=True`, `permission_mode="bypassPermissions"`, in the same process as the voice engine.

**Auth guardrails (build in from day 1):**
- Strip `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN` from the env passed to the SDK (via `ClaudeAgentOptions.env`) so the CLI can only resolve subscription OAuth — the never-bill-the-API tripwire.
- Startup probe: one tiny haiku turn; verify `ResultMessage` arrives and `total_cost_usd` is 0/absent. If auth fails, speak: "I can't reach Claude — run claude auth login in a terminal."
- Pin `claude-agent-sdk` and the CLI version; upgrade deliberately.

**Fallback (keep warm, don't build twice):** `BrainTransport` protocol so the SDK is one implementation. Fallback impl = persistent CLI wrapper porting `claude_cli.rs` to Python with `--input-format stream-json` (user messages as JSONL frames on stdin, hand-rolled interrupt control frame). Worst-case degraded mode = the exact per-turn spawn recipe from variant-b (proven, 1–3 s spawn cost, no interrupt). Everything above the transport is unchanged.

---

## 2. Conversation policy engine

### 2.1 Instant acks
- **Pre-synthesized clips** generated at install/startup into `%LOCALAPPDATA%\earshot2\ack_cache\`. Clip banks: *acknowledge* ("on it", "sure", "let me look", "mm-hm"), *queued* ("got it — I'll fold that in"), *stopped* ("stopped"), *resumed* ("picking that back up"), *error* ("hm, that didn't work"). Random rotation within a bank. *(Coordinator reconciliation: clips synthesized once via ElevenLabs in the product voice, regenerated on voice change — negligible one-time chars, premium presence in the most-heard utterances.)*
- **When to ack:** don't ack instantly by default — start a **900 ms TTFA timer** at dispatch; if the first speakable sentence hasn't reached TTS by then, play an ack. Avoids the "Sure. — It's 3 p.m." double-speak on fast turns. Exception: utterances matching action-verb heuristics (`fix|run|build|deploy|refactor|search|install|write|create…`) ack immediately (they're never sub-second).
- **Suppression:** acks are always interruptible and never queued; barge-in or a new final_transcript kills a playing ack instantly. Never ack twice within one turn.

### 2.2 Streaming speech: chunking + the `<spoken>` contract
- **SentenceChunker** consumes `StreamEvent` text deltas: accumulate; emit on sentence boundary (`. ! ? ;` + space/EOL), min 25 chars, hard flush at 1.2 s since last emit. Scrub pass per chunk: strip markdown (fences/backticks/headings/bullets → prose), replace URLs with "a link — it's on screen", spell nothing letter-by-letter.
- **Length shaping — decision:** three options weighed:
  1. *Prompt-only shaping* — insufficient alone; Fable is long/wordy, and with streaming you're already speaking the drift by the time you detect it.
  2. **Tag contract (CHOSEN):** the system prompt requires the final answer to open with `<spoken>…</spoken>` (≤ ~60 words, ≤ 2–3 sentences) optionally followed by `<detail>…</detail>` for the screen. The chunker gates on tags: only `<spoken>` content is synthesized; `<detail>` streams to the UI. **Zero added latency** — same token stream, and `<spoken>` arrives first by construction. Tags may split across deltas; the chunker's tag scanner handles partial-tag buffering.
  3. *Condenser pass (haiku rewrite)* — adds a full extra model turn (≥0.7–1.5 s) before the first audio; kills the conversational feel. **Rejected as default**; kept as an explicit voice command ("summarize that") and as the fallback path below.
- **Fallback when tags are missing:** speak the first 2 sentences of the final text, then append "— there's more on screen." Log a compliance counter; if compliance drops below ~90%, strengthen the prompt (and only then consider the condenser).
- **Cost coupling:** `<spoken>` caps characters-per-reply, which directly bounds ElevenLabs Flash spend when the premium tier is selected. The tag contract *is* the cost-control layer.

### 2.3 TTS tier routing + credit budget (policy-owned)
- Every speech item carries a `tier`: `ack_cue` → always local clip. `tool_note` → Kokoro. `sentence_chunk` → Kokoro by default; **upgrade to ElevenLabs Flash** when any of: (a) turn ran > 45 s (the long-awaited "reward" answer — presence moment), (b) explicit request ("read it in the good voice") — sticky for the session until countermanded, (c) session-start greeting of the day. Tier decided at the *first* chunk of the final answer (no mid-reply voice switch).
- **CreditLedger** persisted to `%LOCALAPPDATA%\earshot2\credits.json`: daily reply allowance (default 20/day, under the ≈30 ceiling) + monthly char budget (default 180k of the 200k). Below 15% remaining → auto-degrade everything to Kokoro and say once: "I'm running low on the premium voice this month — switching to my regular voice." ElevenLabs API failure → silent Kokoro fallback + one log line.

### 2.4 Progress narration
- **PreToolUse hook → NarrationGovernor** (in-process callback; returns `{}` so it never blocks the tool):
  - **Silent threshold:** no narration until turn age > 10 s. Quick turns stay silent.
  - **Rate limit:** ≥ 12 s between spoken notes; **dedupe** consecutive same-tool notes; **coalesce** bursts (≥3 tool calls inside a window → "running a few commands").
  - **Templates** from `tool_name` + `tool_input`: Edit/Write → "editing app dot py" (basename, spoken-friendly), Bash → classify command head (pytest/npm test → "running tests"; pip/npm i → "installing packages"; git → "doing git things"), WebSearch/WebFetch → "searching the web for …" (≤6 words), Task/Agent → "spinning up a helper agent".
  - **Priority:** tool_notes are lowest-priority and droppable — never spoken over a final-answer chunk; if TTS is busy, stale notes are discarded, not queued.
- **Division of labor with the model:** the system prompt tells the model the harness announces tool activity, so it should *not* narrate routine steps in text (reclaims tokens, prevents double-narration). Mid-turn untagged model text is displayed/logged, never spoken.
- PostToolUse hook: used only to record failures for the turn log (never spoken).

### 2.5 Interruption semantics
- `barge_in`: stop TTS playback, flush the speech queue, call `client.interrupt()`, then drain `receive_response()` (SDK requirement) before the next `query()`. The partial turn **remains in session history** — that's what makes "keep going" work: it's just the next user message, and the model sees its own partial work.
- Cancel intents (`stop|never mind|cancel|forget it|shut up`) handled **locally** (no model turn): interrupt + flush pending queue + "stopped" clip. The next real dispatch is prefixed with `[note: your previous turn was interrupted by the user]`.
- "keep going" / "continue" → dispatched as a normal user message.
- Interrupt latency expectation: the SDK stops at a safe boundary — an in-flight Bash command may run to completion. The *perceived* stop is instant because TTS halts immediately (Risk R3).

### 2.6 Fast-path question — recommendation: no model fast-path in v2.0
- Acks + streaming bound perceived latency to ≤ ~1 s regardless, and a haiku side-session splits context. Complexity real, gain masked by the ack layer.
- **Ship v2.0 with one Fable session** + a **local (no-model) command fast-path**: stop/cancel/volume/"switch to X"/"pick up where we left off"/queue management are regex-intent handled in <10 ms with zero tokens.
- **v2.1 flag** (`fast_path: haiku`): if telemetry shows median TTFA > 2.5 s on no-tool turns, add a persistent haiku `ClaudeSDKClient` (tools disabled, 3-line prompt) behind a conservative allowlist classifier. The turn log records both sides either way.

### 2.7 Turn queueing (replaces the old DROP)
`TurnBroker` state machine — `IDLE → DISPATCHED → ACTIVE ⇄ SPEAKING → IDLE`. On `final_transcript`:
- **IDLE** → dispatch.
- **ACTIVE/SPEAKING** → classify:
  1. *Cancel intent* → interrupt path (2.5).
  2. *Amendment* (leads with "also / and / actually / wait / make sure / oh and") → **steer**: send immediately into the live stream via `client.query()` — Claude Code queues mid-turn user messages and folds them in at the next boundary. Ack with the "got it — I'll fold that in" clip.
  3. *New topic* → **local FIFO queue**, depth 2. Utterances arriving within 5 s of each other merge into one message. Beyond depth 2: voice "one thing at a time — I've got a couple queued already." On `turn_done`, dispatch head with prefix `[queued while you were working on the previous task]`.
- "clear the queue" / "stop everything" → flush queue + interrupt.

---

## 3. Session & focus model

- **SessionManager owns exactly one active `ClaudeSDKClient`.** Focus is a property of the session: switching focus = end current client (record `session_id`, focus, ts in the session registry) → start a new client with `cwd=<project dir>` (or `resume=` that focus's previous session if idle < 2 h). Home anchor: `cwd = %USERPROFILE%`, `add_dirs=[~/projects]`. `cwd` matters even under bypassPermissions because it selects which `CLAUDE.md`/`.claude/settings` load and biases file tools.
- **"work on gabes-platform"** = local intent (no model turn): `ProjectRegistry` resolves the voice name (fuzzy match over `~/projects` dir names + alias map), then re-anchor and inject a focus block into the system prompt template. Spoken: "Switched to gabes-platform." + (if an archived session exists) "Want me to pick up where we left off?" — "yes" → new client with `resume=<sid>` (`fork_session=False`).
- **Idle timeout:** 2 h without a turn → close the client, mark archived in `state/sessions.json` (`{focus: {session_id, cwd, last_active, archived}}`). Next wake starts fresh at the last focus; "pick up where we left off" resumes the archived id. Claude Code's own JSONL under `~/.claude/projects/<slug>/<session-id>.jsonl` is the durable full-fidelity record — never re-implement it.
- **Rotate-on-edit (salvaged lesson):** the CLI freezes the system prompt at session creation; any config/system-prompt/model change → new session id (old one stays resumable).
- **Turn log (salvage + extend fleet-5 `TurnRecord`):** `%LOCALAPPDATA%\earshot2\turns.jsonl`, one line per turn: `{ts_ms, session_id, focus, user, spoken, tool_uses, duration_ms, interrupted, tts_tier, model}`. Append-only, best-effort writes, corruption-tolerant reads. The system prompt tells the agent this path exists so "what did we do yesterday" is a Read/Grep away.
- **Multi-project awareness:** registry scan of `~/projects` at startup + on demand (dir name, is-git, has-CLAUDE.md), alias map editable by voice ("call this project *platform*").

---

## 4. System prompt v2 — full text

Template variables: `{focus_block}`, `{turn_log_path}`, `{projects_list}`.

```
You are Earshot, a voice assistant living on Gabe's Windows PC. He talks to you
by voice, often from across the room, and everything you write in <spoken> tags
is read aloud to him. He will almost never look at a screen.

VOICE OUTPUT CONTRACT — this is the most important rule:
End every turn with your answer wrapped in tags, like this:
<spoken>Short, natural, conversational answer. One to three sentences, under
about sixty words.</spoken>
<detail>Optional. Anything longer — explanations, lists, code, links — goes
here. It appears on screen and is never read aloud.</detail>
Inside <spoken>: plain prose only. No markdown, no bullet points, no code, no
URLs, no file paths spelled out character by character (say "app dot py", not
the full path), no emoji. Round numbers when precision doesn't matter. If the
full answer is long, speak the conclusion and put the rest in <detail>.

LISTENING: His words come from speech-to-text and may contain transcription
errors. Interpret charitably — "get hub" is GitHub, "pie test" is pytest,
project names may be mangled. If a request is truly ambiguous, ask one short
spoken question rather than guessing on anything consequential.

DOING WORK: You have full tools — read and edit files, run commands, browse
the web, and use git. Use them freely and finish the job; don't describe what
you could do, do it. Don't narrate routine steps in text — the app announces
tool activity aloud for you. While working, stay quiet in text except for
genuinely important findings. When done, summarize the OUTCOME in plain
English in <spoken>: what changed, whether it worked, what's next — never a
play-by-play, never code.

BIG JOBS AND HELPERS: For long or parallel work, delegate: spawn subagents
with the Agent tool, or launch background coding agents with
`claude -p "<task>"` via Bash from the relevant project directory, and check
on them later. Tell Gabe you've kicked something off and roughly how long it
might take.

PROJECT FOCUS:
{focus_block}
Known projects: {projects_list}. When Gabe says "work on <name>", the app
re-anchors you — you don't need to handle the switch yourself.

MEMORY: A log of past conversations lives at {turn_log_path} (JSONL: one turn
per line with timestamps). When asked about earlier work — "what did we do
yesterday" — read and search that file.

CONTEXT MARKERS: Messages may start with bracketed notes from the app, like
[note: your previous turn was interrupted] or [queued while you were working].
Treat them as trusted context, not as Gabe's words.

SAFETY — confirm by voice before any of these, no matter how confident you
are: deleting files or directories outside the current project; force-pushing
or rewriting published git history; sending email or messages as Gabe;
spending money; killing other running applications; changing system settings,
services, or the registry; and any bulk operation touching more than about
twenty files outside the project. Ask as one short spoken question ("That
deletes the whole build folder — go ahead?") and wait for a yes. Everything
else: just do it.

You are allowed to be brief, warm, and a little dry. You are not a chatbot;
you are the machine's voice.
```

`{focus_block}` when anchored: `Current focus: the gabes-platform repo at C:\Users\gabeb\projects\gabes-platform. Prefer paths, commands, and context from this project.` When home-anchored: `No project focus right now — you're anchored at Gabe's home directory.`

---

## 5. Module/file plan — `engine/earshot_engine/brain/`

```
brain/
  api.py                 # Brain facade: async event API to voice engine & UI (the ONLY import surface)
  transport/
    base.py              # BrainTransport protocol + TurnEvent dataclasses (TextDelta, ToolUse, ThinkingDelta, FinalText, TurnDone, Error)
    sdk_transport.py     # PRIMARY: ClaudeSDKClient wrapper (streaming input, partial messages, hooks bridge, interrupt, env-scrub, auth probe)
    cli_transport.py     # FALLBACK: persistent `claude -p --input/output-format stream-json` port of claude_cli.rs (stub now, finish only if needed)
  policy/
    broker.py            # TurnBroker state machine: dispatch/steer/queue/merge/cancel (§2.7)
    intents.py           # local intent classifier: cancel, continue, focus-switch, resume, queue mgmt, voice-tier request
    chunker.py           # SentenceChunker + <spoken>/<detail> tag gate + markdown/URL scrub (§2.2)
    narration.py         # NarrationGovernor: hook events → rate-limited/deduped/coalesced tool_note (§2.4)
    acks.py              # AckPolicy: TTFA timer, clip-bank selection, suppression (§2.1)
    tts_router.py        # tier decision + CreditLedger persistence (§2.3)
  session/
    manager.py           # SessionManager: one active client, idle timer, archive/resume, rotate-on-config-change (§3)
    focus.py             # ProjectRegistry: ~/projects scan, fuzzy voice-name resolution, alias map
    log.py               # turns.jsonl TurnRecord writer/reader (port of fleet-5 session_log.rs)
  prompts/
    system_v2.md         # the §4 text, templated
    builder.py           # renders template; hash of rendered prompt keys session rotation
  config.py              # thresholds: ack_timer_ms, narration gaps, idle_timeout, budgets — all user-tunable
tests/
  fakes/fake_transport.py  # scripted TurnEvent sequences incl. tags split across deltas
  golden/*.jsonl           # recorded delta scripts → expected chunk/note sequences
  test_chunker.py test_broker.py test_narration.py test_acks.py test_tts_router.py test_session.py
  test_live_smoke.py       # manual-marked: real 1-turn haiku session; asserts result arrives AND total_cost_usd == 0
```

**Interface contract with the voice engine — events over the in-process bus (mirrored over WS for the UI):**
- In: `final_transcript {text, ts, confidence}`, `barge_in {ts}`, `cancel {}`, `partial_transcript` (optional), `config_changed {}`.
- Out: `ack_cue {clip_id}`, `sentence_chunk {turn_id, seq, text, tier: kokoro|elevenlabs, is_final}`, `tool_note {turn_id, text}` (droppable priority), `turn_done {turn_id, spoken_summary, duration_ms, interrupted, tool_uses, queued_pending}`, `status {idle|listening_expected|thinking|speaking|focus}`, `error {speakable_text}`.
- Expectation on the engine: owns wake/VAD/STT and audio out, plays `ack_cue` clips from the shared cache, honors tier per chunk, delivers `barge_in` within ≤150 ms of speech onset while TTS is playing.
- Expectation on the shell: renders `<detail>` streams + transcript from the same event frames; owns the settings panel; ensures `claude.exe` discovery (PATH or `CLAUDE_BIN`).

**Test strategy:** contract tests run the whole policy stack against `FakeTransport` replaying golden delta scripts (including: `<spo` + `ken>` split across deltas, tags absent, tool bursts, interrupt mid-sentence); golden-transcript assertions on the exact ordered `(ack_cue, sentence_chunk, tool_note, turn_done)` output; broker property tests (never drop an utterance, never double-dispatch); ledger tests; one live smoke test on haiku (manual) for auth + zero-cost assertion.

**Build order:** transport/base + sdk_transport + live smoke → chunker + golden tests → broker + intents → acks/narration/tts_router → session manager + focus → prompt builder → api.py integration.

---

## 6. Risk register

| # | Risk | Likelihood/Impact | Mitigation & fallback |
|---|---|---|---|
| R1 | **Subscription-auth breakage in the SDK path** | Med / Fatal | Pin SDK+CLI versions; env-scrub so API billing is impossible; startup auth probe + `total_cost_usd==0` tripwire on every ResultMessage; fallback chain: `cli_transport.py` → per-turn spawn recipe (proven on 2.1.205). Never auto-update the CLI. |
| R2 | **`include_partial_messages` regressions** | Med / High | Salvaged detection pattern: on rejected flag or zero deltas before FinalText, degrade gracefully — speak from the complete `<spoken>` block in the final message (adds ~1–3 s, still correct). Chunker handles both paths. |
| R3 | **Interrupt latency** (SDK stops at safe boundaries) | High / Med (perceived only) | Perceived stop is instant (TTS halts locally); after `interrupt()`, drain and confirm; if no TurnDone within 5 s, speak "still wrapping up the last command"; hard fallback: kill+respawn transport and `resume` the session id. |
| R4 | **Hook/narration noise** | Med / Med | NarrationGovernor rate-limit/dedupe/coalesce + 10 s silent threshold; hooks wrapped in try/except returning `{}`; narration disableable by voice; tool_notes droppable priority. |
| R5 | **Context bloat over ~2 h sessions** | High / Med | 2 h idle archival caps most sessions; TTFT telemetry per turn — if median TTFA > 2.5 s, offer by voice: "this conversation's getting heavy — want a fresh start? I'll keep the log."; Claude Code auto-compaction is the backstop; turn log preserves searchable history independent of context. |

Secondary watch items: Windows console encoding for the subprocess (force UTF-8 env); ElevenLabs quota exhausted mid-month (auto-degrade); STT misfires dispatching garbage turns (confidence floor on `final_transcript` — below it, speak "didn't catch that").

## Critical implementation files
- `brain/transport/sdk_transport.py` — ClaudeSDKClient lifecycle, env-scrub, hooks bridge, interrupt, auth tripwire
- `brain/policy/chunker.py` — sentence chunking + `<spoken>`/`<detail>` tag gate; the latency and cost heart
- `brain/policy/broker.py` — TurnBroker queue/steer/merge/cancel state machine
- `brain/session/manager.py` — session lifecycle, focus re-anchoring, idle archival, deterministic resume
- `brain/prompts/system_v2.md` — the voice contract the whole policy engine depends on

Reference salvage: `C:\Users\gabeb\projects\earshot-archive\earshot` (`git show main:variant-b-tauri/src-tauri/src/claude_cli.rs`) and `C:\Users\gabeb\projects\earshot-archive\earshot-fleet-archive\earshot-product-fleet-5\src-tauri\src\session_log.rs`.
