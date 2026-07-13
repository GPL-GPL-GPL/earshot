// Hand-written W0 mirror of protocol/earshot.protocol.json (v1).
//
// TODO(protocol-codegen): once the protocol agent lands generated TS types in
// protocol/gen/ts, replace this file's bodies with re-exports from there (the
// regen-diff test guards drift). The envelope shape below is exact; the event
// payload types cover the subset the pill consumes in W0.

export type EngineState =
  | 'starting'
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'followup'
  | 'muted'
  | 'error';

export type SayStatus = 'completed' | 'interrupted' | 'failed';

export type Kind = 'event' | 'cmd' | 'resp';

export interface Envelope<D = Record<string, unknown>> {
  v: 1;
  seq: number;
  ts: number;
  kind: Kind;
  name: string;
  data: D;
}

/** Events the engine/brain push to UIs (engine -> ui / all directions). */
export interface EventMap {
  state: { state: EngineState; since: number; followup?: boolean; detail?: string };
  rms: { mic: number; out: number; vad?: number };
  'wake.detected': { keyword: string };
  'stt.partial': { turn_id: string; text: string };
  'stt.final': {
    turn_id: string;
    text: string;
    confidence: number;
    reason: string;
    source: string;
  };
  'brain.thinking': { turn_id: string };
  'brain.tool_start': { turn_id: string; tool: string; summary?: string };
  'brain.tool_end': { turn_id: string; tool: string; ok: boolean };
  'brain.text_delta': { turn_id: string; delta: string; channel: 'spoken' | 'detail' | 'raw' };
  'brain.turn_done': {
    turn_id: string;
    spoken_summary: string;
    duration_ms: number;
    interrupted: boolean;
    tool_uses: number;
    queued_pending: number;
    errored?: boolean;
  };
  'ack.played': { turn_id: string; clip_id: string };
  'tts.start': {
    utterance_id: string;
    turn_id: string;
    engine: string;
    tier: string;
    text: string;
  };
  'tts.progress': { utterance_id: string; char_offset: number; ms_played: number };
  'tts.end': {
    utterance_id: string;
    status: SayStatus;
    text_spoken: string;
    chars_spoken: number;
  };
  bargein: { turn_id: string };
  'bargein.false': { utterance_id: string };
  'tier.status': {
    chars_today: number;
    chars_month: number;
    daily_reply_count: number;
    monthly_char_budget: number;
    degraded: boolean;
    mode: string;
  };
  'session.turn_saved': { ts_ms: number; session_id: string; focus: string };
  'focus.changed': { focus: string; cwd: string; resumable_session: string | null };
  'device.changed': {
    inputs: string[];
    outputs: string[];
    selected_input: string | null;
    selected_output: string | null;
  };
  error: { stage: string; message: string; speakable?: string };
}

/** Commands UIs send to the engine/brain. W0 pill uses interrupt + mute.set. */
export interface CmdMap {
  interrupt: Record<string, never>;
  'mute.set': { muted: boolean };
  'ptt.start': Record<string, never>;
  'ptt.stop': Record<string, never>;
  'say.text': { text: string };
  'settings.get': Record<string, never>;
  'devices.list': Record<string, never>;
  'wake.test': Record<string, never>;
}

/** Strict envelope validation — malformed frames are dropped, never thrown. */
export function parseEnvelope(raw: unknown): Envelope | null {
  if (typeof raw !== 'string') return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== 'object' || parsed === null) return null;
  const e = parsed as Record<string, unknown>;
  if (e['v'] !== 1) return null;
  if (typeof e['seq'] !== 'number' || typeof e['ts'] !== 'number') return null;
  if (e['kind'] !== 'event' && e['kind'] !== 'cmd' && e['kind'] !== 'resp') return null;
  if (typeof e['name'] !== 'string') return null;
  if (typeof e['data'] !== 'object' || e['data'] === null) return null;
  return e as unknown as Envelope;
}
