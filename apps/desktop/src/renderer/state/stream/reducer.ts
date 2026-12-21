/**
 * Copy-on-write and batch-coalescing stream event reducers.
 *
 * `applyEvents(prev, events)` coalesces single-item `item.delta` bursts in a
 * tight zero-Map fast path with a single `rows.slice()` and zero intermediate
 * context allocations, falling back to `applyMixedBatch` for multi-item or
 * lifecycle batches. All unaffected `rows[0..k-1]` keep exact object refs.
 */
import type { ThreadEventParams, TurnAttachment } from '../../../rpc/protocol';
import { applyNonDeltaEvent, ensureRows, upsertItem, type MutableContext } from './events';
import type { StreamRow, StreamState } from './types';

export interface OptimisticPromptInput {
  clientKey: string;
  text: string;
  attachments?: TurnAttachment[];
  flightId?: string;
}

/** Append an optimistic user prompt row immediately on send before `turn.started` arrives. */
export function appendOptimisticPrompt(
  prev: StreamState,
  input: OptimisticPromptInput,
): StreamState {
  const text = input.text.trim();
  const attachments =
    input.attachments && input.attachments.length > 0 ? input.attachments : undefined;
  if (!text && !attachments) return prev;
  return {
    ...prev,
    rows: [
      ...prev.rows,
      {
        type: 'prompt',
        text,
        turnId: '',
        optimistic: true,
        clientKey: input.clientKey,
        flightId: input.flightId,
        attachments,
        startedAtMs: Date.now(),
      },
    ],
    activeTurn: { turn_id: input.clientKey, status: 'running' },
  };
}

/** Roll back an optimistic user prompt row if `turn.start` fails before `turn.started`. */
export function rollbackOptimisticPrompt(prev: StreamState, clientKey: string): StreamState {
  const idx = prev.rows.findIndex(
    (r) => r.type === 'prompt' && r.optimistic === true && r.clientKey === clientKey,
  );
  const resetActiveTurn = prev.activeTurn?.turn_id === clientKey;
  if (idx < 0 && !resetActiveTurn) return prev;

  let nextRows = prev.rows;
  let nextIndex = prev.index;
  if (idx >= 0) {
    nextRows = prev.rows.slice();
    nextRows.splice(idx, 1);
    let indexCloned = false;
    for (const [itemId, itemIdx] of Object.entries(prev.index)) {
      if (itemIdx > idx) {
        if (!indexCloned) {
          nextIndex = { ...prev.index };
          indexCloned = true;
        }
        nextIndex[itemId] = itemIdx - 1;
      }
    }
  }

  return {
    ...prev,
    rows: nextRows,
    index: nextIndex,
    activeTurn: resetActiveTurn ? null : prev.activeTurn,
  };
}

interface DeltaAccumulator {
  idx: number;
  text: string;
  reasoning: string;
  stdout: string;
  stderr: string;
}

function ensureDeltaTarget(ctx: MutableContext, p: Record<string, unknown>, itemId: string): number {
  const idx = ctx.state.index[itemId];
  if (idx !== undefined) return idx;
  if (!itemId) return -1;
  const kind = String(p.kind ?? 'assistant_message');
  if (kind === 'tool_call') {
    upsertItem(ctx, {
      item_id: itemId,
      turn_id: String(p.turn_id ?? ''),
      kind: 'tool_call',
      status: 'delta',
      tool_name: String(p.tool_name ?? 'tool'),
    });
  } else {
    upsertItem(ctx, {
      item_id: itemId,
      turn_id: String(p.turn_id ?? ''),
      kind: 'assistant_message',
      status: 'delta',
      text: '',
    });
  }
  return ctx.state.index[itemId] ?? -1;
}

function patchDeltaRow(
  row: StreamRow,
  textDelta: string,
  reasoningDelta: string,
  stdoutDelta: string,
  stderrDelta: string,
): StreamRow {
  if (row.type === 'assistant') {
    return {
      type: 'assistant',
      item: {
        ...row.item,
        status: 'delta',
        text: textDelta ? (row.item.text ?? '') + textDelta : (row.item.text ?? ''),
        reasoning: reasoningDelta
          ? (row.item.reasoning ?? '') + reasoningDelta
          : (row.item.reasoning ?? ''),
      },
    };
  }
  if (row.type === 'tool_call') {
    return {
      type: 'tool_call',
      item: {
        ...row.item,
        status: 'delta',
        stdout: stdoutDelta ? (row.item.stdout ?? '') + stdoutDelta : row.item.stdout,
        stderr: stderrDelta ? (row.item.stderr ?? '') + stderrDelta : row.item.stderr,
      },
    };
  }
  return row;
}

