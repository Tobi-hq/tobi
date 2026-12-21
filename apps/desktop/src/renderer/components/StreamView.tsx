/**
 * StreamView — renders the virtualized `thread.event` stream blocks:
 * user prompt bubble, collapsed work-log / tool groups, assistant markdown +
 * reasoning, folded chips, approvals, errors, and overlays.
 */
import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type {
  ActivityEvent,
  PluginUiViewDescriptor,
  SlotConflict,
  WidgetPayload,
} from '../../rpc/protocol';
import { useI18n } from '../i18n';
import type { StreamRow } from '../state/stream';
import type { PlanDocument } from './inspector/FilesPanes';
import { StreamBlockItem } from './stream/StreamBlockItem';
import type { TurnReviewRequest } from './stream/TurnFilesModifiedCard';
import {
  MessageContextMenu,
  SelectionFloatingBar,
  type SelectionPillState,
  type StreamContextMenuState,
} from './stream/StreamOverlayMenus';
import { StreamTuningPanel } from './stream/StreamTuningPanel';
import { ThinkingRose } from './stream/ThinkingRose';
import { handleMarkdownCopyEvent, selectionRangeToMarkdown } from './stream/selectionMarkdown';
import {
  findTurnPrompt,
  groupDisplayBlocks,
  groupRows,
  isTurnFinalDisplayAssistant,
} from './stream/shareImage';
import { useStreamVirtualization } from './stream/useStreamVirtualization';
import { Icon, cx, useSafeSubmenu } from './ui';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

interface Props {
  rows: StreamRow[];
  client: TobiRpcClient;
  threadId: string;
  threadTitle?: string;
  running?: boolean;
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  activity?: ActivityEvent | null;
  onPin: (segmentId: string, pinned: boolean) => void | Promise<void>;
  onOpenTelemetry?: () => void;
  onFork?: (mode: 'current' | 'worktree', fromTurnId?: string) => void;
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
  highlightedBlockId?: string | null;
  compact?: boolean;
  scrollerRef?: RefObject<HTMLDivElement | null>;
}

