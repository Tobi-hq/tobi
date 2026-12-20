/**
 * Isolated scrollable stream viewport for `ThreadView`.
 *
 * Subscribes solely to `StreamStore` `rows` (or falls back to an explicit
 * `rows` prop) so `ThreadView` header and `Composer` never re-render on
 * streaming token updates.
 */
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ActivityEvent,
  PendingPlanApproval,
  PluginUiViewDescriptor,
  SlotConflict,
  WidgetPayload,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import type { StreamRow, StreamStore } from '../../state/stream';
import type { PlanDocument } from '../inspector/FilesPanes';
import { PlanReviewCard } from '../stream/PlanReviewCard';
import type { TurnReviewRequest } from '../stream/TurnFilesModifiedCard';
import { StreamView } from '../StreamView';
import {
  Icon,
  IconButton,
  InPageFindBar,
  ScrollArea,
  buildChatLandmarks,
  resolveActiveLandmarkId,
  useStreamInPageSearch,
} from '../ui';
import { useHistoryWindow } from './useHistoryWindow';

const EMPTY_ROWS: StreamRow[] = [];

function useOptionalStreamRows(streamStore?: StreamStore, rowsProp?: StreamRow[]): StreamRow[] {
  const noopSubscribe = useCallback(() => () => {}, []);
  const fallbackSnapshot = useCallback(() => rowsProp ?? EMPTY_ROWS, [rowsProp]);
  return useSyncExternalStore(
    streamStore ? streamStore.subscribeRows : noopSubscribe,
    streamStore ? streamStore.getRows : fallbackSnapshot,
    streamStore ? streamStore.getRows : fallbackSnapshot,
  );
}

export interface ThreadStreamPaneProps {
  streamStore?: StreamStore;
  rows?: StreamRow[];
  client: TobiRpcClient;
  threadId: string;
  title: string;
  running: boolean;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  activity?: ActivityEvent | null;
  pendingPlanApproval: PendingPlanApproval | null;
  banner?: string | null;
  onDismissBanner?: () => void;
  onPin: (segmentId: string, pinned: boolean) => void | Promise<void>;
  onOpenTelemetry: () => void;
  onFork: (mode: 'current' | 'worktree', fromTurnId?: string) => void;
  onRetry?: (promptText: string) => void;
  onQuoteText?: (quotedText: string) => void;
  onSideQuestion?: (quotedText: string) => void;
  onViewChanges?: () => void;
  onReviewTurn?: (req: TurnReviewRequest) => void;
  onDismissCommandOutput?: (id: string) => void;
  onRunCommand?: (rawCmd: string) => void;
  onRequestUndo?: (turnId: string) => void;
  onOpenPlanDoc?: (doc: PlanDocument) => void;
  onOpenFile?: (relPath: string) => void;
  onOpenWidget?: (widget: WidgetPayload) => void;
  onSendWidgetPrompt?: (text: string) => void;
  onViewPlanInSidebar?: () => void;
}

