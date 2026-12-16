/**
 * ConversationTimeline — floating vertical minimap & date-grouped turn scrubber
 * pinned along the left edge of the Desktop ThreadView scroll area.
 *
 * Uses `WeakMap`-cached turn extraction, O(log N) virtual-snapshot scroll-spy
 * (with DOM anchor fallback), and `React.memo`.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useI18n } from '../i18n';
import type { StreamRow } from '../state/stream';
import { getVirtualScrollSnapshot } from './stream/shareImage';
import { TimelinePopover } from './stream/TimelinePopover';
import {
  buildDateGroups,
  extractTimelineTurns,
  type TimelineTurn,
} from './stream/timelineHelpers';
import { cx } from './ui';

// ---------------------------------------------------------------------------
// Types & Helpers
// ---------------------------------------------------------------------------

interface Props {
  rows: StreamRow[];
  threadId: string;
  threadTitle: string;
  scrollerRef: RefObject<HTMLDivElement | null>;
  onJumpToBlock: (blockId: string) => void;
}

function findActiveTurnInSnapshot(
  offsets: number[],
  blockIds: string[],
  thresholdOffset: number,
  turns: TimelineTurn[],
): string | null {
  if (offsets.length === 0 || turns.length === 0) return null;
  let lo = 0;
  let hi = offsets.length - 1;
  let bestIdx = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    if (offsets[mid] <= thresholdOffset) {
      bestIdx = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  const promptSet = new Set<string>();
  for (let i = 0; i < turns.length; i += 1) promptSet.add(turns[i].blockId);
  for (let j = bestIdx; j >= 0; j -= 1) {
    if (promptSet.has(blockIds[j])) return blockIds[j];
  }
  return turns[0].blockId;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the left-edge date-grouped vertical timeline scrubber and popover. */
