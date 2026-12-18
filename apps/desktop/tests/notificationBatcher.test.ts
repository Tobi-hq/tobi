import { describe, expect, it } from 'vitest';
import { NotificationBatcher } from '../src/main/notificationBatcher';
import { TobiRpcClient, type TobiBridge } from '../src/rpc/client';
import type { JsonRpcNotification, ThreadEventParams } from '../src/rpc/protocol';

function makeDelta(
  threadId: string,
  seqId: number,
  itemId: string,
  delta: Record<string, string>,
): JsonRpcNotification {
  return {
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: threadId,
      seq_id: seqId,
      event: 'item.delta',
      timestamp: `2026-12-18T00:00:00.${String(seqId).padStart(3, '0')}Z`,
      payload: {
        item_id: itemId,
        delta,
      },
    },
  };
}

function makeLifecycleEvent(
  threadId: string,
  seqId: number,
  event: string,
  payload: Record<string, unknown> = {},
): JsonRpcNotification {
  return {
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: threadId,
      seq_id: seqId,
      event,
      timestamp: `2026-12-18T00:00:00.${String(seqId).padStart(3, '0')}Z`,
      payload,
    },
  };
}

describe('NotificationBatcher', () => {
  it('preserves strictly monotonic seq_id when parallel items interleave deltas in one batch', () => {
    const batches: JsonRpcNotification[][] = [];
    const batcher = new NotificationBatcher((msgs) => batches.push(msgs), 50);

    batcher.push(makeDelta('thr_1', 10, 'item_a', { text: 'a1' }));
    batcher.push(makeDelta('thr_1', 11, 'item_b', { text: 'b1' }));
    batcher.push(makeDelta('thr_1', 12, 'item_a', { text: 'a2' }));
    batcher.flush();
    batcher.dispose();

    expect(batches).toHaveLength(1);
    const flushed = batches[0];
    expect(flushed).toHaveLength(2);

    const seqs = flushed.map((n) => (n.params as { seq_id: number }).seq_id);
    expect(seqs).toEqual([11, 12]);

    const payloads = flushed.map(
      (n) => (n.params as { payload: { item_id: string; delta: Record<string, string> } }).payload,
    );
    expect(payloads).toEqual([
      { item_id: 'item_b', delta: { text: 'b1' } },
      { item_id: 'item_a', delta: { text: 'a1a2' } },
    ]);
  });

  it('never causes TobiRpcClient.acceptThreadEvent to drop interleaved live deltas', () => {
    let batchListener: ((msgs: JsonRpcNotification[]) => void) | null = null;
    const bridge: TobiBridge = {
      call: async () => ({ jsonrpc: '2.0', id: 1, result: {} }),
      onNotification: () => () => {},
      onNotificationBatch: (listener) => {
        batchListener = listener;
        return () => {
          batchListener = null;
        };
      },
      getStatus: async () => ({ connected: true }),
      connect: async () => ({ connected: true }),
      disconnect: async () => {},
    };

    const client = new TobiRpcClient(bridge);
    const delivered: ThreadEventParams[] = [];
    client.onThreadEvent((evt) => delivered.push(evt));
    client.start();

    const batcher = new NotificationBatcher((msgs) => batchListener?.(msgs), 50);

    // Interleaved parallel tool call stdout/text deltas followed by completion.
    batcher.push(makeDelta('thr_1', 10, 'item_a', { stdout: 'a1-' }));
    batcher.push(makeDelta('thr_1', 11, 'item_b', { stdout: 'b1-' }));
    batcher.push(makeDelta('thr_1', 12, 'item_a', { stdout: 'a2' }));
    batcher.push(makeDelta('thr_1', 13, 'item_b', { stdout: 'b2' }));
    batcher.push(makeDelta('thr_1', 14, 'item_a', { stdout: '-a3' }));
    batcher.push(makeLifecycleEvent('thr_1', 15, 'item.completed', { item_id: 'item_a' }));

    batcher.dispose();
    client.stop();

    expect(delivered.map((e) => e.seq_id)).toEqual([13, 14, 15]);
    expect(delivered[0].payload).toEqual({ item_id: 'item_b', delta: { stdout: 'b1-b2' } });
    expect(delivered[1].payload).toEqual({ item_id: 'item_a', delta: { stdout: 'a1-a2-a3' } });
    expect(delivered[2].event).toBe('item.completed');
  });

  it('preserves per-thread monotonic seq_id across interleaved threads', () => {
    const batches: JsonRpcNotification[][] = [];
    const batcher = new NotificationBatcher((msgs) => batches.push(msgs), 50);

    batcher.push(makeDelta('thr_1', 1, 'item_a', { text: '1a' }));
    batcher.push(makeDelta('thr_2', 5, 'item_x', { text: '2x' }));
    batcher.push(makeDelta('thr_1', 2, 'item_b', { text: '1b' }));
    batcher.push(makeDelta('thr_1', 3, 'item_a', { text: '1a2' }));
    batcher.push(makeDelta('thr_2', 6, 'item_x', { text: '2x2' }));
    batcher.flush();
    batcher.dispose();

    expect(batches).toHaveLength(1);
    const byThread = new Map<string, number[]>();
    for (const msg of batches[0]) {
      const p = msg.params as { thread_id: string; seq_id: number };
      const list = byThread.get(p.thread_id) ?? [];
      list.push(p.seq_id);
      byThread.set(p.thread_id, list);
    }
    expect(byThread.get('thr_1')).toEqual([2, 3]);
    expect(byThread.get('thr_2')).toEqual([6]);
  });
});
