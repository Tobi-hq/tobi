import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FoldedChip } from '../src/renderer/components/FoldedChip';
import { seedStreamFromAttach } from '../src/renderer/components/app/seedStream';
import { DeclarativeUiRenderer } from '../src/renderer/components/plugins/DeclarativeUiRenderer';
import { FeedbackProvider } from '../src/renderer/components/ui';
import {
  StreamStore,
  appendOptimisticPrompt,
  initialState,
} from '../src/renderer/state/stream';
import { TobiRpcClient, type TobiBridge } from '../src/rpc/client';
import type {
  FoldedSegmentItem,
  JsonRpcNotification,
  JsonRpcResponse,
  PendingApproval,
  PendingPlanApproval,
  PendingQuestion,
  Thread,
  ThreadAttachResult,
  ThreadEventParams,
} from '../src/rpc/protocol';
import { TestProviders } from './testUtils';

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeThread(threadId: string, overrides: Partial<Thread> = {}): Thread {
  return {
    thread_id: threadId,
    workspace_root: '/ws',
    title: `Thread ${threadId}`,
    created_at: '2026-12-18T00:00:00Z',
    updated_at: '2026-12-18T00:00:00Z',
    sandbox_policy: 'workspace-write',
    approval_policy: 'on-request',
    head_seq: 0,
    ...overrides,
  };
}