/** Scrollable stream container isolated from `ThreadView` header and composer. */
export const ThreadStreamPane = memo(function ThreadStreamPane({
  streamStore,
  rows: rowsProp,
  client,
  threadId,
  title,
  running,
  slotEntries,
  slotConflicts,
  activity,
  pendingPlanApproval,
  banner,
  onDismissBanner,
  onPin,
  onOpenTelemetry,
  onFork,
  onRetry,
  onQuoteText,
  onSideQuestion,
  onViewChanges,
  onReviewTurn,
  onDismissCommandOutput,
  onRunCommand,
  onRequestUndo,
  onOpenPlanDoc,
  onOpenFile,
  onOpenWidget,
  onSendWidgetPrompt,
  onViewPlanInSidebar,
}: ThreadStreamPaneProps) {
  const { t } = useI18n();
  const rows = useOptionalStreamRows(streamStore, rowsProp);

  const scroller = useRef<HTMLDivElement>(null);
  const streamContentRef = useRef<HTMLDivElement>(null);
  const nearBottomRef = useRef(true);
  const lastScrollTopRef = useRef(0);
  const [isScrolledUp, setIsScrolledUp] = useState(false);
  const [highlightedBlockId, setHighlightedBlockId] = useState<string | null>(null);
  const [activeLandmarkId, setActiveLandmarkId] = useState<string | null>(null);
  const highlightTimerRef = useRef<number | null>(null);

  const history = useHistoryWindow({
    rows,
    threadId,
    scrollerRef: scroller,
    nearBottomRef,
  });

  const searchTagLabels = useMemo(
    () => ({
      tableHeader: t('scroll.tagTableHeader'),
      tableCell: t('scroll.tagTableCell'),
      codeBlock: t('scroll.tagCodeBlock'),
      heading: t('scroll.tagHeading'),
      toolOutput: t('scroll.tagToolOutput'),
      diff: t('scroll.tagDiff'),
    }),
    [t],
  );

  const findSearch = useStreamInPageSearch({
    rows,
    scrollerRef: scroller,
    tagLabels: searchTagLabels,
    visibleStartRowIdx: history.windowStartRowIdx,
    onEnsureRowVisible: history.ensureRowVisible,
  });

  const promptCount = useMemo(() => {
    let count = 0;
    for (let i = 0; i < history.visibleRows.length; i += 1) {
      if (history.visibleRows[i].type === 'prompt') count += 1;
    }
    return count;
  }, [history.visibleRows]);

  const lastLandmarksRef = useRef<ReturnType<typeof buildChatLandmarks>>([]);
  const lastLandmarksKeyRef = useRef('');
  const lastLandmarksTRef = useRef(t);

  // Skip costly O(N) excerpt/regex rebuilding on every token delta while streaming.
  const landmarks = useMemo(() => {
    const key = `${threadId}:${promptCount}`;
    if (running && lastLandmarksKeyRef.current === key && lastLandmarksTRef.current === t) {
      return lastLandmarksRef.current;
    }
    const built = buildChatLandmarks(history.visibleRows, scroller.current, {
      formatTableRows: (count) => t('scroll.tagTableRows', { count }),
      codeBlockTag: t('scroll.tagCodeBlock'),
      diffTag: t('scroll.tagDiff'),
      attachmentOnlyLabel: t('timeline.attachmentOnly'),
    });
    lastLandmarksRef.current = built;
    lastLandmarksKeyRef.current = key;
    lastLandmarksTRef.current = t;
    return built;
  }, [history.visibleRows, promptCount, running, t, threadId]);

  useEffect(() => {
    setActiveLandmarkId((prev) => {
      const next = resolveActiveLandmarkId(landmarks, scroller.current);
      return prev === next ? prev : next;
    });
  }, [landmarks, threadId]);

  const lastCommandOutputIdRef = useRef<string | null>(null);

  useEffect(() => {
    nearBottomRef.current = true;
    setIsScrolledUp(false);
    lastCommandOutputIdRef.current = null;
  }, [threadId]);

  const streamTick = useMemo(() => {
    const last = rows[rows.length - 1];
    if (!last) return '0';
    if (last.type === 'assistant') {
      return `${rows.length}:${(last.item.text ?? '').length}:${(last.item.reasoning ?? '').length}`;
    }
    if (last.type === 'tool_call') {
      return `${rows.length}:${last.item.stdout?.length ?? 0}:${last.item.stderr?.length ?? 0}`;
    }
    return `${rows.length}`;
  }, [rows]);

  const scrollToLatest = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    nearBottomRef.current = true;
    setIsScrolledUp(false);
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  }, []);

  useLayoutEffect(() => {
    const last = rows[rows.length - 1];
    if (last?.type !== 'prompt' || last.optimistic !== true) return;
    const el = scroller.current;
    nearBottomRef.current = true;
    setIsScrolledUp(false);
    if (el) {
      el.scrollTop = el.scrollHeight;
      lastScrollTopRef.current = el.scrollTop;
    }
  }, [rows]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const last = rows[rows.length - 1];
    if (last?.type === 'command_output' && last.id !== lastCommandOutputIdRef.current) {
      lastCommandOutputIdRef.current = last.id;
      nearBottomRef.current = true;
      setIsScrolledUp(false);
    }
    if (!nearBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
    lastScrollTopRef.current = el.scrollTop;
  }, [rows, streamTick, running, threadId, pendingPlanApproval?.approval_id]);

  useEffect(() => {
    const content = streamContentRef.current;
    const el = scroller.current;
    if (!content || !el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => {
      if (nearBottomRef.current) {
        el.scrollTop = el.scrollHeight;
        lastScrollTopRef.current = el.scrollTop;
      }
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [threadId]);

  // Immediately disengage bottom-pinning on any upward wheel/trackpad gesture so
  // fast token streaming (100+ tok/s) or ResizeObserver never yanks the user back down.
  useEffect(() => {
    const el = scroller.current;
    if (!el) return undefined;
    const onWheel = (e: WheelEvent) => {
      if (e.deltaY < 0 && el.scrollHeight > el.clientHeight + 8) {
        nearBottomRef.current = false;
        setIsScrolledUp((prev) => (prev ? prev : true));
      }
    };
    el.addEventListener('wheel', onWheel, { passive: true });
    return () => el.removeEventListener('wheel', onWheel);
  }, [threadId]);

  const landmarksRef = useRef(landmarks);
  landmarksRef.current = landmarks;
  const historyRef = useRef(history);
  historyRef.current = history;
  const scrollRafRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (scrollRafRef.current !== null) {
        window.cancelAnimationFrame(scrollRafRef.current);
        scrollRafRef.current = null;
      }
    };
  }, []);

  const handleScroll = useCallback(() => {
    const elNow = scroller.current;
    if (elNow) {
      const topNow = elNow.scrollTop;
      const distNow = elNow.scrollHeight - topNow - elNow.clientHeight;
      if (topNow < lastScrollTopRef.current - 2) {
        // User scrolled upward (scrollbar drag / touch / wheel) — disengage synchronously
        // before RAF so ResizeObserver & token deltas cannot snap back to bottom.
        nearBottomRef.current = false;
      } else if (distNow < 24) {
        nearBottomRef.current = true;
      }
      lastScrollTopRef.current = topNow;
    }
    if (scrollRafRef.current !== null) return;
    scrollRafRef.current = window.requestAnimationFrame(() => {
      scrollRafRef.current = null;
      const el = scroller.current;
      if (!el) return;
      const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
      const nearBottom = nearBottomRef.current && dist < 24;
      nearBottomRef.current = nearBottom;
      const nextScrolledUp = !nearBottom && el.scrollHeight > el.clientHeight + 48;
      setIsScrolledUp((prev) => (prev === nextScrolledUp ? prev : nextScrolledUp));
      const nextLm = resolveActiveLandmarkId(landmarksRef.current, el);
      setActiveLandmarkId((prev) => (prev === nextLm ? prev : nextLm));
      historyRef.current.maybeAutoLoadOnScroll(el);
    });
  }, []);

  const handleSelectLandmark = useCallback((blockId: string) => {
    nearBottomRef.current = false;
    setHighlightedBlockId(blockId);
    if (highlightTimerRef.current !== null) {
      window.clearTimeout(highlightTimerRef.current);
    }
    highlightTimerRef.current = window.setTimeout(() => {
      highlightTimerRef.current = null;
      setHighlightedBlockId(null);
    }, 1400);
  }, []);

  useEffect(() => {
    setHighlightedBlockId(null);
    return () => {
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
        highlightTimerRef.current = null;
      }
    };
  }, [threadId]);

  return (
    <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
      {banner && (
        <div
          role="status"
          aria-live="polite"
          className="pointer-events-none absolute left-1/2 top-3 z-30 w-max max-w-[min(560px,calc(100%-32px))] -translate-x-1/2"
        >
          <div className="pointer-events-auto flex items-center gap-gutter-xs rounded-xl border border-hairline bg-surface-container-lowest/95 px-3 py-1 shadow-popover backdrop-blur">
            <Icon name="info" size={14} className="shrink-0 text-on-surface-variant" />
            <span className="min-w-0 flex-1 select-text font-body text-body-sm text-on-surface selectable">
              {banner}
            </span>
            {onDismissBanner && (
              <IconButton icon="close" label={t('common.dismiss')} onClick={onDismissBanner} size={14} />
            )}
          </div>
        </div>
      )}

      <InPageFindBar
        open={findSearch.isOpen}
        query={findSearch.query}
        onChangeQuery={findSearch.setQuery}
        matchCount={findSearch.matches.length}
        activeIndex={findSearch.activeIndex}
        onNext={findSearch.nextMatch}
        onPrev={findSearch.prevMatch}
        onClose={findSearch.close}
        placeholder={t('scroll.findPlaceholder')}
        noMatchesLabel={t('scroll.findNoMatches')}
        prevLabel={t('scroll.findPrev')}
        nextLabel={t('scroll.findNext')}
        closeLabel={t('common.dismiss')}
      />

      <ScrollArea
        axis="y"
        noEndClearance
        viewportRef={scroller}
        onScroll={handleScroll}
        searchMatches={findSearch.matches}
        activeMatchIndex={findSearch.activeIndex}
        onSelectMatch={(idx) => findSearch.setActiveIndex(idx)}
        landmarks={landmarks}
        activeLandmarkId={activeLandmarkId}
        onSelectLandmark={handleSelectLandmark}
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="min-h-0 flex-1"
      >
        <div ref={streamContentRef} className="min-w-0 w-full">
          {history.hasEarlier && (
            <div aria-hidden="true" data-history-sentinel className="h-1 w-full" />
          )}
          <StreamView
            rows={history.visibleRows}
            scrollerRef={scroller}
            client={client}
            threadId={threadId}
            threadTitle={title}
            running={running}
            slotEntries={slotEntries}
            slotConflicts={slotConflicts}
            activity={activity}
            onPin={onPin}
            onOpenTelemetry={onOpenTelemetry}
            onFork={onFork}
            onRetry={onRetry}
            onQuoteText={onQuoteText}
            onSideQuestion={onSideQuestion}
            onViewChanges={onViewChanges}
            onReviewTurn={onReviewTurn}
            onDismissCommandOutput={onDismissCommandOutput}
            onRunCommand={onRunCommand}
            onRequestUndo={onRequestUndo}
            onOpenPlanDoc={onOpenPlanDoc}
            onOpenFile={onOpenFile}
            onOpenWidget={onOpenWidget}
            onSendWidgetPrompt={onSendWidgetPrompt}
            highlightedBlockId={highlightedBlockId}
          />
          {pendingPlanApproval && (
            <div className="mx-auto w-full max-w-[1200px] px-6 pb-6 lg:px-8">
              <PlanReviewCard
                key={pendingPlanApproval.approval_id}
                approval={pendingPlanApproval}
                client={client}
                threadId={threadId}
                onOpenPlanDoc={onViewPlanInSidebar}
              />
            </div>
          )}
        </div>
      </ScrollArea>

      {isScrolledUp && (
        <div className="pointer-events-none absolute bottom-3 left-1/2 z-20 -translate-x-1/2">
          <button
            type="button"
            onClick={scrollToLatest}
            className="tobi-pill-in app-no-drag pointer-events-auto inline-flex items-center gap-1 rounded-full border border-hairline bg-surface-container-lowest/95 px-3 py-1 font-label text-label-sm text-on-surface shadow-popover backdrop-blur transition-colors hover:bg-surface-container"
          >
            <Icon name="arrow_downward" size={14} />
            <span>{t('stream.jumpToLatest')}</span>
          </button>
        </div>
      )}
    </div>
  );
});
