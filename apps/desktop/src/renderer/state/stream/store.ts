/**
 * External `StreamStore` isolating high-frequency `rows` streaming updates from
 * low-frequency shell metadata (`activeTurn`, `pendingApprovals`, `planSteps`,
 * `activeToolKind`) and frame-batching `item.delta` events via rAF.
 */
import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type SetStateAction } from 'react';
import type { ThreadEventParams } from '../../../rpc/protocol';
import { computeActiveToolKind, extractTerminalLines } from './normalize';
import { applyEvents } from './reducer';
import { initialState, type StreamRow, type StreamShellState, type StreamState, type TerminalLine } from './types';

function projectShell(state: StreamState): StreamShellState {
  return {
    pendingApprovals: state.pendingApprovals,
    planGoal: state.planGoal,
    planSteps: state.planSteps,
    pendingPlanApproval: state.pendingPlanApproval,
    pendingQuestion: state.pendingQuestion,
    pendingSecretPrompt: state.pendingSecretPrompt,
    activeTurn: state.activeTurn,
    turns: state.turns,
    activeToolKind: computeActiveToolKind(state.rows),
  };
}

function shellEquals(a: StreamShellState, b: StreamShellState): boolean {
  return (
    a.pendingApprovals === b.pendingApprovals &&
    a.planGoal === b.planGoal &&
    a.planSteps === b.planSteps &&
    a.pendingPlanApproval === b.pendingPlanApproval &&
    a.pendingQuestion === b.pendingQuestion &&
    a.pendingSecretPrompt === b.pendingSecretPrompt &&
    a.activeTurn === b.activeTurn &&
    a.turns === b.turns &&
    a.activeToolKind === b.activeToolKind
  );
}

const EMPTY_TERMINAL_LINES: TerminalLine[] = [];

/**
 * Isolated observable stream store for a desktop window.
 *
 * - Burst `item.delta` events are queued and reduced once per animation frame.
 * - Non-delta lifecycle events flush immediately so turn completion and
 *   approval prompts experience zero frame delay.
 * - `rows` subscribers (`StreamView`) update independently of `shell`
 *   subscribers (`App`), eliminating shell-wide re-renders during streaming.
 */
export class StreamStore {
  private state: StreamState;
  private shell: StreamShellState;
  private terminalLines: TerminalLine[] = EMPTY_TERMINAL_LINES;
  private terminalDirty = false;
  private pendingQueue: ThreadEventParams[] = [];
  private rafHandle: number | null = null;
  private rafIsTimeout = false;

  private rowListeners = new Set<() => void>();
  private shellListeners = new Set<() => void>();
  private terminalListeners = new Set<() => void>();
  private stateListeners = new Set<(state: StreamState) => void>();

  constructor(initial: StreamState = initialState()) {
    this.state = initial;
    this.shell = projectShell(initial);
    this.terminalDirty = initial.rows.some((r) => r.type === 'tool_call');
  }

  /** Current full `StreamState` snapshot (for `useSyncExternalStore` compatibility). */
  getSnapshot = (): StreamState => this.state;

  /** Alias for `getSnapshot()`. */
  getState = (): StreamState => this.state;

  /** Current `rows` array snapshot. */
  getRows = (): StreamRow[] => this.state.rows;

  /** Current low-frequency shell metadata snapshot. */
  getShellState = (): StreamShellState => this.shell;

  /** Lazily computed terminal lines derived from `tool_call` rows. */
  getTerminalLines = (): TerminalLine[] => {
    if (this.terminalDirty) {
      this.terminalLines = extractTerminalLines(this.state.rows);
      this.terminalDirty = false;
    }
    return this.terminalLines;
  };

  /** Subscribe to any state/rows update (`useSyncExternalStore` compatible). */
  subscribe = (listener: () => void): (() => void) => this.subscribeRows(listener);

  /** Subscribe specifically to `rows` changes. */
  subscribeRows = (listener: () => void): (() => void) => {
    this.rowListeners.add(listener);
    return () => {
      this.rowListeners.delete(listener);
    };
  };

  /** Subscribe specifically to low-frequency shell metadata changes. */
  subscribeShell = (listener: () => void): (() => void) => {
    this.shellListeners.add(listener);
    return () => {
      this.shellListeners.delete(listener);
    };
  };

  /** Subscribe to terminal-line changes (notified only when `tool_call` rows change). */
  subscribeTerminalLines = (listener: () => void): (() => void) => {
    this.terminalListeners.add(listener);
    return () => {
      this.terminalListeners.delete(listener);
    };
  };

  /** Non-React synchronous state observer (keeps `streamRef` fresh). */
  subscribeState = (listener: (state: StreamState) => void): (() => void) => {
    this.stateListeners.add(listener);
    return () => {
      this.stateListeners.delete(listener);
    };
  };

  /** Replace or transform state immediately, flushing queued deltas before functional updates. */
  setState = (updater: SetStateAction<StreamState>): void => {
    this.cancelScheduledFlush();
    if (typeof updater === 'function') {
      let base = this.state;
      if (this.pendingQueue.length > 0) {
        const batch = this.pendingQueue.splice(0, this.pendingQueue.length);
        base = applyEvents(base, batch);
      }
      const next = updater(base);
      if (next === this.state) return;
      this.commitState(next, true);
      return;
    }
    this.pendingQueue.length = 0;
    if (updater === this.state) return;
    this.commitState(updater, true);
  };

