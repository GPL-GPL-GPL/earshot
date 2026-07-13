// ?demo=1 — built-in scripted replay so the pill renders every state with no
// engine at all (self-verification + UI iteration when the mock isn't up).
// Drives the exact same dispatch path as real WS frames (EngineSocket.simulate),
// so everything the pill does here it also does against the real engine.

import type { EngineSocket } from '../core/ws';

const REPLY =
  'Tomorrow in Seattle looks mostly sunny with a high of seventy-two. ' +
  'Expect a light breeze off the Sound in the afternoon.';

export function startDemo(sock: EngineSocket): void {
  console.log('[demo] scripted engine replay — no WebSocket. Drop ?demo=1 to connect for real.');
  sock.setSimulatedConnected(true);

  // Prove the cmd path: orb clicks land here instead of a socket.
  sock.interceptCmd((name, data) => {
    console.log(`[demo] cmd sent: ${name}`, data);
    if (name === 'mute.set') {
      const muted = data['muted'] === true;
      sock.simulate('state', { state: muted ? 'muted' : 'idle', since: Date.now(), detail: '' });
    }
    // 'interrupt' is logged only — the scripted timeline keeps playing.
    return true;
  });

  // ---- 30Hz rms feed, like the engine ----
  let rmsTimer: number | undefined;
  let rmsTick = 0;
  const startRms = (kind: 'mic' | 'out'): void => {
    stopRms();
    rmsTimer = window.setInterval(() => {
      rmsTick += 1;
      const level = Math.max(
        0,
        0.18 + 0.14 * Math.sin(rmsTick / 2.4) + Math.random() * 0.16,
      );
      sock.simulate('rms', {
        mic: kind === 'mic' ? level : 0.02,
        out: kind === 'out' ? level : 0,
        vad: kind === 'mic' ? Math.min(1, level * 1.4) : 0,
      });
    }, 33);
  };
  const stopRms = (): void => {
    if (rmsTimer !== undefined) {
      clearInterval(rmsTimer);
      rmsTimer = undefined;
    }
  };

  // ---- ~10Hz tts.progress ticker over REPLY ----
  let progTimer: number | undefined;
  const startProgress = (): void => {
    let chars = 0;
    progTimer = window.setInterval(() => {
      chars = Math.min(REPLY.length, chars + 3);
      sock.simulate('tts.progress', { utterance_id: 'u1', char_offset: chars, ms_played: chars * 45 });
      if (chars >= REPLY.length && progTimer !== undefined) {
        clearInterval(progTimer);
        progTimer = undefined;
      }
    }, 120);
  };

  // ---- the script: [delay-before-step-ms, step] ----
  const ev = sock; // brevity
  const steps: Array<[number, () => void]> = [
    [0, () => ev.simulate('state', { state: 'starting', since: Date.now(), detail: 'warming up models (demo)' })],
    [1200, () => ev.simulate('state', { state: 'idle', since: Date.now(), detail: '' })],
    [3500, () => {
      ev.simulate('wake.detected', { keyword: 'hey earshot' });
      ev.simulate('state', { state: 'listening', since: Date.now(), detail: '' });
      startRms('mic');
    }],
    [900, () => ev.simulate('stt.partial', { turn_id: 't1', text: 'what’s' })],
    [500, () => ev.simulate('stt.partial', { turn_id: 't1', text: 'what’s the weather' })],
    [600, () => ev.simulate('stt.partial', { turn_id: 't1', text: 'what’s the weather like tomorrow' })],
    [700, () => {
      ev.simulate('stt.final', {
        turn_id: 't1',
        text: 'What’s the weather like tomorrow in Seattle?',
        confidence: 0.94,
        reason: 'smart_turn',
        source: 'wake',
      });
      stopRms();
    }],
    [250, () => {
      ev.simulate('state', { state: 'thinking', since: Date.now(), detail: '' });
      ev.simulate('brain.thinking', { turn_id: 't1' });
    }],
    [900, () => ev.simulate('brain.tool_start', { turn_id: 't1', tool: 'web_search', summary: 'Seattle forecast' })],
    [2100, () => ev.simulate('brain.tool_end', { turn_id: 't1', tool: 'web_search', ok: true })],
    [500, () => {
      ev.simulate('tts.start', { utterance_id: 'u1', turn_id: 't1', engine: 'kokoro', tier: 'routine', text: REPLY });
      ev.simulate('state', { state: 'speaking', since: Date.now(), detail: '' });
      startRms('out');
      startProgress();
    }],
    [5400, () => {
      ev.simulate('tts.end', { utterance_id: 'u1', status: 'completed', text_spoken: REPLY, chars_spoken: REPLY.length });
      stopRms();
      ev.simulate('state', { state: 'followup', since: Date.now(), followup: true, detail: '' });
    }],
    [2400, () => ev.simulate('state', { state: 'idle', since: Date.now(), detail: '' })],
    [3200, () => {
      ev.simulate('error', {
        stage: 'brain',
        message: 'spawn claude: not found',
        speakable: 'I lost my train of thought — the brain process failed to start.',
      });
      ev.simulate('state', { state: 'error', since: Date.now(), detail: '' });
    }],
    [3000, () => ev.simulate('state', { state: 'muted', since: Date.now(), detail: '' })],
    [2500, () => ev.simulate('state', { state: 'idle', since: Date.now(), detail: '' })],
    [3000, () => { /* breathe a moment, then the loop restarts */ }],
  ];

  const LOOP_FROM = 2; // skip the boot sequence on repeat
  const runFrom = (i: number): void => {
    if (i >= steps.length) {
      runFrom(LOOP_FROM);
      return;
    }
    const step = steps[i];
    if (!step) return;
    const [delay, fn] = step;
    window.setTimeout(() => {
      fn();
      runFrom(i + 1);
    }, delay);
  };
  runFrom(0);
}
