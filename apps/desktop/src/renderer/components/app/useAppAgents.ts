/**
 * Running agents and subagent run coordination hook for `App.tsx`.
 *
 * Computes the active/background thread list, title map, and stop/open
 * handlers for `RunningAgentsPopover`.
 */
import { useCallback, useMemo, type Dispatch, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { Thread, ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { folderName } from '../LeftRail';
import type { RunningAgentThread } from '../RunningAgentsPopover';
import type { InspectorTabRequest } from '../Inspector';
import { useFeedback } from '../ui';

export interface UseAppAgentsParams {
  client: TobiRpcClient;
  thread: Thread | null;
  recentThreads: ThreadSummary[];
  running: boolean;
  activeTurnId: string | null | undefined;
  cancelTurn: () => Promise<void>;
  resumeThread: (threadId: string, recordHistory?: boolean) => Promise<void>;
  openInspectorTab: (kind: InspectorTabRequest['kind']) => void;
  refreshRecentThreads: () => Promise<void>;
  refreshBackgroundCount: (tid?: string | null) => Promise<void>;
  setTasksRefreshToken: Dispatch<SetStateAction<number>>;
}

/** Derive running agent summaries and expose stop/open callbacks. */
export function useAppAgents({
  client,
  thread,
  recentThreads,
  running,
  activeTurnId,
  cancelTurn,
  resumeThread,
  openInspectorTab: _openInspectorTab,
  refreshRecentThreads,
  refreshBackgroundCount,
  setTasksRefreshToken,
}: UseAppAgentsParams) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const runningAgentThreads = useMemo<RunningAgentThread[]>(() => {
    const items: RunningAgentThread[] = [];
    const seen = new Set<string>();
    const activeTid = thread?.thread_id ?? null;

    if (running && thread) {
      const summary = recentThreads.find((rt) => rt.thread_id === thread.thread_id);
      items.push({
        threadId: thread.thread_id,
        title: thread.title || summary?.title || t('nav.untitledSession'),
        project: folderName(thread.workspace_root),
        turnId: activeTurnId ?? thread.active_turn?.turn_id ?? summary?.active_turn_id ?? null,
        isCurrent: true,
      });
      seen.add(thread.thread_id);
    }

    for (const rt of recentThreads) {
      if (!rt.active_turn_id || seen.has(rt.thread_id)) continue;
      if (activeTid && rt.thread_id === activeTid && !running) continue;
      seen.add(rt.thread_id);
      items.push({
        threadId: rt.thread_id,
        title: rt.title || t('nav.untitledSession'),
        project: folderName(rt.workspace_root),
        turnId: rt.active_turn_id,
        isCurrent: false,
      });
    }
    return items;
  }, [activeTurnId, recentThreads, running, t, thread]);

  const threadTitlesById = useMemo<Record<string, string>>(() => {
    const map: Record<string, string> = {};
    for (const rt of recentThreads) {
      if (rt.title) map[rt.thread_id] = rt.title;
    }
    if (thread?.thread_id && thread.title) {
      map[thread.thread_id] = thread.title;
    }
    return map;
  }, [recentThreads, thread?.thread_id, thread?.title]);

  const stopAgentThread = useCallback(
    async (targetThreadId: string, turnId?: string | null) => {
      if (targetThreadId === thread?.thread_id) {
        await cancelTurn();
      } else {
        await client.call(
          'turn.cancel',
          turnId ? { thread_id: targetThreadId, turn_id: turnId } : { thread_id: targetThreadId },
        );
      }
      void refreshRecentThreads();
      void refreshBackgroundCount();
      toast(t('thread.stopAgentDone'), { tone: 'info' });
    },
    [cancelTurn, client, refreshBackgroundCount, refreshRecentThreads, t, thread?.thread_id, toast],
  );

  const stopSubagentRun = useCallback(
    async (runId: string) => {
      await client.call('subagent.cancel', { run_id: runId });
      setTasksRefreshToken((n) => n + 1);
      void refreshBackgroundCount();
      toast(t('thread.stopAgentDone'), { tone: 'info' });
    },
    [client, refreshBackgroundCount, setTasksRefreshToken, t, toast],
  );

  const openSubagentThread = useCallback(
    async (targetThreadId: string) => {
      if (targetThreadId !== thread?.thread_id) {
        await resumeThread(targetThreadId);
      }
    },
    [resumeThread, thread?.thread_id],
  );

  const refreshRunningAgents = useCallback(() => {
    void refreshRecentThreads();
    void refreshBackgroundCount();
  }, [refreshBackgroundCount, refreshRecentThreads]);

  return {
    runningAgentThreads,
    threadTitlesById,
    stopAgentThread,
    stopSubagentRun,
    openSubagentThread,
    refreshRunningAgents,
  };
}
