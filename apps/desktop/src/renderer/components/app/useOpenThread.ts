/**
 * Thread attach & replay seeding helper hook for `useAppWorkspace`.
 *
 * Uses single-pass `applyEvents` to reduce replayed history in O(N) without
 * quadratic array/index copies.
 */
import { useCallback, useRef, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { Effort, Telemetry, Thread } from '../../../rpc/protocol';
import { type OptimisticPromptInput, type StreamState } from '../../state/stream';
import { seedStreamFromAttach } from './seedStream';
import { flagsToAgentMode, policiesToTier, type AgentMode, type SecurityTier } from '../Composer';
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
  setLlmAutoApprove?: Dispatch<SetStateAction<boolean>>;
  setReasoningEffort: Dispatch<SetStateAction<Effort | 'default'>>;
  setAgentMode: Dispatch<SetStateAction<AgentMode>>;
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
  setLlmAutoApprove,
  setReasoningEffort,
  setAgentMode,
  setUnreadThreads,
  setRecentWorkspaces,
  setActiveWorkspaceRoot,
  setView,
  setDiffRefresh,
  setTasksRefreshToken,
}: UseOpenThreadParams) {
  const requestSeqRef = useRef(0);

  return useCallback(
    async (
      threadId: string,
      sinceSeq?: number | null,
      recordHistory = true,
      initialOptimisticPrompt?: OptimisticPromptInput,
    ) => {
      const reqSeq = ++requestSeqRef.current;
      if (activeThreadIdRef.current && activeThreadIdRef.current !== threadId) {
        await detachCurrentThread();
        if (reqSeq !== requestSeqRef.current) return;
      }
      const attached = await client.attachThread(threadId, sinceSeq ?? null);
      if (reqSeq !== requestSeqRef.current) return;
      const { threadSnap, seeded, latestTelemetry } = seedStreamFromAttach(
        attached,
        initialOptimisticPrompt,
      );
      activeThreadIdRef.current = threadSnap.thread_id;
      client.advanceSeq(threadSnap.thread_id, seeded.headSeq);

      setTelemetry(latestTelemetry);
      setStream(seeded);
      setThread(threadSnap);
      setTier(policiesToTier(threadSnap.sandbox_policy, threadSnap.approval_policy));
      setLlmAutoApprove?.(Boolean(threadSnap.llm_auto_approve));
      setReasoningEffort(threadSnap.reasoning_effort ?? 'default');
      setAgentMode(flagsToAgentMode(threadSnap.plan_mode, threadSnap.goal_mode));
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
      setLlmAutoApprove,
      setAgentMode,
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