  /** Enqueue a single `thread.event`, batching `item.delta` on the next frame. */
  enqueueEvent = (evt: ThreadEventParams): void => {
    this.enqueueEvents([evt]);
  };

  /**
   * Enqueue a batch of `thread.event` items. Pure `item.delta` bursts coalesce
   * onto a single `requestAnimationFrame`; any lifecycle event flushes at once.
   */
  enqueueEvents = (events: readonly ThreadEventParams[]): void => {
    if (events.length === 0) return;
    let hasImmediate = false;
    for (let i = 0; i < events.length; i += 1) {
      const evt = events[i];
      this.pendingQueue.push(evt);
      if (evt.event !== 'item.delta') {
        hasImmediate = true;
      }
    }
    if (hasImmediate) {
      this.flush();
      return;
    }
    this.scheduleFlush();
  };

  /** Synchronously reduce all queued events and notify subscribers. */
  flush = (): void => {
    this.cancelScheduledFlush();
    if (this.pendingQueue.length === 0) return;
    const batch = this.pendingQueue.splice(0, this.pendingQueue.length);
    const hasToolOrNonDelta = batch.some((e) => {
      if (e.event !== 'item.delta') return true;
      const p = e.payload as Record<string, unknown>;
      return p.kind === 'tool_call';
    });
    const next = applyEvents(this.state, batch);
    this.commitState(next, hasToolOrNonDelta);
  };

  /** Cancel any pending frame flush. */
  destroy = (): void => {
    this.cancelScheduledFlush();
    this.pendingQueue.length = 0;
  };

  private scheduleFlush(): void {
    if (this.rafHandle !== null) return;
    if (typeof requestAnimationFrame === 'function') {
      this.rafIsTimeout = false;
      this.rafHandle = requestAnimationFrame(() => {
        this.rafHandle = null;
        this.flush();
      });
    } else {
      this.rafIsTimeout = true;
      this.rafHandle = setTimeout(() => {
        this.rafHandle = null;
        this.flush();
      }, 16) as unknown as number;
    }
  }

  private cancelScheduledFlush(): void {
    if (this.rafHandle === null) return;
    if (this.rafIsTimeout) {
      clearTimeout(this.rafHandle);
    } else if (typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.rafHandle);
    }
    this.rafHandle = null;
  }

  private commitState(next: StreamState, mayTouchTools: boolean): void {
    const prev = this.state;
    this.state = next;

    for (const l of this.stateListeners) {
      l(next);
    }

    const rowsChanged = next.rows !== prev.rows;
    if (rowsChanged) {
      for (const l of this.rowListeners) {
        l();
      }
      if (mayTouchTools) {
        this.terminalDirty = true;
        for (const l of this.terminalListeners) {
          l();
        }
      }
    }

    const nextShell = projectShell(next);
    if (!shellEquals(this.shell, nextShell)) {
      this.shell = nextShell;
      for (const l of this.shellListeners) {
        l();
      }
    }
  }
}

/** Factory creating an isolated `StreamStore`. */
export function createStreamStore(initial?: StreamState): StreamStore {
  return new StreamStore(initial);
}

/** Subscribe a component strictly to `StreamStore` rows. */
export function useStreamRows(store: StreamStore): StreamRow[] {
  return useSyncExternalStore(store.subscribeRows, store.getRows, store.getRows);
}

/** Subscribe a component strictly to low-frequency `StreamShellState`. */
export function useStreamShell(store: StreamStore): StreamShellState {
  return useSyncExternalStore(store.subscribeShell, store.getShellState, store.getShellState);
}

/** Subscribe to `tool_call` terminal lines only when `enabled` (e.g., Inspector open). */
export function useStreamTerminalLines(store: StreamStore, enabled: boolean): TerminalLine[] {
  const noopSubscribe = useCallback(() => () => {}, []);
  const getEmpty = useCallback(() => EMPTY_TERMINAL_LINES, []);
  return useSyncExternalStore(
    enabled ? store.subscribeTerminalLines : noopSubscribe,
    enabled ? store.getTerminalLines : getEmpty,
    getEmpty,
  );
}

/** Throttled rows subscription for low-frequency displays (e.g., fallback TPS badge). */
export function useStreamRowsThrottled(
  store: StreamStore | undefined,
  intervalMs = 250,
  active = true,
): StreamRow[] {
  const [rows, setRows] = useState<StreamRow[]>(() => (store ? store.getRows() : []));
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!store) return undefined;
    setRows(store.getRows());
    if (!active) {
      return store.subscribeRows(() => setRows(store.getRows()));
    }
    const unsub = store.subscribeRows(() => {
      if (timerRef.current !== null) return;
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        setRows(store.getRows());
      }, intervalMs);
    });
    return () => {
      unsub();
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [active, intervalMs, store]);

  return rows;
}