export const ConversationTimeline = memo(function ConversationTimeline({
  rows,
  threadId,
  threadTitle,
  scrollerRef,
  onJumpToBlock,
}: Props) {
  const { locale, t } = useI18n();
  const [activeBlockId, setActiveBlockId] = useState<string | null>(null);
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const closeTimerRef = useRef<number | null>(null);
  const rafRef = useRef<number | null>(null);

  const attachmentOnlyLabel = t('timeline.attachmentOnly');
  const turns = useMemo<TimelineTurn[]>(
    () => extractTimelineTurns(rows, attachmentOnlyLabel),
    [rows, attachmentOnlyLabel],
  );

  useEffect(() => {
    setHoveredIdx(null);
  }, [threadId]);

  const groups = useMemo(
    () =>
      buildDateGroups(
        turns,
        locale,
        threadTitle.trim() || t('timeline.untitledSegment'),
        t('timeline.today'),
        t('timeline.yesterday'),
      ),
    [turns, locale, threadTitle, t],
  );

  const updateActiveFromScroll = useCallback(() => {
    rafRef.current = null;
    const scroller = scrollerRef.current;
    if (!scroller || turns.length === 0) {
      const lastId = turns[turns.length - 1]?.blockId ?? null;
      setActiveBlockId((prev) => (prev === lastId ? prev : lastId));
      return;
    }
    const distanceToBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
    if (distanceToBottom < 48) {
      const lastId = turns[turns.length - 1].blockId;
      setActiveBlockId((prev) => (prev === lastId ? prev : lastId));
      return;
    }

    const snap = getVirtualScrollSnapshot(scroller);
    if (snap && snap.offsets.length > 0) {
      const chosen = findActiveTurnInSnapshot(
        snap.offsets,
        snap.blockIds,
        scroller.scrollTop + 120,
        turns,
      );
      if (chosen) {
        setActiveBlockId((prev) => (prev === chosen ? prev : chosen));
        return;
      }
    }

    const anchors = Array.from(
      scroller.querySelectorAll<HTMLElement>('[data-turn-block-id]'),
    );
    if (anchors.length === 0) {
      const lastId = turns[turns.length - 1].blockId;
      setActiveBlockId((prev) => (prev === lastId ? prev : lastId));
      return;
    }
    const scrollerTop = scroller.getBoundingClientRect().top;
    const threshold = scrollerTop + 120;
    let chosen = anchors[0].getAttribute('data-turn-block-id');
    for (const el of anchors) {
      const top = el.getBoundingClientRect().top;
      if (top <= threshold) {
        chosen = el.getAttribute('data-turn-block-id');
      } else {
        break;
      }
    }
    const nextId = chosen ?? turns[0].blockId;
    setActiveBlockId((prev) => (prev === nextId ? prev : nextId));
  }, [scrollerRef, turns]);

  useEffect(() => {
    const scroller = scrollerRef.current;
    updateActiveFromScroll();
    if (!scroller) return;

    const onScroll = () => {
      if (rafRef.current !== null) return;
      rafRef.current = window.requestAnimationFrame(updateActiveFromScroll);
    };
    scroller.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      scroller.removeEventListener('scroll', onScroll);
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [scrollerRef, updateActiveFromScroll, threadId]);

  const activeGroupIndex = useMemo(() => {
    if (groups.length === 0) return -1;
    if (!activeBlockId) return groups.length - 1;
    const found = groups.findIndex((g) =>
      g.turns.some((turn) => turn.blockId === activeBlockId),
    );
    return found >= 0 ? found : groups.length - 1;
  }, [groups, activeBlockId]);

  const cancelCloseTimer = useCallback(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }, []);

  const scheduleClose = useCallback(() => {
    cancelCloseTimer();
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null;
      setHoveredIdx(null);
    }, 160);
  }, [cancelCloseTimer]);

  const openPopover = useCallback(
    (idx: number) => {
      cancelCloseTimer();
      setHoveredIdx(idx);
    },
    [cancelCloseTimer],
  );

  useEffect(() => () => cancelCloseTimer(), [cancelCloseTimer]);

  useEffect(() => {
    if (hoveredIdx === null) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        cancelCloseTimer();
        setHoveredIdx(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [hoveredIdx, cancelCloseTimer]);

  const handleSelectTurn = useCallback(
    (blockId: string) => {
      onJumpToBlock(blockId);
      setActiveBlockId(blockId);
      cancelCloseTimer();
      setHoveredIdx(null);
    },
    [onJumpToBlock, cancelCloseTimer],
  );

  if (groups.length === 0) return null;

  const inspectedIdx =
    hoveredIdx !== null && hoveredIdx >= 0 && hoveredIdx < groups.length ? hoveredIdx : null;
  const inspectedGroup = inspectedIdx !== null ? groups[inspectedIdx] : null;

  return (
    <div
      aria-label={t('timeline.ariaLabel')}
      className="pointer-events-none absolute left-3 top-1/2 z-20 flex -translate-y-1/2 items-center"
    >
      <div onMouseLeave={scheduleClose} className="pointer-events-none flex items-center">
        <nav
          aria-label={t('timeline.ariaLabel')}
          className="pointer-events-auto flex max-h-[60vh] flex-col items-center gap-rel-related overflow-y-auto rounded-full px-inset-xs py-inset-xs"
        >
          {groups.map((grp, idx) => {
            const isActive = idx === activeGroupIndex;
            const isHovered = idx === inspectedIdx;
            const emphasized = isHovered || (inspectedIdx === null && isActive);
            return (
              <button
                key={grp.id}
                type="button"
                aria-label={`${grp.title} (${t('timeline.jumpToTurn')})`}
                aria-current={isActive ? 'true' : undefined}
                onMouseEnter={() => openPopover(idx)}
                onFocus={() => openPopover(idx)}
                onClick={() => {
                  const targetTurn = grp.turns[0];
                  if (targetTurn) {
                    onJumpToBlock(targetTurn.blockId);
                    setActiveBlockId(targetTurn.blockId);
                  }
                }}
                className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full focus:outline-none focus-visible:ring-1 focus-visible:ring-primary"
              >
                <span
                  className={cx(
                    'block rounded-full transition-all duration-150',
                    emphasized
                      ? 'h-3.5 w-1.5 bg-status-running'
                      : isActive
                        ? 'h-2.5 w-1.5 bg-status-running/75'
                        : 'h-1.5 w-1.5 bg-on-surface-variant/35 hover:bg-on-surface-variant/75',
                  )}
                />
              </button>
            );
          })}
        </nav>

        {inspectedGroup && (
          <TimelinePopover
            group={inspectedGroup}
            activeBlockId={activeBlockId}
            onMouseEnter={cancelCloseTimer}
            onSelectTurn={handleSelectTurn}
          />
        )}
      </div>
    </div>
  );
});
