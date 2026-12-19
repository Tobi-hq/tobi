/**
 * Shared thread-attach replay seeding helper used by both `useOpenThread`
 * (primary conversation pane) and `useSplitPaneThread` (secondary split pane).
 */
import type { Telemetry, Thread, ThreadAttachResult, ThreadEventParams } from '../../../rpc/protocol';
import {
  appendOptimisticPrompt,
  applyEvents,
  initialState,
  type OptimisticPromptInput,
  type StreamState,
} from '../../state/stream';

export interface SeededThreadStream {
  threadSnap: Thread;
  seeded: StreamState;
  latestTelemetry: Telemetry | null;
}

/** Seed a `StreamState` snapshot from a `thread.attach` RPC response. */
export function seedStreamFromAttach(
  attached: ThreadAttachResult | Thread,
  initialOptimisticPrompt?: OptimisticPromptInput,
): SeededThreadStream {
  const threadSnap: Thread = 'thread' in attached ? attached.thread : attached;
  const headSeq = 'head_seq' in attached ? attached.head_seq : threadSnap.head_seq;
  const replayEvents: ThreadEventParams[] =
    'replay_events' in attached && Array.isArray(attached.replay_events)
      ? attached.replay_events
      : [];

  const baseline = initialState();
  for (const a of threadSnap.pending_approvals ?? []) {
    baseline.pendingApprovals[a.approval_id] = a;
  }
  if (threadSnap.pending_plan_approval) {
    baseline.pendingPlanApproval = threadSnap.pending_plan_approval;
  }
  if (threadSnap.pending_question) {
    baseline.pendingQuestion = threadSnap.pending_question;
  }
  if (threadSnap.pending_secret_prompt) {
    baseline.pendingSecretPrompt = threadSnap.pending_secret_prompt;
  }

  const normalizedReplay = replayEvents.map((evt) =>
    evt.replay === true ? evt : { ...evt, replay: evt.replay ?? true },
  );
  let seeded = applyEvents(baseline, normalizedReplay);
  if (initialOptimisticPrompt && seeded.rows.length === 0) {
    seeded = appendOptimisticPrompt(seeded, initialOptimisticPrompt);
  }

  if (seeded.activeTurn?.status === 'cancelled') {
    seeded.planGoal = '';
    seeded.planSteps = [];
  } else if (
    Boolean(threadSnap.active_turn_id) ||
    Boolean(seeded.pendingPlanApproval) ||
    seeded.planSteps.length === 0
  ) {
    if (typeof threadSnap.plan_goal === 'string') {
      seeded.planGoal = threadSnap.plan_goal;
    }
    if (Array.isArray(threadSnap.plan_steps) && threadSnap.plan_steps.length > 0) {
      const isIdle = !threadSnap.active_turn_id && !seeded.pendingPlanApproval;
      seeded.planSteps = isIdle
        ? threadSnap.plan_steps.map((s) =>
            s.status === 'in_progress' ? { ...s, status: 'abandoned' } : s,
          )
        : threadSnap.plan_steps;
    }
  }
  if (
    threadSnap.active_turn_id &&
    (!seeded.activeTurn || seeded.activeTurn.turn_id !== threadSnap.active_turn_id)
  ) {
    seeded.activeTurn = { turn_id: threadSnap.active_turn_id, status: 'running' };
  } else if (!threadSnap.active_turn_id && seeded.activeTurn?.status === 'running') {
    const staleTurnId = seeded.activeTurn.turn_id;
    seeded.activeTurn = { turn_id: staleTurnId, status: 'cancelled' };
    seeded.turns = seeded.turns.map((t) =>
      t.turn_id === staleTurnId && t.status === 'running' ? { ...t, status: 'cancelled' } : t,
    );
    seeded.rows = seeded.rows.map((r) => {
      if (r.type === 'assistant' && r.item.status !== 'completed') {
        return { ...r, item: { ...r.item, status: 'completed' as const } };
      }
      if (
        r.type === 'tool_call' &&
        r.item.status !== 'completed' &&
        r.item.status !== 'cancelled' &&
        r.item.status !== 'failed'
      ) {
        return {
          ...r,
          item: { ...r.item, status: 'cancelled' as const, ok: r.item.ok ?? false },
        };
      }
      return r;
    });
    let approvalsChanged = false;
    const nextApprovals = { ...seeded.pendingApprovals };
    for (const [aid, ap] of Object.entries(nextApprovals)) {
      const apTurnId = (ap as unknown as { turn_id?: string }).turn_id;
      if (!staleTurnId || !apTurnId || apTurnId === staleTurnId) {
        delete nextApprovals[aid];
        approvalsChanged = true;
      }
    }
    if (approvalsChanged) {
      seeded.pendingApprovals = nextApprovals;
    }
    if (
      seeded.pendingPlanApproval &&
      (!staleTurnId ||
        !seeded.pendingPlanApproval.turn_id ||
        seeded.pendingPlanApproval.turn_id === staleTurnId)
    ) {
      seeded.pendingPlanApproval = null;
    }
    if (
      seeded.pendingQuestion &&
      (!staleTurnId ||
        !seeded.pendingQuestion.turn_id ||
        seeded.pendingQuestion.turn_id === staleTurnId)
    ) {
      seeded.pendingQuestion = null;
    }
    if (
      seeded.pendingSecretPrompt &&
      (!staleTurnId ||
        !seeded.pendingSecretPrompt.turn_id ||
        seeded.pendingSecretPrompt.turn_id === staleTurnId)
    ) {
      seeded.pendingSecretPrompt = null;
    }
  }
  seeded.headSeq = Math.max(seeded.headSeq, headSeq ?? 0);

  let latestTelemetry: Telemetry | null = null;
  for (let i = seeded.rows.length - 1; i >= 0; i -= 1) {
    const r = seeded.rows[i];
    if (r.type === 'telemetry') {
      latestTelemetry = r.item.telemetry;
      break;
    }
  }

  return { threadSnap, seeded, latestTelemetry };
}