function applySingleDeltaRow(
  ctx: MutableContext,
  idx: number,
  textDelta: string,
  reasoningDelta: string,
  stdoutDelta: string,
  stderrDelta: string,
): void {
  ensureRows(ctx);
  ctx.state.rows[idx] = patchDeltaRow(
    ctx.state.rows[idx],
    textDelta,
    reasoningDelta,
    stdoutDelta,
    stderrDelta,
  );
}

function appendDeltaPayload(acc: DeltaAccumulator, p: Record<string, unknown>): void {
  const rawDelta = p.delta;
  if (rawDelta && typeof rawDelta === 'object') {
    const d = rawDelta as Record<string, unknown>;
    if (typeof d.text === 'string' && d.text.length > 0) acc.text += d.text;
    if (typeof d.reasoning === 'string' && d.reasoning.length > 0) acc.reasoning += d.reasoning;
    if (typeof d.stdout === 'string' && d.stdout.length > 0) acc.stdout += d.stdout;
    else if (typeof d.output === 'string' && d.output.length > 0) acc.stdout += d.output;
    else if (typeof d.delta === 'string' && d.delta.length > 0) acc.stdout += d.delta;
    if (typeof d.stderr === 'string' && d.stderr.length > 0) acc.stderr += d.stderr;
  } else if (typeof rawDelta === 'string' && rawDelta.length > 0) {
    acc.stdout += rawDelta;
  }
}

function applyDeltaPayloadDirect(
  ctx: MutableContext,
  idx: number,
  p: Record<string, unknown>,
): void {
  const rawDelta = p.delta;
  if (rawDelta && typeof rawDelta === 'object') {
    const d = rawDelta as Record<string, unknown>;
    const text = typeof d.text === 'string' ? d.text : '';
    const reasoning = typeof d.reasoning === 'string' ? d.reasoning : '';
    let stdout = '';
    if (typeof d.stdout === 'string') stdout = d.stdout;
    else if (typeof d.output === 'string') stdout = d.output;
    else if (typeof d.delta === 'string') stdout = d.delta;
    const stderr = typeof d.stderr === 'string' ? d.stderr : '';
    applySingleDeltaRow(ctx, idx, text, reasoning, stdout, stderr);
  } else if (typeof rawDelta === 'string' && rawDelta.length > 0) {
    applySingleDeltaRow(ctx, idx, '', '', rawDelta, '');
  } else {
    applySingleDeltaRow(ctx, idx, '', '', '', '');
  }
}

function flushMultiMap(ctx: MutableContext, multi: Map<string, DeltaAccumulator>): void {
  for (const acc of multi.values()) {
    applySingleDeltaRow(ctx, acc.idx, acc.text, acc.reasoning, acc.stdout, acc.stderr);
  }
  multi.clear();
}

function applyMixedBatch(
  prev: StreamState,
  events: readonly ThreadEventParams[],
): StreamState {
  const len = events.length;
  const ctx: MutableContext = {
    state: { ...prev },
    rowsCloned: false,
    indexCloned: false,
    approvalsCloned: false,
  };
  const multi = new Map<string, DeltaAccumulator>();

  for (let i = 0; i < len; i += 1) {
    const evt = events[i];
    if (evt.seq_id > ctx.state.headSeq) {
      ctx.state.headSeq = evt.seq_id;
    }

    if (evt.event === 'item.delta') {
      const p = evt.payload as Record<string, unknown>;
      const rawId = p.item_id;
      const itemId = typeof rawId === 'string' ? rawId : String(rawId ?? '');
      if (!itemId) continue;

      let acc = multi.get(itemId);
      if (!acc) {
        const idx = ensureDeltaTarget(ctx, p, itemId);
        if (idx < 0) continue;
        acc = { idx, text: '', reasoning: '', stdout: '', stderr: '' };
        multi.set(itemId, acc);
      }
      appendDeltaPayload(acc, p);
      continue;
    }

    if (evt.event === 'item.completed' || evt.event === 'item.started') {
      const p = evt.payload as Record<string, unknown>;
      const raw = (p.item as Record<string, unknown> | undefined) ?? p;
      const rawId = raw.item_id ?? p.item_id;
      const itemId = typeof rawId === 'string' ? rawId : String(rawId ?? '');
      if (itemId && multi.size > 0) {
        const acc = multi.get(itemId);
        if (acc) {
          multi.delete(itemId);
          applySingleDeltaRow(ctx, acc.idx, acc.text, acc.reasoning, acc.stdout, acc.stderr);
        }
      }
    } else if (multi.size > 0) {
      flushMultiMap(ctx, multi);
    }
    applyNonDeltaEvent(ctx, evt);
  }

  if (multi.size > 0) {
    flushMultiMap(ctx, multi);
  }
  return ctx.state;
}

