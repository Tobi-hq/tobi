/**
 * Split-pane layout state, drag-resize controller, and pane focus/close helpers
 * for multi-conversation split view in Tobi Desktop.
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type PointerEvent as ReactPointerEvent,
  type SetStateAction,
} from 'react';
import type { PendingApproval, Thread } from '../../../rpc/protocol';
import type { NavView } from '../LeftRail';

export const TOBI_THREAD_DRAG_MIME = 'application/x-tobi-thread';

export type SplitDirection = 'horizontal' | 'vertical';
export type FocusedPane = 'primary' | 'secondary';

export interface SecondarySplitPane {
  paneId: string;
  threadId: string | null;
  workspaceRoot?: string;
}

export interface UseSplitPanesParams {
  primaryThreadId: string | null;
  setView: Dispatch<SetStateAction<NavView>>;
  openPrimaryThread: (threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  onSecondaryThreadIdSync?: (threadId: string | null) => void;
}

let splitPaneSeq = 1;
function nextPaneId(): string {
  splitPaneSeq += 1;
  return `split-pane-${splitPaneSeq}`;
}

function clampRatio(r: number): number {
  return Math.min(0.75, Math.max(0.25, Math.round(r * 1000) / 1000));
}

/** Own split-pane configuration, focus, drag-resize state, and visible-thread set. */
export function useSplitPanes({
  primaryThreadId,
  setView,
  openPrimaryThread,
  goNewConversation,
  onSecondaryThreadIdSync,
}: UseSplitPanesParams) {
  const [direction, setDirection] = useState<SplitDirection>('horizontal');
  const [secondaryPane, setSecondaryPane] = useState<SecondarySplitPane | null>(null);
  const [focusedPane, setFocusedPane] = useState<FocusedPane>('primary');
  const [splitRatio, setSplitRatio] = useState(0.5);
  const [resizing, setResizing] = useState(false);
  const [secondaryThread, setSecondaryThread] = useState<Thread | null>(null);
  const [secondaryPendingApproval, setSecondaryPendingApproval] = useState<PendingApproval | null>(null);
  const [secondaryComposerFocusSeq, setSecondaryComposerFocusSeq] = useState(0);

  const containerRef = useRef<HTMLDivElement>(null);
  const draggingRef = useRef<{ dir: SplitDirection } | null>(null);

  // Synchronously maintain the set of threads currently visible in any pane
  // so `useAppEffects` and `detachCurrentThread` never treat visible split
  // threads as background or closed.
  const visibleThreadIdsRef = useRef<Set<string>>(new Set());
  const nextVisible = new Set<string>();
  if (primaryThreadId) nextVisible.add(primaryThreadId);
  if (secondaryPane?.threadId) nextVisible.add(secondaryPane.threadId);
  visibleThreadIdsRef.current = nextVisible;

  const isThreadOpenElsewhere = useCallback(
    (tid: string, exclude: FocusedPane): boolean => {
      if (!tid) return false;
      if (exclude === 'primary') return secondaryPane?.threadId === tid;
      return primaryThreadId === tid;
    },
    [primaryThreadId, secondaryPane?.threadId],
  );

  const splitRight = useCallback(
    (workspaceRoot?: string) => {
      setDirection('horizontal');
      setView('conversation');
      setSecondaryPane((prev) =>
        prev ?? { paneId: nextPaneId(), threadId: null, workspaceRoot },
      );
      setFocusedPane('secondary');
      setSecondaryComposerFocusSeq((n) => n + 1);
    },
    [setView],
  );

  const splitDown = useCallback(
    (workspaceRoot?: string) => {
      setDirection('vertical');
      setView('conversation');
      setSecondaryPane((prev) =>
        prev ?? { paneId: nextPaneId(), threadId: null, workspaceRoot },
      );
      setFocusedPane('secondary');
      setSecondaryComposerFocusSeq((n) => n + 1);
    },
    [setView],
  );

  const openInSplit = useCallback(
    (threadId: string, dir: SplitDirection) => {
      onSecondaryThreadIdSync?.(threadId);
      setDirection(dir);
      setView('conversation');
      setSecondaryPane({ paneId: nextPaneId(), threadId });
      setFocusedPane('secondary');
      setSecondaryComposerFocusSeq((n) => n + 1);
    },
    [onSecondaryThreadIdSync, setView],
  );

  const openInSplitFirst = useCallback(
    (threadId: string, dir: SplitDirection) => {
      onSecondaryThreadIdSync?.(primaryThreadId);
      setDirection(dir);
      setView('conversation');
      setSecondaryPane({ paneId: nextPaneId(), threadId: primaryThreadId });
      setFocusedPane('primary');
      void openPrimaryThread(threadId, 0, false);
    },
    [onSecondaryThreadIdSync, openPrimaryThread, primaryThreadId, setView],
  );

  const setSecondaryThreadId = useCallback(
    (threadId: string | null, workspaceRoot?: string) => {
      setView('conversation');
      setSecondaryPane((prev) => ({
        paneId: prev?.paneId ?? nextPaneId(),
        threadId,
        workspaceRoot: workspaceRoot ?? prev?.workspaceRoot,
      }));
      if (threadId === null) {
        setSecondaryThread(null);
        setSecondaryPendingApproval(null);
      }
      setFocusedPane('secondary');
      setSecondaryComposerFocusSeq((n) => n + 1);
    },
    [setView],
  );

  const closeSecondaryPane = useCallback(() => {
    setSecondaryPane(null);
    setSecondaryThread(null);
    setSecondaryPendingApproval(null);
    setFocusedPane('primary');
  }, []);

  const closePrimaryPane = useCallback(() => {
    const sec = secondaryPane;
    setSecondaryPane(null);
    setSecondaryThread(null);
    setSecondaryPendingApproval(null);
    setFocusedPane('primary');
    if (sec?.threadId) {
      void openPrimaryThread(sec.threadId, 0, false);
    } else if (sec) {
      goNewConversation(false, sec.workspaceRoot);
    }
  }, [goNewConversation, openPrimaryThread, secondaryPane]);

  const onDividerPointerDown = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      draggingRef.current = { dir: direction };
      setResizing(true);
    },
    [direction],
  );

  const resetRatio = useCallback(() => setSplitRatio(0.5), []);

  useEffect(() => {
    if (!resizing) return undefined;
    const onMove = (e: PointerEvent) => {
      const box = containerRef.current?.getBoundingClientRect();
      const drag = draggingRef.current;
      if (!box || !drag) return;
      if (drag.dir === 'horizontal' && box.width > 0) {
        setSplitRatio(clampRatio((e.clientX - box.left) / box.width));
      } else if (drag.dir === 'vertical' && box.height > 0) {
        setSplitRatio(clampRatio((e.clientY - box.top) / box.height));
      }
    };
    const onUp = () => {
      draggingRef.current = null;
      setResizing(false);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
    };
  }, [resizing]);

  return {
    direction,
    secondaryPane,
    focusedPane,
    setFocusedPane,
    splitRatio,
    resizing,
    containerRef,
    secondaryThread,
    setSecondaryThread,
    secondaryPendingApproval,
    setSecondaryPendingApproval,
    secondaryComposerFocusSeq,
    visibleThreadIdsRef,
    isThreadOpenElsewhere,
    splitRight,
    splitDown,
    openInSplit,
    openInSplitFirst,
    setSecondaryThreadId,
    closeSecondaryPane,
    closePrimaryPane,
    onDividerPointerDown,
    resetRatio,
  };
}