function makeEvent(
  seq_id: number,
  event: ThreadEventParams['event'],
  payload: Record<string, unknown>,
  thread_id = 'thr_1',
): ThreadEventParams {
  return {
    thread_id,
    seq_id,
    event,
    payload,
    timestamp: `2026-12-18T00:00:00.${String(seq_id).padStart(3, '0')}Z`,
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

function renderWithProviders(ui: React.ReactNode) {
  return render(
    <TestProviders>
      <FeedbackProvider>{ui}</FeedbackProvider>
    </TestProviders>,
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('R2-P1-14: TobiRpcClient.attachThread concurrent attach preserves live listeners', () => {
  it('dispatches live events to existing listeners while buffering for a concurrent secondary attach', async () => {
    let notifListener: ((msg: JsonRpcNotification) => void) | null = null;
    const secondaryAttach = createDeferred<JsonRpcResponse>();
    let attachCalls = 0;

    const bridge: TobiBridge = {
      call: vi.fn((method: string) => {
        if (method === 'thread.attach') {
          attachCalls += 1;
          if (attachCalls === 1) {
            const firstRes: ThreadAttachResult = {
              thread: makeThread('thr_shared', 50),
              head_seq: 50,
              replay_events: [
                makeEvent(
                  50,
                  'item.started',
                  {
                    item: {
                      item_id: 'itm_1',
                      turn_id: 'turn_1',
                      kind: 'assistant_message',
                      status: 'in_progress',
                      text: 'hello',
                    },
                  },
                  'thr_shared',
                ),
              ],
            };
            return Promise.resolve({ jsonrpc: '2.0', id: 1, result: firstRes });
          }
          return secondaryAttach.promise;
        }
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

    const primarySingle: number[] = [];
    const primaryBatches: number[][] = [];
    client.onThreadEvent((evt) => primarySingle.push(evt.seq_id));
    client.onThreadEventBatch((evts) => primaryBatches.push(evts.map((e) => e.seq_id)));

    // 1. Primary pane attaches to thr_shared (head_seq = 50).
    await client.attachThread('thr_shared', 0);

    // 2. Secondary split pane starts attaching to the SAME thread while primary is streaming.
    const secondaryPromise = client.attachThread('thr_shared', 0);

    // Live events arrive while secondary attach is in flight (plus an older dup seq=50).
    notifListener!(makeDeltaNotification('thr_shared', 50, 'itm_1', 'dup-50'));
    notifListener!(makeDeltaNotification('thr_shared', 51, 'itm_1', ' world'));
    notifListener!(makeDeltaNotification('thr_shared', 52, 'itm_1', '!'));

    // Existing primary listeners MUST receive seq 51 and 52 immediately (and drop dup 50).
    expect(primarySingle).toEqual([51, 52]);
    expect(primaryBatches).toEqual([[51], [52]]);

    // 3. Secondary attach resolves with older snapshot head_seq=50 -> must merge 51 & 52.
    secondaryAttach.resolve({
      jsonrpc: '2.0',
      id: 2,
      result: {
        thread: makeThread('thr_shared', 50),
        head_seq: 50,
        replay_events: [
          makeEvent(
            50,
            'item.started',
            {
              item: {
                item_id: 'itm_1',
                turn_id: 'turn_1',
                kind: 'assistant_message',
                status: 'in_progress',
                text: 'hello',
              },
            },
            'thr_shared',
          ),
        ],
      } satisfies ThreadAttachResult,
    });

    const secondaryMerged = await secondaryPromise;
    expect('head_seq' in secondaryMerged ? secondaryMerged.head_seq : 0).toBe(52);
    expect(secondaryMerged.replay_events?.map((e) => e.seq_id)).toEqual([50, 51, 52]);

    // 4. Subsequent duplicate seq=52 is dropped; seq=53 is delivered live once.
    notifListener!(makeDeltaNotification('thr_shared', 52, 'itm_1', 'dup-52'));
    notifListener!(makeDeltaNotification('thr_shared', 53, 'itm_1', ' next'));
    expect(primarySingle).toEqual([51, 52, 53]);

    client.stop();
  });
});

describe('R2-P1-15: seedStreamFromAttach pending reconciliation and dead-turn cleanup', () => {
  const pendingApproval: PendingApproval = {
    approval_id: 'apr_1',
    thread_id: 'thr_1',
    turn_id: 'turn_1',
    item_id: 'itm_tc_1',
    tool_name: 'shell',
    command: 'rm -rf /tmp/x',
    reason: 'Needs approval',
    status: 'pending',
    created_at: '2026-12-18T00:00:00Z',
  };

  const pendingPlan: PendingPlanApproval = {
    approval_id: 'plan_1',
    thread_id: 'thr_1',
    turn_id: 'turn_1',
    goal: 'Refactor module',
    steps: [{ step_id: 's1', title: 'Step 1', status: 'pending' }],
  };

  const pendingQuestion: PendingQuestion = {
    question_id: 'q_1',
    thread_id: 'thr_1',
    turn_id: 'turn_1',
    title: 'Choose option',
    questions: [{ id: 'opt', question: 'Pick one', options: [{ label: 'A' }] }],
  };

  it('does not resurrect approvals, plan approvals, or questions resolved in replay/mergedLive events', () => {
    const threadSnap = makeThread('thr_1', {
      head_seq: 10,
      active_turn_id: 'turn_1',
      pending_approvals: [pendingApproval],
      pending_plan_approval: pendingPlan,
      pending_question: pendingQuestion,
    });

    const { seeded } = seedStreamFromAttach({
      thread: threadSnap,
      head_seq: 13,
      replay_events: [
        makeEvent(11, 'approval.resolved', { approval_id: 'apr_1', decision: 'approve' }),
        makeEvent(12, 'plan.approval_resolved', { approval_id: 'plan_1', decision: 'reject' }),
        makeEvent(13, 'question.resolved', { question_id: 'q_1' }),
      ],
    });

    expect(seeded.pendingApprovals).toEqual({});
    expect(seeded.pendingPlanApproval).toBeNull();
    expect(seeded.pendingQuestion).toBeNull();
  });

  it('clears pending approvals, plan approvals, and questions when turn.cancelled is in mergedLive', () => {
    const threadSnap = makeThread('thr_1', {
      head_seq: 10,
      active_turn_id: 'turn_1',
      pending_approvals: [pendingApproval],
      pending_plan_approval: pendingPlan,
      pending_question: pendingQuestion,
    });

    const { seeded } = seedStreamFromAttach({
      thread: threadSnap,
      head_seq: 11,
      replay_events: [makeEvent(11, 'turn.cancelled', { turn_id: 'turn_1', reason: 'user' })],
    });

    expect(seeded.activeTurn?.status).toBe('cancelled');
    expect(seeded.pendingApprovals).toEqual({});
    expect(seeded.pendingPlanApproval).toBeNull();
    expect(seeded.pendingQuestion).toBeNull();
  });

  it('clears stale pending approvals, plan approval, and question when active_turn_id=null cancels dead running turn', () => {
    const threadSnap = makeThread('thr_1', {
      head_seq: 4,
      active_turn_id: null,
      pending_approvals: [],
    });

    const { seeded } = seedStreamFromAttach({
      thread: threadSnap,
      head_seq: 4,
      replay_events: [
        makeEvent(1, 'turn.started', { turn_id: 'turn_1', prompt: 'Go' }),
        makeEvent(2, 'approval.requested', { approval: pendingApproval }),
        makeEvent(3, 'plan.approval_requested', { plan_approval: pendingPlan }),
        makeEvent(4, 'question.requested', { question: pendingQuestion }),
      ],
    });

    expect(seeded.activeTurn?.status).toBe('cancelled');
    expect(seeded.pendingApprovals).toEqual({});
    expect(seeded.pendingPlanApproval).toBeNull();
    expect(seeded.pendingQuestion).toBeNull();
  });
});

describe('R2-P1-17: StreamStore.setState flushes queued rAF deltas before functional updates', () => {
  it('preserves queued item.delta tokens when setState receives a functional updater', () => {
    vi.useFakeTimers();
    const rafSpy = vi
      .spyOn(globalThis, 'requestAnimationFrame')
      .mockImplementation(() => 1);
    vi.spyOn(globalThis, 'cancelAnimationFrame').mockImplementation(() => {});

    const store = new StreamStore(initialState());
    store.enqueueEvent(
      makeEvent(1, 'item.started', {
        item: {
          item_id: 'itm_a1',
          turn_id: 'turn_1',
          kind: 'assistant_message',
          status: 'in_progress',
          text: 'Hello',
        },
      }),
    );

    // Queue item.delta tokens (buffered for rAF, not yet flushed).
    store.enqueueEvent(
      makeEvent(2, 'item.delta', {
        item_id: 'itm_a1',
        kind: 'assistant_message',
        delta: { text: ' streamed' },
      }),
    );
    store.enqueueEvent(
      makeEvent(3, 'item.delta', {
        item_id: 'itm_a1',
        kind: 'assistant_message',
        delta: { text: ' tokens' },
      }),
    );
    expect(rafSpy).toHaveBeenCalled();

    // Perform a functional setState while deltas are queued in pendingQueue.
    store.setState((prev) =>
      appendOptimisticPrompt(prev, { clientKey: 'opt_1', text: 'Follow-up' }),
    );

    const state = store.getState();
    const assistant = state.rows.find((r) => r.type === 'assistant');
    expect(assistant?.type === 'assistant' ? assistant.item.text : '').toBe(
      'Hello streamed tokens',
    );
    expect(state.rows.some((r) => r.type === 'prompt' && r.clientKey === 'opt_1')).toBe(true);
    expect(state.headSeq).toBe(3);

    store.destroy();
  });

  it('discards queued deltas when setState receives a direct replacement object', () => {
    vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation(() => 1);
    vi.spyOn(globalThis, 'cancelAnimationFrame').mockImplementation(() => {});

    const store = new StreamStore(initialState());
    store.enqueueEvent(
      makeEvent(1, 'item.delta', {
        item_id: 'itm_old',
        kind: 'assistant_message',
        delta: { text: 'stale' },
      }),
    );

    store.setState(initialState());
    expect(store.getState().rows).toEqual([]);
    expect(store.getState().headSeq).toBe(0);

    store.destroy();
  });
});

describe('R2-P2-15: DeclarativeUiRenderer resets busyAction/error/notice on scope change', () => {
  it('clears busyAction when threadId changes mid-action so buttons are not stuck disabled', async () => {
    const actionDeferred = createDeferred<{ tree?: unknown; effects?: unknown[] }>();
    const secondActionDeferred = createDeferred<{ tree?: unknown; effects?: unknown[] }>();
    let actionCalls = 0;
    const tree = {
      root: {
        type: 'button' as const,
        label: 'Run Check',
        action_id: 'run_check',
      },
    };

    const call = vi.fn((method: string) => {
      if (method === 'plugin.ui.action') {
        actionCalls += 1;
        return actionCalls === 1 ? actionDeferred.promise : secondActionDeferred.promise;
      }
      return Promise.resolve({ tree });
    });
    const client = {
      call,
      onThreadEvent: vi.fn(() => () => {}),
      onNotification: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const { getByRole, rerender } = renderWithProviders(
      <DeclarativeUiRenderer
        client={client}
        pluginId="acme/ui"
        viewId="panel"
        threadId="thr-1"
        initialTree={tree}
      />,
    );

    const button = getByRole('button', { name: 'Run Check' });
    expect(button).not.toHaveAttribute('aria-busy', 'true');

    // Start an action on thr-1 -> button enters busy state (aria-busy="true", clicks gated).
    fireEvent.click(button);
    await waitFor(() => {
      expect(getByRole('button', { name: 'Run Check' })).toHaveAttribute('aria-busy', 'true');
    });

    // Switch to thr-2 while thr-1's action is still in flight.
    rerender(
      <TestProviders>
        <FeedbackProvider>
          <DeclarativeUiRenderer
            client={client}
            pluginId="acme/ui"
            viewId="panel"
            threadId="thr-2"
            initialTree={tree}
          />
        </FeedbackProvider>
      </TestProviders>,
    );

    // Button must immediately clear aria-busy (busyAction reset to null) and accept clicks.
    await waitFor(() => {
      expect(getByRole('button', { name: 'Run Check' })).not.toHaveAttribute('aria-busy', 'true');
    });

    // Resolving/rejecting the stale thr-1 action later must not set an error or re-lock thr-2.
    await act(async () => {
      actionDeferred.reject(new Error('stale thr-1 failure'));
      await Promise.resolve();
    });
    expect(getByRole('button', { name: 'Run Check' })).not.toHaveAttribute('aria-busy', 'true');

    // Clicking on thr-2 dispatches a new action (was not stuck busy).
    fireEvent.click(getByRole('button', { name: 'Run Check' }));
    expect(call).toHaveBeenCalledWith(
      'plugin.ui.action',
      expect.objectContaining({ thread_id: 'thr-2', action_id: 'run_check' }),
    );
    await act(async () => {
      secondActionDeferred.resolve({ tree });
      await Promise.resolve();
    });
  });
});

describe('R2-P2-16: FoldedChip deduplicates archive.get and discards stale responses', () => {
  function makeFoldedItem(
    segmentId = 'seg_1',
    archivedSteps: number[] = [1, 2],
  ): FoldedSegmentItem {
    return {
      item_id: `itm_${segmentId}`,
      turn_id: 'turn_1',
      kind: 'folded_segment',
      status: 'completed',
      segment: {
        segment_id: segmentId,
        goal: `Goal ${segmentId}`,
        summary: 'Summary text',
        pinned: false,
        raw_tokens: 1000,
        summary_tokens: 100,
        archived_steps: archivedSteps,
      },
    };
  }

  it('does not fire duplicate archive.get calls on rapid open/close/re-open while loading', async () => {
    const archiveDeferred = createDeferred<{
      steps: Array<{
        step_id: number;
        commands: string[];
        exit_code: number | null;
        content: string;
        truncated: boolean;
      }>;
    }>();
    const call = vi.fn(() => archiveDeferred.promise);
    const client = { call } as unknown as TobiRpcClient;

    const { getByRole, queryByText } = renderWithProviders(
      <FoldedChip item={makeFoldedItem()} client={client} threadId="thr_1" />,
    );

    const toggleBtn = getByRole('button', { name: /Compacted: Goal seg_1/i });
    fireEvent.click(toggleBtn); // open -> starts archive.get
    fireEvent.click(toggleBtn); // close while loading
    fireEvent.click(toggleBtn); // re-open while still loading

    expect(call).toHaveBeenCalledTimes(1);

    await act(async () => {
      archiveDeferred.resolve({
        steps: [
          { step_id: 1, commands: ['ls'], exit_code: 0, content: 'file.ts', truncated: false },
        ],
      });
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(queryByText('file.ts')).toBeInTheDocument();
    });
  });

  it('discards stale archive.get response and resets state when threadId or segment changes', async () => {
    const firstDeferred = createDeferred<{
      steps: Array<{
        step_id: number;
        commands: string[];
        exit_code: number | null;
        content: string;
        truncated: boolean;
      }>;
    }>();
    const secondDeferred = createDeferred<{
      steps: Array<{
        step_id: number;
        commands: string[];
        exit_code: number | null;
        content: string;
        truncated: boolean;
      }>;
    }>();
    let n = 0;
    const call = vi.fn(() => {
      n += 1;
      return n === 1 ? firstDeferred.promise : secondDeferred.promise;
    });
    const client = { call } as unknown as TobiRpcClient;

    const { getByRole, queryByText, rerender } = renderWithProviders(
      <FoldedChip item={makeFoldedItem('seg_1', [1])} client={client} threadId="thr_1" />,
    );

    // Open on thr_1 -> triggers first archive.get.
    fireEvent.click(getByRole('button', { name: /Compacted: Goal seg_1/i }));
    expect(call).toHaveBeenCalledTimes(1);

    // Switch to thr_2 while first request is still in flight -> resets open/steps/loading.
    rerender(
      <TestProviders>
        <FeedbackProvider>
          <FoldedChip item={makeFoldedItem('seg_2', [2])} client={client} threadId="thr_2" />
        </FeedbackProvider>
      </TestProviders>,
    );

    const btn2 = getByRole('button', { name: /Compacted: Goal seg_2/i });
    expect(btn2).toHaveAttribute('aria-expanded', 'false');

    // Open on thr_2 -> triggers second archive.get.
    fireEvent.click(btn2);
    expect(call).toHaveBeenCalledTimes(2);

    // Resolve stale first response -> must be ignored.
    await act(async () => {
      firstDeferred.resolve({
        steps: [
          { step_id: 1, commands: [], exit_code: 0, content: 'STALE_STEP_1', truncated: false },
        ],
      });
      await Promise.resolve();
    });
    expect(queryByText('STALE_STEP_1')).toBeNull();

    // Resolve fresh second response -> must render.
    await act(async () => {
      secondDeferred.resolve({
        steps: [
          { step_id: 2, commands: [], exit_code: 0, content: 'FRESH_STEP_2', truncated: false },
        ],
      });
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(queryByText('FRESH_STEP_2')).toBeInTheDocument();
    });
    expect(queryByText('STALE_STEP_1')).toBeNull();
  });
});
