import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useOpenThread } from '../src/renderer/components/app/useOpenThread';
import { initialState, type StreamState } from '../src/renderer/state/stream';
import { TobiRpcClient, type TobiBridge } from '../src/rpc/client';
import type {
  JsonRpcNotification,
  JsonRpcResponse,
  Telemetry,
  Thread,
  ThreadAttachResult,
  ThreadEventParams,
} from '../src/rpc/protocol';

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (err: unknown) => void;
}

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeThread(threadId: string, headSeq = 0): Thread {
  return {
    thread_id: threadId,
    workspace_root: '/ws',
    title: `Thread ${threadId}`,
    created_at: '2026-12-18T00:00:00Z',
    updated_at: '2026-12-18T00:00:00Z',
    sandbox_policy: 'workspace-write',
    approval_policy: 'on-request',
    head_seq: headSeq,
  };
}

function makeAssistantEvent(
  threadId: string,
  seqId: number,
  itemId: string,
  text: string,
  replay = false,
): ThreadEventParams {
  return {
    thread_id: threadId,
    seq_id: seqId,
    replay,
    timestamp: `2026-12-18T00:00:00.${String(seqId).padStart(3, '0')}Z`,
    event: 'item.started',
    payload: {
      item: {
        item_id: itemId,
        turn_id: 'turn_1',
        kind: 'assistant_message',
        status: 'in_progress',
        text,
      },
    },
  };
}

function makeDeltaNotification(
  threadId: string,
  seqId: number,
  itemId: string,
  text: string,
): JsonRpcNotification {
  return {
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: threadId,
      seq_id: seqId,
      replay: false,
      timestamp: `2026-12-18T00:00:00.${String(seqId).padStart(3, '0')}Z`,
      event: 'item.delta',
      payload: {
        item_id: itemId,
        delta: { text },
      },
    },
  };
}

describe('TobiRpcClient.attachThread live-event buffering', () => {
  it('buffers in-flight live events, merges seq_id > replay head in order, and keeps watermark consistent', async () => {
    let notifListener: ((msg: JsonRpcNotification) => void) | null = null;
    const attachDeferred = createDeferred<JsonRpcResponse>();

    const bridge: TobiBridge = {
      call: vi.fn((method: string) => {
        if (method === 'thread.attach') return attachDeferred.promise;
        return Promise.resolve({ jsonrpc: '2.0', id: 1, result: {} });
      }),
      onNotification: (listener) => {
        notifListener = listener;
        return () => {
          notifListener = null;
        };
      },
      getStatus: async () => ({ connected: true }),
      connect: async () => ({ connected: true }),
      disconnect: async () => {},
    };

    const client = new TobiRpcClient(bridge);
    client.start();

    const receivedLive: ThreadEventParams[] = [];
    client.onThreadEvent((evt) => receivedLive.push(evt));

    const attachPromise = client.attachThread('thr_1', 0);

    // Live events arrive while thread.attach is still in flight (including an
    // overlapping seq=50 and out-of-order 52 before 51).
    notifListener!(makeDeltaNotification('thr_1', 50, 'item_1', 'dup-50'));
    notifListener!(makeDeltaNotification('thr_1', 52, 'item_1', ' live-52'));
    notifListener!(makeDeltaNotification('thr_1', 51, 'item_1', ' live-51'));

    // Live listeners must NOT receive them before attach completes.
    expect(receivedLive).toEqual([]);

    const replayResult: ThreadAttachResult = {
      thread: makeThread('thr_1', 50),
      head_seq: 50,
      replay_events: [
        makeAssistantEvent('thr_1', 49, 'item_1', 'hello', true),
        {
          thread_id: 'thr_1',
          seq_id: 50,
          replay: true,
          timestamp: '2026-12-18T00:00:00.050Z',
          event: 'item.delta',
          payload: { item_id: 'item_1', delta: { text: ' world' } },
        },
      ],
    };

    attachDeferred.resolve({ jsonrpc: '2.0', id: 1, result: replayResult });
    const merged = await attachPromise;

    expect('head_seq' in merged ? merged.head_seq : 0).toBe(52);
    expect(merged.replay_events?.map((e) => e.seq_id)).toEqual([49, 50, 51, 52]);

    // Duplicate seq=52 after attach is dropped; seq=53 is delivered live.
    notifListener!(makeDeltaNotification('thr_1', 52, 'item_1', 'dup-52'));
    notifListener!(makeDeltaNotification('thr_1', 53, 'item_1', ' live-53'));

    expect(receivedLive.map((e) => e.seq_id)).toEqual([53]);
    client.stop();
  });
});

