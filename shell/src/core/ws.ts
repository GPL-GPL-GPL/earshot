// WS client for the engine socket (docs/design/shell.md §1.4).
//
// - token from ?token= (browser dev) or window.__EARSHOT__ (injected by the
//   Tauri shell's init script); port likewise; default ws://127.0.0.1:8517.
// - parses/validates the v1 envelope, dispatches typed events via on(name, cb),
//   auto-reconnects with the supervisor's backoff ladder (0.5s → 2s → 5s → 15s cap).
// - fire-and-forget cmds in W0; resp routing (reply_to) is a W1 concern.

import { parseEnvelope, type CmdMap, type Envelope, type EventMap } from './protocol';

declare global {
  interface Window {
    /** Injected by the Tauri shell before page load; absent in a plain browser. */
    __EARSHOT__?: { port?: number; token?: string; ws?: string };
  }
}

export interface SocketStatus {
  connected: boolean;
  /** consecutive failed connect attempts since last success */
  attempts: number;
}

const BACKOFF_MS = [500, 2000, 5000, 15000] as const;
const DEFAULT_PORT = 8517;

type AnyHandler = (data: unknown, env: Envelope) => void;

export class EngineSocket {
  private ws: WebSocket | null = null;
  private seq = 0;
  private attempts = 0;
  private closed = false;
  private reconnectTimer: number | undefined;
  private handlers = new Map<string, Set<AnyHandler>>();
  private statusHandlers = new Set<(status: SocketStatus) => void>();
  private cmdHooks = new Set<(name: string, data: Record<string, unknown>) => boolean>();
  private simulatedConnected = false;

  constructor(readonly url: string) {}

  /**
   * Resolve the socket URL: ?ws= (full URL override) > window.__EARSHOT__.ws >
   * ?port=/?token= > injected port/token > ws://127.0.0.1:8517/?token=dev.
   * Token rides the query string; the engine validates it on connect.
   */
  static fromEnvironment(): EngineSocket {
    const qs = new URLSearchParams(window.location.search);
    const injected = window.__EARSHOT__ ?? {};
    const explicit = qs.get('ws') ?? injected.ws;
    if (explicit) return new EngineSocket(explicit);
    const port = Number(qs.get('port') ?? injected.port ?? DEFAULT_PORT);
    const token = qs.get('token') ?? injected.token ?? 'dev';
    return new EngineSocket(`ws://127.0.0.1:${port}/?token=${encodeURIComponent(token)}`);
  }

  get connected(): boolean {
    return this.simulatedConnected || this.ws?.readyState === WebSocket.OPEN;
  }

  connect(): void {
    if (this.closed || this.ws) return;
    let ws: WebSocket;
    try {
      ws = new WebSocket(this.url);
    } catch (err) {
      console.warn('[ws] connect threw', err);
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      this.attempts = 0;
      this.emitStatus();
    };
    ws.onmessage = (msg: MessageEvent) => {
      const env = parseEnvelope(msg.data);
      if (!env) {
        console.warn('[ws] dropped malformed frame');
        return;
      }
      this.dispatch(env);
    };
    ws.onclose = () => {
      this.ws = null;
      this.emitStatus();
      this.scheduleReconnect();
    };
    ws.onerror = () => {
      /* onclose always follows; reconnect handled there */
    };
  }

  close(): void {
    this.closed = true;
    if (this.reconnectTimer !== undefined) clearTimeout(this.reconnectTimer);
    this.ws?.close();
    this.ws = null;
  }

  /** Subscribe to a protocol event by name. Returns an unsubscribe function. */
  on<N extends keyof EventMap & string>(
    name: N,
    fn: (data: EventMap[N], env: Envelope) => void,
  ): () => void {
    let set = this.handlers.get(name);
    if (!set) {
      set = new Set();
      this.handlers.set(name, set);
    }
    const untyped = fn as AnyHandler;
    set.add(untyped);
    return () => {
      set.delete(untyped);
    };
  }

  onStatus(fn: (status: SocketStatus) => void): () => void {
    this.statusHandlers.add(fn);
    fn({ connected: this.connected, attempts: this.attempts });
    return () => {
      this.statusHandlers.delete(fn);
    };
  }

  /** Send a command envelope. Dropped (with a warning) if the socket is down. */
  cmd<N extends keyof CmdMap & string>(name: N, data: CmdMap[N]): void {
    const record = data as Record<string, unknown>;
    for (const hook of this.cmdHooks) {
      if (hook(name, record)) return; // swallowed (demo mode / tests)
    }
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      console.warn(`[ws] dropped cmd '${name}': socket not open`);
      return;
    }
    const env: Envelope = {
      v: 1,
      seq: ++this.seq,
      ts: Date.now(),
      kind: 'cmd',
      name,
      data: record,
    };
    this.ws.send(JSON.stringify(env));
  }

  // ---- demo/test seams (used by pill/demo.ts; no production callers) ----

  /** Dispatch a synthetic engine event through the normal validated path. */
  simulate<N extends keyof EventMap & string>(name: N, data: EventMap[N]): void {
    this.dispatch({
      v: 1,
      seq: ++this.seq,
      ts: Date.now(),
      kind: 'event',
      name,
      data: data as unknown as Record<string, unknown>,
    });
  }

  /** Intercept outgoing cmds; return true from the hook to swallow the cmd. */
  interceptCmd(hook: (name: string, data: Record<string, unknown>) => boolean): () => void {
    this.cmdHooks.add(hook);
    return () => {
      this.cmdHooks.delete(hook);
    };
  }

  /** Report "connected" without a real socket (demo mode). */
  setSimulatedConnected(connected: boolean): void {
    this.simulatedConnected = connected;
    this.emitStatus();
  }

  // ---- internals ----

  private dispatch(env: Envelope): void {
    if (env.kind !== 'event') return; // resp routing is W1; pill cmds are fire-and-forget
    const set = this.handlers.get(env.name);
    if (!set) return;
    for (const fn of set) fn(env.data, env);
  }

  private emitStatus(): void {
    const status: SocketStatus = { connected: this.connected, attempts: this.attempts };
    for (const fn of this.statusHandlers) fn(status);
  }

  private scheduleReconnect(): void {
    if (this.closed || this.reconnectTimer !== undefined) return;
    const delay = BACKOFF_MS[Math.min(this.attempts, BACKOFF_MS.length - 1)] ?? 15000;
    this.attempts += 1;
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = undefined;
      this.connect();
    }, delay);
  }
}