const EMPTY_SLOT_ENTRIES: PluginUiViewDescriptor[] = [];
const EMPTY_SLOT_CONFLICTS: SlotConflict[] = [];

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the virtualized conversation stream and floating selection/context overlays. */
export const StreamView = memo(function StreamView({
  rows,
  client,
  threadId,
  threadTitle,
  running = false,
  slotEntries = EMPTY_SLOT_ENTRIES,
  slotConflicts = EMPTY_SLOT_CONFLICTS,
  activity,
  onPin,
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
  highlightedBlockId,
  compact = false,
  scrollerRef,
}: Props) {
  const { t } = useI18n();
  const blocks = useMemo(() => groupRows(rows), [rows]);
  const turnTimingById = useMemo(() => {
    const map = new Map<string, { startedAtMs?: number; durationMs?: number }>();
    for (const r of rows) {
      if (r.type === 'prompt' && r.turnId) {
        map.set(r.turnId, {
          startedAtMs: r.startedAtMs,
          durationMs: r.durationMs,
        });
      }
    }
    return map;
  }, [rows]);
  const displayBlocks = useMemo(
    () => groupDisplayBlocks(blocks, running),
    [blocks, running],
  );
  const lastAssistantIdx = useMemo(() => {
    for (let i = displayBlocks.length - 1; i >= 0; i -= 1) {
      if (displayBlocks[i].kind === 'assistant') return i;
    }
    return -1;
  }, [displayBlocks]);
  const showPendingWait = useMemo(() => {
    if (!running || blocks.length === 0) return false;
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      if (blocks[i].kind === 'prompt') return true;
      if (blocks[i].kind === 'assistant') return false;
    }
    return false;
  }, [blocks, running]);

  const containerRef = useRef<HTMLDivElement>(null);
  const pillRef = useRef<HTMLDivElement>(null);
  const ctxMenuRef = useRef<HTMLDivElement>(null);
  const selectionRafRef = useRef<number | null>(null);
  const ctxMenuOpenRef = useRef(false);
  const shareSubmenu = useSafeSubmenu();

  const [selectionPill, setSelectionPill] = useState<SelectionPillState | null>(null);
  const [ctxMenu, setCtxMenu] = useState<StreamContextMenuState | null>(null);
  ctxMenuOpenRef.current = Boolean(ctxMenu);

  const virt = useStreamVirtualization({
    displayBlocks,
    containerRef,
    scrollerRef,
    threadId,
    running,
    highlightedBlockId,
  });

  const cancelSelectionRefresh = useCallback(() => {
    if (selectionRafRef.current !== null) {
      window.cancelAnimationFrame(selectionRafRef.current);
      selectionRafRef.current = null;
    }
  }, []);

  const refreshSelectionPill = useCallback(() => {
    selectionRafRef.current = null;
    if (ctxMenuOpenRef.current) {
      setSelectionPill(null);
      return;
    }
    const root = containerRef.current;
    const sel = window.getSelection();
    if (!root || !sel || sel.isCollapsed || sel.rangeCount === 0) {
      setSelectionPill(null);
      return;
    }
    const text = sel.toString().trim();
    if (!text) {
      setSelectionPill(null);
      return;
    }
    const range = sel.getRangeAt(0);
    if (!root.contains(range.commonAncestorContainer)) {
      setSelectionPill(null);
      return;
    }
    const rect = range.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      setSelectionPill(null);
      return;
    }
    const markdown = selectionRangeToMarkdown(range) || text;
    const pillW = 360;
    const x = Math.min(
      Math.max(16 + pillW / 2, rect.left + rect.width / 2),
      window.innerWidth - 16 - pillW / 2,
    );
    const showBelow = rect.bottom + 46 < window.innerHeight - 16;
    const y = showBelow ? rect.bottom + 8 : Math.max(56, rect.top - 8);
    setSelectionPill({ text, markdown, x, y, above: !showBelow });
  }, []);

  const scheduleSelectionRefresh = useCallback(() => {
    cancelSelectionRefresh();
    selectionRafRef.current = window.requestAnimationFrame(refreshSelectionPill);
  }, [cancelSelectionRefresh, refreshSelectionPill]);

  useEffect(() => {
    const onSelectionChange = () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.toString().trim()) {
        setSelectionPill(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
      const key = e.key.toLowerCase();
      if (key !== 'l' && key !== 'e') return;
      const root = containerRef.current;
      const sel = window.getSelection();
      if (!root || !sel || sel.isCollapsed || sel.rangeCount === 0) return;
      const text = sel.toString().trim();
      if (!text || !root.contains(sel.getRangeAt(0).commonAncestorContainer)) return;
      e.preventDefault();
      if (key === 'l') onQuoteText?.(text);
      else onSideQuestion?.(text);
      sel.removeAllRanges();
      setSelectionPill(null);
    };
    document.addEventListener('selectionchange', onSelectionChange);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('selectionchange', onSelectionChange);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [onQuoteText, onSideQuestion]);

  const { cancelAll: cancelShareSubmenu } = shareSubmenu;

  useEffect(() => {
    if (!ctxMenu) {
      cancelShareSubmenu();
      return;
    }
    const onDown = (e: MouseEvent) => {
      if (ctxMenuRef.current && !ctxMenuRef.current.contains(e.target as Node)) {
        setCtxMenu(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCtxMenu(null);
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && ctxMenuRef.current?.contains(e.target)) return;
      setCtxMenu(null);
    };
    const onResize = () => setCtxMenu(null);
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onResize);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onResize);
    };
  }, [cancelShareSubmenu, ctxMenu]);

  useEffect(() => {
    return () => {
      if (selectionRafRef.current !== null) window.cancelAnimationFrame(selectionRafRef.current);
    };
  }, []);

  const openMessageMenu = useCallback(
    (e: React.MouseEvent, fullText: string, promptText: string) => {
      cancelSelectionRefresh();
      setSelectionPill(null);
      if (!fullText.trim()) return;
      e.preventDefault();
      const sel = window.getSelection();
      const root = containerRef.current;
      const selText =
        sel &&
        !sel.isCollapsed &&
        root &&
        sel.rangeCount > 0 &&
        root.contains(sel.getRangeAt(0).commonAncestorContainer)
          ? selectionRangeToMarkdown(sel.getRangeAt(0)) || sel.toString().trim()
          : '';
      ctxMenuOpenRef.current = true;
      cancelShareSubmenu();
      setCtxMenu({
        x: e.clientX,
        y: e.clientY,
        selectedText: selText,
        fullText,
        promptText,
      });
    },
    [cancelSelectionRefresh, cancelShareSubmenu],
  );

  const closeCtxMenu = useCallback(() => setCtxMenu(null), []);
  const clearSelectionPill = useCallback(() => setSelectionPill(null), []);

  return (
    <div
      ref={containerRef}
      onCopy={(e) => handleMarkdownCopyEvent(e, containerRef.current)}
      onMouseUp={(e) => {
        if (e.button === 0) scheduleSelectionRefresh();
      }}
      onContextMenu={() => {
        cancelSelectionRefresh();
        setSelectionPill(null);
      }}
      onKeyUp={scheduleSelectionRefresh}
      style={
        virt.virtualized
          ? { paddingTop: virt.paddingTop, paddingBottom: virt.paddingBottom }
          : undefined
      }
      className={cx(
        'mx-auto flex w-full min-w-0 max-w-[1200px] flex-col gap-rel-group',
        compact ? 'p-inset-md' : 'p-inset-xl lg:px-inset-2xl',
      )}
    >
      {displayBlocks.length === 0 && (
        <div className="flex flex-col items-center gap-gutter-xs py-gutter-2xl text-center">
          <div className="flex h-10 w-10 items-center justify-center rounded-md border border-hairline bg-surface-container-low text-on-surface-variant">
            <Icon name="chat_bubble_outline" size={18} />
          </div>
          <p className="font-body text-body-md text-on-surface-variant">
            {t('thread.noActivity')}
          </p>
        </div>
      )}

      {virt.visibleBlocks.map((b, localIdx) => {
        const idx = virt.startIdx + localIdx;
        const needPrompt = b.kind === 'work_log' || b.kind === 'assistant';
        const turnPrompt = needPrompt ? findTurnPrompt(displayBlocks, idx) : '';
        const precededByWorkLog =
          b.kind === 'assistant' && idx > 0 && displayBlocks[idx - 1]?.kind === 'work_log';
        const isFinal =
          b.kind === 'assistant'
            ? isTurnFinalDisplayAssistant(displayBlocks, idx, running)
            : !(running && idx === displayBlocks.length - 1);
        let blockTurnId = '';
        if (b.kind === 'assistant') {
          blockTurnId = b.turnId || '';
        } else if (b.kind === 'work_log') {
          for (let j = idx - 1; j >= 0; j -= 1) {
            const prev = displayBlocks[j];
            if (prev.kind === 'prompt') {
              blockTurnId = prev.turnId || '';
              break;
            }
          }
        }
        const timing = blockTurnId ? turnTimingById.get(blockTurnId) : undefined;
        return (
          <StreamBlockItem
            key={b.id}
            block={b}
            turnPrompt={turnPrompt}
            turnStartedAtMs={timing?.startedAtMs}
            turnDurationMs={timing?.durationMs}
            precededByWorkLog={precededByWorkLog}
            isFinal={isFinal}
            isReplayTarget={idx === lastAssistantIdx}
            highlighted={highlightedBlockId === b.id}
            virtualized={virt.virtualized}
            estHeight={virt.virtualized ? virt.getEstimatedHeight(b) : 0}
            registerBlockEl={virt.registerBlockEl}
            client={client}
            threadId={threadId}
            slotEntries={slotEntries}
            slotConflicts={slotConflicts}
            activity={activity}
            onPin={onPin}
            onFork={onFork}
            onRetry={onRetry}
            onDismissCommandOutput={onDismissCommandOutput}
            onRunCommand={onRunCommand}
            onRequestUndo={onRequestUndo}
            onOpenPlanDoc={onOpenPlanDoc}
            onOpenFile={onOpenFile}
            onOpenWidget={onOpenWidget}
            onSendWidgetPrompt={onSendWidgetPrompt}
            onReviewTurn={onReviewTurn}
            onOpenMenu={openMessageMenu}
          />
        );
      })}

      {showPendingWait && <ThinkingRose active label={t('stream.thinking')} />}
      {import.meta.env.DEV && !compact && <StreamTuningPanel />}

      {selectionPill && !ctxMenu && (
        <SelectionFloatingBar
          selectionPill={selectionPill}
          pillRef={pillRef}
          onQuoteText={onQuoteText}
          onSideQuestion={onSideQuestion}
          onClearSelection={clearSelectionPill}
        />
      )}

      {ctxMenu && (
        <MessageContextMenu
          ctxMenu={ctxMenu}
          ctxMenuRef={ctxMenuRef}
          threadTitle={threadTitle}
          shareSubmenu={shareSubmenu}
          onClose={closeCtxMenu}
          onQuoteText={onQuoteText}
          onSideQuestion={onSideQuestion}
          onViewChanges={onViewChanges}
        />
      )}
    </div>
  );
});