describe('useOpenThread race protection and in-flight live reconciliation', () => {
  function setupHook(client: TobiRpcClient, detachCurrentThread = vi.fn(async () => {})) {
    const activeThreadIdRef = { current: null as string | null };
    let currentStream: StreamState = initialState();
    let currentThread: Thread | null = null;
    let currentTelemetry: Telemetry | null = null;

    const setStream = vi.fn((update: StreamState | ((prev: StreamState) => StreamState)) => {
      currentStream = typeof update === 'function' ? update(currentStream) : update;
    });
    const setThread = vi.fn((update: Thread | null | ((prev: Thread | null) => Thread | null)) => {
      currentThread = typeof update === 'function' ? update(currentThread) : update;
    });
    const setTelemetry = vi.fn(
      (update: Telemetry | null | ((prev: Telemetry | null) => Telemetry | null)) => {
        currentTelemetry = typeof update === 'function' ? update(currentTelemetry) : update;
      },
    );

    const { result } = renderHook(() =>
      useOpenThread({
        client,
        activeThreadIdRef,
        detachCurrentThread,
        refreshBackgroundCount: vi.fn(async () => {}),
        pushHistory: vi.fn(),
        setTelemetry,
        setStream,
        setThread,
        setTier: vi.fn(),
        setReasoningEffort: vi.fn(),
        setAgentMode: vi.fn(),
        setUnreadThreads: vi.fn(),
        setRecentWorkspaces: vi.fn(),
        setActiveWorkspaceRoot: vi.fn(),
        setView: vi.fn(),
        setDiffRefresh: vi.fn(),
        setTasksRefreshToken: vi.fn(),
      }),
    );

    return {
      openThread: result.current,
      activeThreadIdRef,
      getStream: () => currentStream,
      getThread: () => currentThread,
      setStream,
      setThread,
    };
  }

  it('discards stale A response when rapid A -> B switch resolves B before A', async () => {
    const attachA = createDeferred<JsonRpcResponse>();
    const attachB = createDeferred<JsonRpcResponse>();

    const bridge: TobiBridge = {
      call: vi.fn((method: string, params?: unknown) => {
        if (method === 'thread.attach') {
          const tid = (params as { thread_id?: string })?.thread_id;
          if (tid === 'thr_A') return attachA.promise;
          if (tid === 'thr_B') return attachB.promise;
        }
        return Promise.resolve({ jsonrpc: '2.0', id: 1, result: {} });
      }),
      onNotification: () => () => {},
      getStatus: async () => ({ connected: true }),
      connect: async () => ({ connected: true }),
      disconnect: async () => {},
    };

    const client = new TobiRpcClient(bridge);
    client.start();
    const harness = setupHook(client);

    const openA = harness.openThread('thr_A', 0);
    const openB = harness.openThread('thr_B', 0);

    // B resolves first.
    attachB.resolve({
      jsonrpc: '2.0',
      id: 2,
      result: {
        thread: makeThread('thr_B', 10),
        head_seq: 10,
        replay_events: [makeAssistantEvent('thr_B', 10, 'item_b', 'from B', true)],
      },
    });
    await act(async () => {
      await openB;
    });

    expect(harness.activeThreadIdRef.current).toBe('thr_B');
    expect(harness.getThread()?.thread_id).toBe('thr_B');
    expect(harness.getStream().headSeq).toBe(10);

    // Slower A resolves later — must be discarded without hijacking state.
    attachA.resolve({
      jsonrpc: '2.0',
      id: 1,
      result: {
        thread: makeThread('thr_A', 5),
        head_seq: 5,
        replay_events: [makeAssistantEvent('thr_A', 5, 'item_a', 'from A', true)],
      },
    });
    await act(async () => {
      await openA;
    });

    expect(harness.activeThreadIdRef.current).toBe('thr_B');
    expect(harness.getThread()?.thread_id).toBe('thr_B');
    expect(harness.getStream().headSeq).toBe(10);
    expect(harness.setThread).toHaveBeenCalledTimes(1);
    expect(harness.setStream).toHaveBeenCalledTimes(1);
    client.stop();
  });

  it('preserves live events arriving during attachThread in seeded StreamState', async () => {
    let notifListener: ((msg: JsonRpcNotification) => void) | null = null;
    const attachDeferred = createDeferred<JsonRpcResponse>();

    const bridge: TobiBridge = {
      call: vi.fn((method: string) => {
        if (method === 'thread.attach') return attachDeferred.promise;
        return Promise.resolve({ jsonrpc: '2.0', id: 1, result: {} });
      }),
      onNotification: (listener) => {
        notifListener = listener;
        return () => {
          notifListener = null;
        };
      },
      getStatus: async () => ({ connected: true }),
      connect: async () => ({ connected: true }),
      disconnect: async () => {},
    };

    const client = new TobiRpcClient(bridge);
    client.start();
    const harness = setupHook(client);

    const openPromise = harness.openThread('thr_live', 0);

    // Live delta seq=51 arrives while thread.attach is in flight.
    notifListener!(makeDeltaNotification('thr_live', 51, 'item_1', ' world'));

    attachDeferred.resolve({
      jsonrpc: '2.0',
      id: 1,
      result: {
        thread: makeThread('thr_live', 50),
        head_seq: 50,
        replay_events: [makeAssistantEvent('thr_live', 50, 'item_1', 'hello', true)],
      },
    });

    await act(async () => {
      await openPromise;
    });

    const stream = harness.getStream();
    expect(stream.headSeq).toBe(51);
    const assistantRow = stream.rows.find((r) => r.type === 'assistant');
    expect(assistantRow && assistantRow.type === 'assistant' ? assistantRow.item.text : '').toBe(
      'hello world',
    );
    client.stop();
  });
});
