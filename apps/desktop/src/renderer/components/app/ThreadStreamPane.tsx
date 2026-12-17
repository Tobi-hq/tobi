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
import { StreamView } from '../StreamView';
import {
  Button,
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

  const landmarks = useMemo(
    () =>
      buildChatLandmarks(history.visibleRows, scroller.current, {
        formatTableRows: (count) => t('scroll.tagTableRows', { count }),
        codeBlockTag: t('scroll.tagCodeBlock'),
        diffTag: t('scroll.tagDiff'),
        attachmentOnlyLabel: t('timeline.attachmentOnly'),
      }),
    [history.visibleRows, t],
  );

  useEffect(() => {
    setActiveLandmarkId((prev) => {
      const next = resolveActiveLandmarkId(landmarks, scroller.current);
      return prev === next ? prev : next;
    });
  }, [landmarks, threadId]);

  useEffect(() => {
    nearBottomRef.current = true;
    setIsScrolledUp(false);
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
    }
  }, [rows]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const last = rows[rows.length - 1];
    if (last?.type === 'command_output') {
      nearBottomRef.current = true;
      setIsScrolledUp(false);
    }
    if (!nearBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [rows, streamTick, running, threadId, pendingPlanApproval?.approval_id]);

  useEffect(() => {
    const content = streamContentRef.current;
    const el = scroller.current;
    if (!content || !el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => {
      if (nearBottomRef.current) {
        el.scrollTop = el.scrollHeight;
      }
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [threadId]);

  const handleScroll = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 72;
    nearBottomRef.current = nearBottom;
    setIsScrolledUp(!nearBottom && el.scrollHeight > el.clientHeight + 48);
    const nextLm = resolveActiveLandmarkId(landmarks, el);
    setActiveLandmarkId((prev) => (prev === nextLm ? prev : nextLm));
    history.maybeAutoLoadOnScroll(el);
  }, [landmarks, history]);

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
        onSelectLandmark={(blockId) => {
          nearBottomRef.current = false;
          setHighlightedBlockId(blockId);
          if (highlightTimerRef.current !== null) {
            window.clearTimeout(highlightTimerRef.current);
          }
          highlightTimerRef.current = window.setTimeout(() => {
            highlightTimerRef.current = null;
            setHighlightedBlockId(null);
          }, 1400);
        }}
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="min-h-0 flex-1"
      >
        <div ref={streamContentRef} className="min-w-0 w-full">
          {history.hasEarlier && (
            <div className="mx-auto w-full max-w-[1200px] px-inset-xl pt-inset-md lg:px-inset-2xl">
              <div className="flex flex-wrap items-center justify-between gap-rel-sibling rounded-xl border border-hairline bg-surface-container-low/70 px-inset-md py-inset-xs">
                <div className="flex min-w-0 items-center gap-rel-related text-on-surface-variant">
                  <Icon name="history" size={15} className="shrink-0" />
                  <span className="font-body text-body-sm">
                    {history.hiddenTurnCount > 0
                      ? t('stream.earlierTurnsHidden', { count: history.hiddenTurnCount })
                      : t('stream.earlierMessagesHidden', { count: history.hiddenRowCount })}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-rel-related">
                  <Button variant="secondary" size="sm" onClick={history.loadMore}>
                    {history.nextBatchTurns > 0
                      ? t('stream.loadEarlierTurns', { count: history.nextBatchTurns })
                      : t('stream.loadEarlier')}
                  </Button>
                  <Button variant="ghost" size="sm" onClick={history.loadAll}>
                    {t('stream.loadAllHistory')}
                  </Button>
                </div>
              </div>
            </div>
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
