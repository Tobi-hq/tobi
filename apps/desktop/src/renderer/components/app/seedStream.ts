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

  const normalizedReplay = replayEvents.map((evt) =>
    evt.replay === true ? evt : { ...evt, replay: evt.replay ?? true },
  );
  let seeded = applyEvents(initialState(), normalizedReplay);
  if (initialOptimisticPrompt && seeded.rows.length === 0) {
    seeded = appendOptimisticPrompt(seeded, initialOptimisticPrompt);
  }

  for (const a of threadSnap.pending_approvals ?? []) {
    seeded.pendingApprovals[a.approval_id] = a;
  }
  if (seeded.activeTurn?.status === 'cancelled') {
    seeded.planGoal = '';
    seeded.planSteps = [];
  } else if (
    Boolean(threadSnap.active_turn_id) ||
    Boolean(threadSnap.pending_plan_approval) ||
    seeded.planSteps.length === 0
  ) {
    if (typeof threadSnap.plan_goal === 'string') {
      seeded.planGoal = threadSnap.plan_goal;
    }
    if (Array.isArray(threadSnap.plan_steps) && threadSnap.plan_steps.length > 0) {
      const isIdle = !threadSnap.active_turn_id && !threadSnap.pending_plan_approval;
      seeded.planSteps = isIdle
        ? threadSnap.plan_steps.map((s) =>
            s.status === 'in_progress' ? { ...s, status: 'abandoned' } : s,
          )
        : threadSnap.plan_steps;
    }
  }
  if (threadSnap.pending_plan_approval) {
    seeded.pendingPlanApproval = threadSnap.pending_plan_approval;
  }
  if (threadSnap.pending_question) {
    seeded.pendingQuestion = threadSnap.pending_question;
  }
  if (
    threadSnap.active_turn_id &&
    (!seeded.activeTurn || seeded.activeTurn.turn_id !== threadSnap.active_turn_id)
  ) {
    seeded.activeTurn = { turn_id: threadSnap.active_turn_id, status: 'running' };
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
