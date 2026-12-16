/**
 * Turn rollback preview & confirmation modal state hook for `App.tsx`.
 */
import { useCallback, useState, type Dispatch, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { Thread, TurnRollbackPreviewResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { useFeedback } from '../ui';

export interface UndoModalState {
  open: boolean;
  targetTurnId: string;
  loading: boolean;
  busy: boolean;
  preview: TurnRollbackPreviewResult | null;
  error: string | null;
}

export interface UseUndoTurnModalParams {
  client: TobiRpcClient;
  thread: Thread | null;
  setPrompt: Dispatch<SetStateAction<string>>;
  refreshRecentThreads: () => Promise<void>;
  setDiffRefresh: Dispatch<SetStateAction<number>>;
  setThreadComposerFocusSeq: Dispatch<SetStateAction<number>>;
}

/** Manage `turn.rollback_preview` loading and `turn.rollback` confirmation. */
export function useUndoTurnModal({
  client,
  thread,
  setPrompt,
  refreshRecentThreads,
  setDiffRefresh,
  setThreadComposerFocusSeq,
}: UseUndoTurnModalParams) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [undoModal, setUndoModal] = useState<UndoModalState>({
    open: false,
    targetTurnId: '',
    loading: false,
    busy: false,
    preview: null,
    error: null,
  });

  const requestUndo = useCallback(
    async (turnId: string) => {
      if (!thread || !turnId) return;
      setUndoModal({
        open: true,
        targetTurnId: turnId,
        loading: true,
        busy: false,
        preview: null,
        error: null,
      });
      try {
        const preview = await client.call('turn.rollback_preview', {
          thread_id: thread.thread_id,
          target_turn_id: turnId,
        });
        setUndoModal((prev) =>
          prev.targetTurnId === turnId ? { ...prev, loading: false, preview } : prev,
        );
      } catch (e) {
        setUndoModal((prev) =>
          prev.targetTurnId === turnId
            ? { ...prev, loading: false, error: e instanceof Error ? e.message : String(e) }
            : prev,
        );
      }
    },
    [client, thread],
  );

  const cancelUndo = useCallback(() => {
    setUndoModal((prev) => (prev.busy ? prev : { ...prev, open: false }));
  }, []);

  const confirmUndo = useCallback(
    async (restoreWorkspace: boolean) => {
      if (!thread || !undoModal.targetTurnId) return;
      const targetTurnId = undoModal.targetTurnId;
      setUndoModal((prev) => ({ ...prev, busy: true, error: null }));
      try {
        const res = await client.call('turn.rollback', {
          thread_id: thread.thread_id,
          target_turn_id: targetTurnId,
          restore_workspace: restoreWorkspace,
        });
        setUndoModal({
          open: false,
          targetTurnId: '',
          loading: false,
          busy: false,
          preview: null,
          error: null,
        });
        const restored =
          (typeof res.restored_prompt === 'string' ? res.restored_prompt : undefined) ??
          undoModal.preview?.prompt ??
          '';
        if (restored) setPrompt(restored);
        setDiffRefresh((n) => n + 1);
        setThreadComposerFocusSeq((n) => n + 1);
        void refreshRecentThreads();
        toast(t('undo.completed'), { tone: 'success' });
      } catch (e) {
        setUndoModal((prev) => ({
          ...prev,
          busy: false,
          error: e instanceof Error ? e.message : String(e),
        }));
      }
    },
    [
      client,
      refreshRecentThreads,
      setDiffRefresh,
      setPrompt,
      setThreadComposerFocusSeq,
      t,
      thread,
      toast,
      undoModal.preview?.prompt,
      undoModal.targetTurnId,
    ],
  );

  return { undoModal, requestUndo, cancelUndo, confirmUndo };
}
