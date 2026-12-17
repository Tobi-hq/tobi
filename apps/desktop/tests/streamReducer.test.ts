import { describe, expect, it } from 'vitest';
import type { Thread, ThreadEventParams } from '../src/rpc/protocol';
import { seedStreamFromAttach } from '../src/renderer/components/app/seedStream';
import { applyEvents, initialState } from '../src/renderer/state/stream';

function evt(
  seq_id: number,
  event: ThreadEventParams['event'],
  payload: Record<string, unknown>,
  thread_id = 'thr_test',
): ThreadEventParams {
  return {
    thread_id,
    seq_id,
    event,
    payload,
    timestamp: '2026-12-17T12:00:00Z',
  };
}

describe('stream reducer & seedStreamFromAttach', () => {
  it('reduces streamed deltas, parallel tool calls, widget items, and turn completion', () => {
    const events: ThreadEventParams[] = [
      evt(1, 'turn.started', { turn_id: 'turn_1', prompt: 'Inspect files', step: 1 }),
      evt(2, 'item.started', { turn_id: 'turn_1', item_id: 'itm_tc_0', kind: 'tool_call', status: 'running', tool_name: 'read_file', args: { path: 'a.ts' } }),
      evt(3, 'item.started', { turn_id: 'turn_1', item_id: 'itm_tc_1', kind: 'tool_call', status: 'running', tool_name: 'read_file', args: { path: 'b.ts' } }),
      evt(4, 'item.started', { turn_id: 'turn_1', item_id: 'itm_tc_2', kind: 'tool_call', status: 'running', tool_name: 'grep', args: { pattern: 'foo' } }),
      // Out-of-order completion as parallel calls finish at different times.
      evt(5, 'item.completed', { turn_id: 'turn_1', item_id: 'itm_tc_1', kind: 'tool_call', status: 'completed', tool_name: 'read_file', args: { path: 'b.ts' }, result: { ok: true, output: 'b' } }),
      evt(6, 'item.completed', { turn_id: 'turn_1', item_id: 'itm_tc_0', kind: 'tool_call', status: 'completed', tool_name: 'read_file', args: { path: 'a.ts' }, result: { ok: true, output: 'a' } }),
      evt(7, 'item.completed', { turn_id: 'turn_1', item_id: 'itm_tc_2', kind: 'tool_call', status: 'completed', tool_name: 'grep', args: { pattern: 'foo' }, result: { ok: true, output: 'hit' } }),
      evt(8, 'item.completed', { turn_id: 'turn_1', item_id: 'itm_w1', kind: 'widget', status: 'completed', widget: { widget_id: 'w_1', title: 'Summary Chart', html: '<svg/>', summary: 'chart' } }),
      evt(9, 'item.delta', { turn_id: 'turn_1', item_id: 'itm_a1', kind: 'assistant_message', delta: { reasoning: 'Thinking...' } }),
      evt(10, 'item.delta', { turn_id: 'turn_1', item_id: 'itm_a1', kind: 'assistant_message', delta: { text: 'Done!' } }),
      evt(11, 'item.completed', { turn_id: 'turn_1', item_id: 'itm_a1', kind: 'assistant_message', status: 'completed', text: 'Done!', reasoning: 'Thinking...' }),
      evt(12, 'turn.completed', { turn_id: 'turn_1', status: 'completed' }),
    ];

    const state = applyEvents(initialState(), events);
    expect(state.headSeq).toBe(12);
    expect(state.activeTurn?.status).toBe('completed');

    const toolRows = state.rows.filter((r) => r.type === 'tool_call');
    expect(toolRows).toHaveLength(3);
    expect(toolRows.every((r) => r.type === 'tool_call' && r.item.status === 'completed')).toBe(true);

    const widgetRow = state.rows.find((r) => r.type === 'widget');
    expect(widgetRow?.type === 'widget' && widgetRow.item.widget.title).toBe('Summary Chart');

    const assistantRow = state.rows.find((r) => r.type === 'assistant');
    expect(assistantRow?.type === 'assistant' && assistantRow.item.text).toBe('Done!');
  });

  it('emits restart-specific notice for turn.cancelled with reason=server_restarted', () => {
    const state = applyEvents(initialState(), [
      evt(1, 'turn.started', { turn_id: 'turn_orphan', prompt: 'hello' }),
      evt(2, 'turn.cancelled', { turn_id: 'turn_orphan', reason: 'server_restarted' }),
    ]);

    const notice = state.rows.find((r) => r.type === 'notice');
    expect(notice).toBeDefined();
    expect(notice?.type === 'notice' && notice.noticeKey).toBe('stream.turnInterruptedRestart');
    expect(state.activeTurn?.status).toBe('cancelled');
  });

  it('tracks question.requested and clears it on question.resolved', () => {
    const s1 = applyEvents(initialState(), [
      evt(1, 'question.requested', {
        question: {
          question_id: 'q_1',
          thread_id: 'thr_test',
          turn_id: 'turn_1',
          title: 'Pick mode',
          questions: [{ id: 'm', question: 'Which mode?', options: [{ label: 'Fast' }] }],
        },
      }),
    ]);
    expect(s1.pendingQuestion?.question_id).toBe('q_1');

    const s2 = applyEvents(s1, [evt(2, 'question.resolved', { question_id: 'q_1' })]);
    expect(s2.pendingQuestion).toBeNull();
  });

  it('settles stale running items when thread snapshot has active_turn_id=null', () => {
    const threadSnap: Thread = {
      thread_id: 'thr_test',
      workspace_root: '/tmp/ws',
      title: 'Stale test',
      model: 'gpt-5',
      provider_protocol: 'openai_responses',
      profile: 'frontier-cloud',
      billing_mode: 'pay_as_you_go',
      sandbox_policy: 'workspace-write',
      approval_policy: 'on-request',
      frozen_toolset_digest: '0'.repeat(64),
      horizon_step: 1,
      head_seq: 3,
      active_turn_id: null,
      pending_approvals: [],
    };

    const { seeded } = seedStreamFromAttach({
      thread: threadSnap,
      head_seq: 3,
      replay_events: [
        evt(1, 'turn.started', { turn_id: 'turn_stale', prompt: 'run' }),
        evt(2, 'item.started', { turn_id: 'turn_stale', item_id: 'itm_tc', kind: 'tool_call', status: 'running', tool_name: 'shell', args: { command: 'sleep 10' } }),
        evt(3, 'item.delta', { turn_id: 'turn_stale', item_id: 'itm_msg', kind: 'assistant_message', delta: { reasoning: 'Thinking...' } }),
      ],
    });

    expect(seeded.activeTurn?.status).toBe('cancelled');
    const tc = seeded.rows.find((r) => r.type === 'tool_call');
    expect(tc?.type === 'tool_call' && tc.item.status).toBe('cancelled');
    const msg = seeded.rows.find((r) => r.type === 'assistant');
    expect(msg?.type === 'assistant' && msg.item.status).toBe('completed');
  });
});
