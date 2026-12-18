/**
 * Thread lifecycle actions for `App.tsx`: undo/rollback, rename, fork,
 * pin/unread, archive/restore, and permanent deletion.
 */
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { Thread, ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { useFeedback } from '../ui';
import {
  ARCHIVED_THREADS_KEY,
  DELETED_THREADS_KEY,
  PINNED_PROJECTS_KEY,
  PINNED_THREADS_KEY,
  UNREAD_THREADS_KEY,
  normalizeWorkspaceKey,
  persistStringList,
} from './storage';
import { useUndoTurnModal } from './useUndoTurnModal';

export interface UseAppThreadActionsParams {
  client: TobiRpcClient;
  activeThreadIdRef: MutableRefObject<string | null>;
  thread: Thread | null;
  setThread: Dispatch<SetStateAction<Thread | null>>;
  setPrompt: Dispatch<SetStateAction<string>>;
  openThread: (threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  refreshRecentThreads: () => Promise<void>;
  setDiffRefresh: Dispatch<SetStateAction<number>>;
  setThreadComposerFocusSeq: Dispatch<SetStateAction<number>>;
  setRecentThreads: Dispatch<SetStateAction<ThreadSummary[]>>;
  setPinnedThreads: Dispatch<SetStateAction<string[]>>;
  setPinnedProjects: Dispatch<SetStateAction<string[]>>;
  setUnreadThreads: Dispatch<SetStateAction<string[]>>;
  setArchivedThreads: Dispatch<SetStateAction<string[]>>;
  setDeletedThreads: Dispatch<SetStateAction<string[]>>;
}

/** Manage undo/rollback modal state and sidebar thread organization actions. */
export function useAppThreadActions({
  client,
  activeThreadIdRef,
  thread,
  setThread,
  setPrompt,
  openThread,
  goNewConversation,
  refreshRecentThreads,
  setDiffRefresh,
  setThreadComposerFocusSeq,
  setRecentThreads,
  setPinnedThreads,
  setPinnedProjects,
  setUnreadThreads,
  setArchivedThreads,
  setDeletedThreads,
}: UseAppThreadActionsParams) {
  const { t } = useI18n();
  const { toast, notify, startToastProgress, completeToastProgress, failToastProgress } = useFeedback();

  const undo = useUndoTurnModal({
    client,
    thread,
    setPrompt,
    refreshRecentThreads,
    setDiffRefresh,
    setThreadComposerFocusSeq,
  });

  const renameThreadById = useCallback(
    async (threadId: string, nextTitle: string) => {
      let previousTitle: string | null = null;
      setRecentThreads((prev) =>
        prev.map((item) => {
          if (item.thread_id !== threadId) return item;
          previousTitle = item.title;
          return { ...item, title: nextTitle };
        }),
      );
      setThread((prev) => {
        if (!prev || prev.thread_id !== threadId) return prev;
        if (previousTitle === null) previousTitle = prev.title ?? null;
        return { ...prev, title: nextTitle };
      });
      try {
        await client.call('thread.rename', { thread_id: threadId, title: nextTitle });
        toast(t('common.saved'));
        void refreshRecentThreads();
      } catch (e) {
        setRecentThreads((prev) =>
          prev.map((item) => (item.thread_id === threadId ? { ...item, title: previousTitle } : item)),
        );
        setThread((prev) =>
          prev && prev.thread_id === threadId ? { ...prev, title: previousTitle ?? undefined } : prev,
        );
        const msg = e instanceof Error ? e.message : String(e);
        notify({
          id: `rename:${threadId}`,
          title: t('common.couldNotSave'),
          body: msg,
          tone: 'error',
          status: 'error',
          requiresDecision: true,
          actions: [
            { label: t('common.retry'), primary: true, onClick: () => void renameThreadById(threadId, nextTitle) },
          ],
        });
      }
    },
    [client, notify, refreshRecentThreads, setRecentThreads, setThread, t, toast],
  );

  const forkThreadById = useCallback(
    async (threadId: string, mode: 'current' | 'worktree', fromTurnId?: string) => {
      const progId =
        mode === 'worktree'
          ? startToastProgress({
              title: t('thread.forkWorktree'),
              icon: 'account_tree',
              escalateOnLeave: true,
              onLeaveEscalate: { detail: t('stream.forkWorktreeDesc') },
            })
          : null;
      try {
        const res = await client.call('thread.fork', {
          thread_id: threadId,
          from_turn_id: fromTurnId || undefined,
          worktree: mode === 'worktree' || undefined,
        });
        await refreshRecentThreads();
        await openThread(res.thread_id, 0);
        if (progId) {
          completeToastProgress(progId, {
            title: t('thread.forkWorktree'),
            action: { label: t('common.open'), onClick: () => void openThread(res.thread_id, 0) },
          });
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        if (progId) {
          failToastProgress(progId, {
            title: t('thread.forkWorktree'),
            detail: msg,
            onRetry: () => void forkThreadById(threadId, mode, fromTurnId),
          });
        } else {
          notify({
            id: `fork:${threadId}`,
            title: 'thread.fork failed',
            body: msg,
            tone: 'error',
            status: 'error',
            actions: [
              { label: t('common.retry'), primary: true, onClick: () => void forkThreadById(threadId, mode, fromTurnId) },
            ],
          });
        }
      }
    },
    [client, completeToastProgress, failToastProgress, notify, openThread, refreshRecentThreads, startToastProgress, t],
  );

  const togglePinThread = useCallback(
    (threadId: string) => {
      setPinnedThreads((prev) => {
        const next = prev.includes(threadId) ? prev.filter((id) => id !== threadId) : [threadId, ...prev];
        persistStringList(PINNED_THREADS_KEY, next);
        return next;
      });
    },
    [setPinnedThreads],
  );

  const togglePinProject = useCallback(
    (workspaceRoot: string) => {
      const key = normalizeWorkspaceKey(workspaceRoot);
      setPinnedProjects((prev) => {
        const exists = prev.some((p) => normalizeWorkspaceKey(p) === key);
        const next = exists
          ? prev.filter((p) => normalizeWorkspaceKey(p) !== key)
          : [workspaceRoot, ...prev];
        persistStringList(PINNED_PROJECTS_KEY, next);
        return next;
      });
    },
    [setPinnedProjects],
  );

  const toggleUnreadThread = useCallback(
    (threadId: string) => {
      setUnreadThreads((prev) => {
        const next = prev.includes(threadId) ? prev.filter((id) => id !== threadId) : [...prev, threadId];
        persistStringList(UNREAD_THREADS_KEY, next);
        return next;
      });
    },
    [setUnreadThreads],
  );

  const archiveThread = useCallback(
    (threadId: string, opts?: { silent?: boolean }) => {
      setArchivedThreads((prev) => {
        if (prev.includes(threadId)) return prev;
        const next = [threadId, ...prev];
        persistStringList(ARCHIVED_THREADS_KEY, next);
        return next;
      });
      if (activeThreadIdRef.current === threadId) goNewConversation(false);
      if (!opts?.silent) {
        toast(t('archived.archivedToast'), {
          kind: 'action',
          tone: 'success',
          action: {
            label: t('common.undo'),
            afterLabel: t('archived.restoredToast'),
            onClick: () => {
              setArchivedThreads((prev) => {
                if (!prev.includes(threadId)) return prev;
                const next = prev.filter((id) => id !== threadId);
                persistStringList(ARCHIVED_THREADS_KEY, next);
                return next;
              });
            },
          },
        });
      }
    },
    [activeThreadIdRef, goNewConversation, setArchivedThreads, t, toast],
  );

  const unarchiveThread = useCallback(
    (threadId: string, opts?: { silent?: boolean }) => {
      setArchivedThreads((prev) => {
        if (!prev.includes(threadId)) return prev;
        const next = prev.filter((id) => id !== threadId);
        persistStringList(ARCHIVED_THREADS_KEY, next);
        return next;
      });
      if (!opts?.silent) {
        toast(t('archived.restoredToast'), {
          kind: 'action',
          tone: 'success',
          action: {
            label: t('common.undo'),
            afterLabel: t('archived.archivedToast'),
            onClick: () => archiveThread(threadId, { silent: true }),
          },
        });
      }
    },
    [archiveThread, setArchivedThreads, t, toast],
  );

  const unarchiveAllThreads = useCallback(() => {
    setArchivedThreads((prev) => {
      if (prev.length === 0) return prev;
      persistStringList(ARCHIVED_THREADS_KEY, []);
      return [];
    });
  }, [setArchivedThreads]);

  const deleteAllArchivedThreads = useCallback(
    (threadIds: string[]) => {
      if (threadIds.length === 0) return;
      const targetSet = new Set(threadIds);
      setDeletedThreads((prev) => {
        const merged = [...prev];
        for (const id of threadIds) {
          if (!merged.includes(id)) merged.push(id);
        }
        persistStringList(DELETED_THREADS_KEY, merged);
        return merged;
      });
      setArchivedThreads((prev) => {
        const next = prev.filter((id) => !targetSet.has(id));
        persistStringList(ARCHIVED_THREADS_KEY, next);
        return next;
      });
      setPinnedThreads((prev) => {
        const next = prev.filter((id) => !targetSet.has(id));
        if (next.length !== prev.length) persistStringList(PINNED_THREADS_KEY, next);
        return next;
      });
      if (activeThreadIdRef.current && targetSet.has(activeThreadIdRef.current)) {
        goNewConversation(false);
      }
      for (const id of threadIds) {
        void client.call('thread.delete', { thread_id: id }).catch(() => undefined);
      }
    },
    [
      activeThreadIdRef,
      client,
      goNewConversation,
      setArchivedThreads,
      setDeletedThreads,
      setPinnedThreads,
    ],
  );

  const deleteThread = useCallback(
    (threadId: string) => {
      setDeletedThreads((prev) => {
        if (prev.includes(threadId)) return prev;
        const next = [threadId, ...prev];
        persistStringList(DELETED_THREADS_KEY, next);
        return next;
      });
      setArchivedThreads((prev) => {
        if (!prev.includes(threadId)) return prev;
        const next = prev.filter((id) => id !== threadId);
        persistStringList(ARCHIVED_THREADS_KEY, next);
        return next;
      });
      setPinnedThreads((prev) => {
        if (!prev.includes(threadId)) return prev;
        const next = prev.filter((id) => id !== threadId);
        persistStringList(PINNED_THREADS_KEY, next);
        return next;
      });
      if (activeThreadIdRef.current === threadId) goNewConversation(false);
      void client.call('thread.delete', { thread_id: threadId }).catch(() => undefined);
    },
    [
      activeThreadIdRef,
      client,
      goNewConversation,
      setArchivedThreads,
      setDeletedThreads,
      setPinnedThreads,
    ],
  );

  return {
    ...undo,
    renameThreadById,
    forkThreadById,
    togglePinThread,
    togglePinProject,
    toggleUnreadThread,
    archiveThread,
    unarchiveThread,
    unarchiveAllThreads,
    deleteAllArchivedThreads,
    deleteThread,
  };
}
