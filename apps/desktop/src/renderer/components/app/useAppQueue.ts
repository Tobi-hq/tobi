/**
 * Per-thread queued follow-up messages hook for `App.tsx`.
 *
 * Manages queued drafts, immediate interrupt-and-send, and automatic queue
 * draining when an active turn completes without pending approvals.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch, type SetStateAction } from 'react';
import type { PendingApproval, PendingPlanApproval, PendingQuestion, PendingSecretPrompt, Thread, TurnAttachment, TurnStatus } from '../../../rpc/protocol';
import type { QueuedMessage } from '../composer/QueuedMessagesBar';

export interface UseAppQueueParams {
  thread: Thread | null;
  running: boolean;
  activeTurn: { turn_id: string; status: TurnStatus } | null;
  pendingPlanApproval: PendingPlanApproval | null;
  pendingQuestion?: PendingQuestion | null;
  pendingSecretPrompt?: PendingSecretPrompt | null;
  pendingApprovals: PendingApproval[];
  sendTurn: (raw?: string, attachments?: TurnAttachment[]) => Promise<void>;
  cancelTurn: () => Promise<void>;
  setThreadComposerFocusSeq: Dispatch<SetStateAction<number>>;
}

/** Manage per-thread queued messages and auto-drain on turn completion. */
export function useAppQueue({
  thread,
  running,
  activeTurn,
  pendingPlanApproval,
  pendingQuestion = null,
  pendingSecretPrompt = null,
  pendingApprovals,
  sendTurn,
  cancelTurn,
  setThreadComposerFocusSeq,
}: UseAppQueueParams) {
  const [queuedByThread, setQueuedByThread] = useState<Record<string, QueuedMessage[]>>({});
  const queuedByThreadRef = useRef<Record<string, QueuedMessage[]>>(queuedByThread);
  queuedByThreadRef.current = queuedByThread;

  const [pendingComposerDraft, setPendingComposerDraft] = useState<{
    nonce: number;
    text: string;
    attachments?: TurnAttachment[];
  } | null>(null);

  const queueSeqRef = useRef(0);
  const prevRunStateRef = useRef<{ threadId: string | null; running: boolean }>({
    threadId: null,
    running: false,
  });
  const lastDrainedTurnRef = useRef<string | null>(null);
  const pendingImmediateSendRef = useRef<{ threadId: string; msg: QueuedMessage } | null>(null);

  const activeQueuedMessages = useMemo(
    () => (thread ? (queuedByThread[thread.thread_id] ?? []) : []),
    [queuedByThread, thread],
  );

  const enqueueMessage = useCallback(
    (text: string, attachments?: TurnAttachment[]) => {
      const tid = thread?.thread_id;
      if (!tid) return;
      const cleanText = text.trim();
      const hasAtts = Boolean(attachments && attachments.length > 0);
      if (!cleanText && !hasAtts) return;
      const item: QueuedMessage = {
        id: `q-${Date.now()}-${++queueSeqRef.current}`,
        text: cleanText,
        ...(hasAtts ? { attachments } : {}),
        createdAt: Date.now(),
      };
      setQueuedByThread((prev) => ({
        ...prev,
        [tid]: [...(prev[tid] ?? []), item],
      }));
    },
    [thread?.thread_id],
  );

  const removeQueuedMessage = useCallback(
    (id: string) => {
      const tid = thread?.thread_id;
      if (!tid) return;
      setQueuedByThread((prev) => {
        const list = prev[tid];
        if (!list) return prev;
        const nextList = list.filter((m) => m.id !== id);
        if (nextList.length === list.length) return prev;
        if (nextList.length === 0) {
          const copy = { ...prev };
          delete copy[tid];
          return copy;
        }
        return { ...prev, [tid]: nextList };
      });
    },
    [thread?.thread_id],
  );

  const editQueuedMessage = useCallback(
    (id: string) => {
      const tid = thread?.thread_id;
      if (!tid) return;
      const list = queuedByThreadRef.current[tid] ?? [];
      const target = list.find((m) => m.id === id);
      if (!target) return;
      removeQueuedMessage(id);
      setPendingComposerDraft((prev) => ({
        nonce: (prev?.nonce ?? 0) + 1,
        text: target.text,
        attachments: target.attachments,
      }));
      setThreadComposerFocusSeq((n) => n + 1);
    },
    [removeQueuedMessage, setThreadComposerFocusSeq, thread?.thread_id],
  );

  const recallLastQueuedMessage = useCallback(() => {
    const tid = thread?.thread_id;
    if (!tid) return;
    const list = queuedByThreadRef.current[tid] ?? [];
    const last = list[list.length - 1];
    if (!last) return;
    editQueuedMessage(last.id);
  }, [editQueuedMessage, thread?.thread_id]);

  const sendQueuedMessageNow = useCallback(
    (id: string) => {
      const tid = thread?.thread_id;
      if (!tid) return;
      const list = queuedByThreadRef.current[tid] ?? [];
      const target = list.find((m) => m.id === id);
      if (!target) return;
      removeQueuedMessage(id);
      if (!running) {
        void sendTurn(target.text, target.attachments);
        return;
      }
      pendingImmediateSendRef.current = { threadId: tid, msg: target };
      void cancelTurn();
    },
    [cancelTurn, removeQueuedMessage, running, sendTurn, thread?.thread_id],
  );

  useEffect(() => {
    const tid = thread?.thread_id ?? null;
    const prev = prevRunStateRef.current;
    prevRunStateRef.current = { threadId: tid, running };

    if (!tid || prev.threadId !== tid || !prev.running || running) return;

    const imm = pendingImmediateSendRef.current;
    if (imm && imm.threadId === tid) {
      pendingImmediateSendRef.current = null;
      void sendTurn(imm.msg.text, imm.msg.attachments);
      return;
    }

    if (
      activeTurn?.status !== 'completed' ||
      pendingPlanApproval ||
      pendingQuestion ||
      pendingSecretPrompt ||
      pendingApprovals.length > 0
    ) {
      return;
    }

    const drainKey = `${tid}:${activeTurn?.turn_id ?? ''}`;
    if (lastDrainedTurnRef.current === drainKey) return;

    const list = queuedByThreadRef.current[tid];
    if (!list || list.length === 0) return;
    const first = list[0];
    lastDrainedTurnRef.current = drainKey;
    setQueuedByThread((curr) => {
      const currList = curr[tid];
      if (!currList || currList[0]?.id !== first.id) return curr;
      const remaining = currList.slice(1);
      if (remaining.length === 0) {
        const copy = { ...curr };
        delete copy[tid];
        return copy;
      }
      return { ...curr, [tid]: remaining };
    });
    void sendTurn(first.text, first.attachments);
  }, [
    activeTurn?.status,
    activeTurn?.turn_id,
    pendingApprovals.length,
    pendingPlanApproval,
    pendingQuestion,
    pendingSecretPrompt,
    running,
    sendTurn,
    thread?.thread_id,
  ]);

  const applyComposerDraft = useCallback(
    (text: string) => {
      setPendingComposerDraft((prev) => ({
        nonce: (prev?.nonce ?? 0) + 1,
        text,
      }));
      setThreadComposerFocusSeq((n) => n + 1);
    },
    [setThreadComposerFocusSeq],
  );

  return {
    activeQueuedMessages,
    pendingComposerDraft,
    applyComposerDraft,
    enqueueMessage,
    removeQueuedMessage,
    editQueuedMessage,
    recallLastQueuedMessage,
    sendQueuedMessageNow,
  };
}