/**
 * Apply one `thread.event` to the stream state with copy-on-write structural
 * sharing. `item.delta` on an existing item avoids cloning `index`,
 * `pendingApprovals`, and `turns`.
 */
export function applyEvent(prev: StreamState, evt: ThreadEventParams): StreamState {
  if (evt.event === 'item.delta') {
    const p = evt.payload as Record<string, unknown>;
    const rawId = p.item_id;
    const itemId = typeof rawId === 'string' ? rawId : '';
    const idx = itemId ? prev.index[itemId] : undefined;
    if (idx !== undefined) {
      const rawDelta = p.delta;
      let text = '';
      let reasoning = '';
      let stdout = '';
      let stderr = '';
      if (rawDelta && typeof rawDelta === 'object') {
        const d = rawDelta as Record<string, unknown>;
        if (typeof d.text === 'string') text = d.text;
        if (typeof d.reasoning === 'string') reasoning = d.reasoning;
        if (typeof d.stdout === 'string') stdout = d.stdout;
        else if (typeof d.output === 'string') stdout = d.output;
        else if (typeof d.delta === 'string') stdout = d.delta;
        if (typeof d.stderr === 'string') stderr = d.stderr;
      } else if (typeof rawDelta === 'string') {
        stdout = rawDelta;
      }
      const nextRows = prev.rows.slice();
      nextRows[idx] = patchDeltaRow(nextRows[idx], text, reasoning, stdout, stderr);
      return {
        ...prev,
        headSeq: evt.seq_id > prev.headSeq ? evt.seq_id : prev.headSeq,
        rows: nextRows,
      };
    }
  }

  const ctx: MutableContext = {
    state: {
      ...prev,
      headSeq: evt.seq_id > prev.headSeq ? evt.seq_id : prev.headSeq,
    },
    rowsCloned: false,
    indexCloned: false,
    approvalsCloned: false,
  };

  if (evt.event === 'item.delta') {
    const p = evt.payload as Record<string, unknown>;
    const rawId = p.item_id;
    const itemId = typeof rawId === 'string' ? rawId : String(rawId ?? '');
    const idx = ensureDeltaTarget(ctx, p, itemId);
    if (idx >= 0) {
      applyDeltaPayloadDirect(ctx, idx, p);
    }
    return ctx.state;
  }

  applyNonDeltaEvent(ctx, evt);
  return ctx.state;
}

/**
 * Apply a batch of `thread.event` items in a single pass, coalescing
 * consecutive `item.delta` tokens per `item_id` so large bursts allocate at
 * most one `rows` copy and zero intermediate `Map` or `MutableContext` objects.
 */
export function applyEvents(
  prev: StreamState,
  events: readonly ThreadEventParams[],
): StreamState {
  const len = events.length;
  if (len === 0) return prev;
  if (len === 1) return applyEvent(prev, events[0]);

  const first = events[0];
  if (first.event === 'item.delta') {
    const p0 = first.payload as Record<string, unknown>;
    const firstId = p0.item_id;
    if (typeof firstId === 'string' && firstId.length > 0) {
      const idx = prev.index[firstId];
      if (idx !== undefined) {
        let maxSeq = prev.headSeq;
        let text = '';
        let reasoning = '';
        let stdout = '';
        let stderr = '';
        let singleTarget = true;

        for (let i = 0; i < len; i += 1) {
          const evt = events[i];
          if (evt.event !== 'item.delta') {
            singleTarget = false;
            break;
          }
          const p = evt.payload as Record<string, unknown>;
          if (p.item_id !== firstId) {
            singleTarget = false;
            break;
          }
          if (evt.seq_id > maxSeq) maxSeq = evt.seq_id;
          const rawDelta = p.delta;
          if (rawDelta && typeof rawDelta === 'object') {
            const d = rawDelta as Record<string, unknown>;
            if (typeof d.text === 'string' && d.text.length > 0) text += d.text;
            if (typeof d.reasoning === 'string' && d.reasoning.length > 0) reasoning += d.reasoning;
            if (typeof d.stdout === 'string' && d.stdout.length > 0) stdout += d.stdout;
            else if (typeof d.output === 'string' && d.output.length > 0) stdout += d.output;
            else if (typeof d.delta === 'string' && d.delta.length > 0) stdout += d.delta;
            if (typeof d.stderr === 'string' && d.stderr.length > 0) stderr += d.stderr;
          } else if (typeof rawDelta === 'string' && rawDelta.length > 0) {
            stdout += rawDelta;
          }
        }

        if (singleTarget) {
          const nextRows = prev.rows.slice();
          nextRows[idx] = patchDeltaRow(nextRows[idx], text, reasoning, stdout, stderr);
          return { ...prev, headSeq: maxSeq, rows: nextRows };
        }
      }
    }
  }

  return applyMixedBatch(prev, events);
}
