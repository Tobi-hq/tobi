/**
 * IPC notification coalescer for Electron main -> renderer forwarding.
 *
 * Buffers high-frequency `item.delta` notifications over a short 8ms frame
 * window, merging consecutive deltas for the same `(thread_id, item_id)` while
 * advancing `seq_id` and `timestamp` to the latest value. Any non-delta
 * lifecycle event (`turn.completed`, `turn.failed`, `approval.requested`,
 * `item.started`, `item.completed`, etc.) flushes pending deltas immediately
 * in strict arrival order so latency stays ~0ms.
 */
import type { JsonRpcNotification } from '../rpc/protocol';

const MERGEABLE_DELTA_KEYS = new Set(['text', 'reasoning', 'stdout', 'stderr']);

function isMergeableDeltaObj(delta: unknown): delta is Record<string, string> {
  if (!delta || typeof delta !== 'object' || Array.isArray(delta)) return false;
  for (const [k, v] of Object.entries(delta)) {
    if (!MERGEABLE_DELTA_KEYS.has(k) || typeof v !== 'string') return false;
  }
  return true;
}

/** Coalesces burst `item.delta` notifications before crossing Electron IPC. */
export class NotificationBatcher {
  private queue: Array<JsonRpcNotification | null> = [];
  private deltaIndexByItem = new Map<string, number>();
  private timer: NodeJS.Timeout | null = null;
  private readonly flushWindowMs: number;
  private readonly emitBatch: (msgs: JsonRpcNotification[]) => void;

  constructor(emitBatch: (msgs: JsonRpcNotification[]) => void, flushWindowMs = 8) {
    this.emitBatch = emitBatch;
    this.flushWindowMs = flushWindowMs;
  }

  /** Enqueue one notification, flushing immediately on non-delta events. */
  push(note: JsonRpcNotification): void {
    if (note.method === 'thread.event' && note.params && typeof note.params === 'object') {
      const p = note.params as Record<string, unknown>;
      if (p.event === 'item.delta') {
        this.pushDelta(note, p);
        this.scheduleFlush();
        return;
      }
    }
    this.queue.push(note);
    this.flush();
  }

  /** Flush all queued notifications immediately in order. */
  flush(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.queue.length === 0) return;
    const raw = this.queue;
    this.queue = [];
    this.deltaIndexByItem.clear();
    const batch: JsonRpcNotification[] = [];
    for (let i = 0; i < raw.length; i += 1) {
      const item = raw[i];
      if (item !== null) batch.push(item);
    }
    if (batch.length === 0) return;
    this.emitBatch(batch);
  }

  /** Cancel any pending flush timer and clear buffered messages. */
  dispose(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.queue = [];
    this.deltaIndexByItem.clear();
  }

  private pushDelta(note: JsonRpcNotification, params: Record<string, unknown>): void {
    const threadId = typeof params.thread_id === 'string' ? params.thread_id : '';
    const payload =
      params.payload && typeof params.payload === 'object'
        ? (params.payload as Record<string, unknown>)
        : null;
    const itemId = payload && typeof payload.item_id === 'string' ? payload.item_id : '';
    const delta = payload?.delta;

    if (!threadId || !itemId || !isMergeableDeltaObj(delta)) {
      this.queue.push(note);
      return;
    }

    const key = `${threadId}\0${itemId}`;
    const existingIdx = this.deltaIndexByItem.get(key);
    if (existingIdx === undefined) {
      this.deltaIndexByItem.set(key, this.queue.length);
      this.queue.push(note);
      return;
    }

    const prevNote = this.queue[existingIdx];
    if (!prevNote) {
      this.deltaIndexByItem.set(key, this.queue.length);
      this.queue.push(note);
      return;
    }
    const prevParams = prevNote.params as Record<string, unknown>;
    const prevPayload = prevParams.payload as Record<string, unknown>;
    const prevDelta = (prevPayload.delta ?? {}) as Record<string, string>;
    const mergedDelta: Record<string, string> = { ...prevDelta };
    for (const [field, val] of Object.entries(delta)) {
      mergedDelta[field] = (mergedDelta[field] ?? '') + val;
    }

    const nextSeq =
      typeof prevParams.seq_id === 'number' && typeof params.seq_id === 'number'
        ? Math.max(prevParams.seq_id, params.seq_id)
        : params.seq_id;

    // Move the coalesced entry to the tail so per-thread `seq_id` order stays
    // strictly monotonic when deltas from parallel items interleave in one batch.
    this.queue[existingIdx] = null;
    this.deltaIndexByItem.set(key, this.queue.length);
    this.queue.push({
      ...prevNote,
      params: {
        ...prevParams,
        seq_id: nextSeq,
        timestamp: params.timestamp ?? prevParams.timestamp,
        payload: {
          ...prevPayload,
          delta: mergedDelta,
        },
      },
    });
  }

  private scheduleFlush(): void {
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.flush();
    }, this.flushWindowMs);
  }
}
