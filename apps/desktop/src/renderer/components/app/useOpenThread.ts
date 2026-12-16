/**
 * Thread attach & replay seeding helper hook for `useAppWorkspace`.
 *
 * Uses single-pass `applyEvents` to reduce replayed history in O(N) without
 * quadratic array/index copies.
 */
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { Effort, Telemetry, Thread, ThreadEventParams } from '../../../rpc/protocol';
import {
  appendOptimisticPrompt,
  applyEvents,
  initialState,
  type OptimisticPromptInput,
  type StreamState,
} from '../../state/stream';
import { policiesToTier, type SecurityTier } from '../Composer';
import type { NavView } from '../LeftRail';
import { UNREAD_THREADS_KEY, addRecentWorkspace, persistStringList } from './storage';

export interface UseOpenThreadParams {
  client: TobiRpcClient;
  activeThreadIdRef: MutableRefObject<string | null>;
  detachCurrentThread: () => Promise<void>;
  refreshBackgroundCount: (tid?: string | null) => Promise<void>;
  pushHistory: (target: string | null) => void;
  setTelemetry: Dispatch<SetStateAction<Telemetry | null>>;
  setStream: Dispatch<SetStateAction<StreamState>>;
  setThread: Dispatch<SetStateAction<Thread | null>>;
  setTier: Dispatch<SetStateAction<SecurityTier>>;
  setReasoningEffort: Dispatch<SetStateAction<Effort | 'default'>>;
  setPlanMode: Dispatch<SetStateAction<boolean>>;
  setUnreadThreads: Dispatch<SetStateAction<string[]>>;
  setRecentWorkspaces: Dispatch<SetStateAction<string[]>>;
  setActiveWorkspaceRoot: Dispatch<SetStateAction<string>>;
  setView: Dispatch<SetStateAction<NavView>>;
  setDiffRefresh: Dispatch<SetStateAction<number>>;
  setTasksRefreshToken: Dispatch<SetStateAction<number>>;
}

/** Attach to a thread by ID, replay events into `StreamState`, and sync shell metadata. */
export function useOpenThread({
  client,
  activeThreadIdRef,
  detachCurrentThread,
  refreshBackgroundCount,
  pushHistory,
  setTelemetry,
  setStream,
  setThread,
  setTier,
  setReasoningEffort,
  setPlanMode,
  setUnreadThreads,
  setRecentWorkspaces,
  setActiveWorkspaceRoot,
  setView,
  setDiffRefresh,
  setTasksRefreshToken,
}: UseOpenThreadParams) {
  return useCallback(
    async (
      threadId: string,
      sinceSeq?: number | null,
      recordHistory = true,
      initialOptimisticPrompt?: OptimisticPromptInput,
    ) => {
      if (activeThreadIdRef.current && activeThreadIdRef.current !== threadId) {
        await detachCurrentThread();
      }
      const attached = await client.attachThread(threadId, sinceSeq ?? null);
      const threadSnap: Thread = 'thread' in attached ? attached.thread : attached;
      const headSeq = 'head_seq' in attached ? attached.head_seq : threadSnap.head_seq;
      const replayEvents: ThreadEventParams[] = Array.isArray(attached.replay_events)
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
      if (
        threadSnap.active_turn_id &&
        (!seeded.activeTurn || seeded.activeTurn.turn_id !== threadSnap.active_turn_id)
      ) {
        seeded.activeTurn = { turn_id: threadSnap.active_turn_id, status: 'running' };
      }
      seeded.headSeq = Math.max(seeded.headSeq, headSeq ?? 0);
      activeThreadIdRef.current = threadSnap.thread_id;
      client.advanceSeq(threadSnap.thread_id, seeded.headSeq);

      let latestTelemetry: Telemetry | null = null;
      for (let i = seeded.rows.length - 1; i >= 0; i -= 1) {
        const r = seeded.rows[i];
        if (r.type === 'telemetry') {
          latestTelemetry = r.item.telemetry;
          break;
        }
      }

      setTelemetry(latestTelemetry);
      setStream(seeded);
      setThread(threadSnap);
      setTier(policiesToTier(threadSnap.sandbox_policy, threadSnap.approval_policy));
      setReasoningEffort(threadSnap.reasoning_effort ?? 'default');
      setPlanMode(Boolean(threadSnap.plan_mode));
      setUnreadThreads((prev) => {
        if (!prev.includes(threadSnap.thread_id)) return prev;
        const next = prev.filter((id) => id !== threadSnap.thread_id);
        persistStringList(UNREAD_THREADS_KEY, next);
        return next;
      });
      if (threadSnap.workspace_root) {
        setRecentWorkspaces((prev) => addRecentWorkspace(prev, threadSnap.workspace_root));
        setActiveWorkspaceRoot(threadSnap.workspace_root);
      }
      setView('conversation');
      setDiffRefresh((n) => n + 1);
      setTasksRefreshToken((n) => n + 1);
      void refreshBackgroundCount(threadSnap.thread_id);
      if (recordHistory) pushHistory(threadSnap.thread_id);
    },
    [
      activeThreadIdRef,
      client,
      detachCurrentThread,
      pushHistory,
      refreshBackgroundCount,
      setActiveWorkspaceRoot,
      setDiffRefresh,
      setPlanMode,
      setReasoningEffort,
      setRecentWorkspaces,
      setStream,
      setTasksRefreshToken,
      setTelemetry,
      setThread,
      setTier,
      setUnreadThreads,
      setView,
    ],
  );
}
