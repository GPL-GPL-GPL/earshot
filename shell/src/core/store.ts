// Tiny pub/sub state store — the only state abstraction in the shell.
// No framework by design (docs/design/shell.md §3): total JS budget < 60KB gzip.

export interface Store<T extends object> {
  get(): T;
  /** Shallow-merge a patch; notifies subscribers only if something changed. */
  set(patch: Partial<T>): void;
  subscribe(fn: (state: T, prev: T) => void): () => void;
}

export function createStore<T extends object>(initial: T): Store<T> {
  let state = initial;
  const subs = new Set<(state: T, prev: T) => void>();
  return {
    get: () => state,
    set(patch) {
      let changed = false;
      for (const key in patch) {
        if (!Object.is(patch[key], state[key])) {
          changed = true;
          break;
        }
      }
      if (!changed) return;
      const prev = state;
      state = { ...state, ...patch };
      for (const fn of subs) fn(state, prev);
    },
    subscribe(fn) {
      subs.add(fn);
      return () => {
        subs.delete(fn);
      };
    },
  };
}
