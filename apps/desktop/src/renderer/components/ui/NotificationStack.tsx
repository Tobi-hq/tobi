/**
 * NotificationStack — top-right stacked notification layer supporting hover
 * spread, touch swipe-to-dismiss, progress bars, and action buttons.
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useI18n } from '../../i18n';
import type { NotificationAction, NotificationEntry } from './feedbackTypes';
import { NotificationStackCard } from './NotificationStackCard';
import { cx } from './primitives';

/** Props for `NotificationStack`. */
export interface NotificationStackProps {
  items: NotificationEntry[];
  onDismiss: (id: string) => void;
  onResolve: (id: string) => void;
  onClearScreen: () => void;
  onMarkRead: (id: string) => void;
}

/** Top-right stacked notification overlay (up to 3 visible cards). */
export function NotificationStack({
  items,
  onDismiss,
  onResolve,
  onClearScreen,
  onMarkRead,
}: NotificationStackProps) {
  const { t } = useI18n();
  const popoverRef = useRef<HTMLDivElement>(null);
  const cardRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const [heights, setHeights] = useState<Record<string, number>>({});
  const [expanded, setExpanded] = useState(false);
  const [exitingIds, setExitingIds] = useState<Set<string>>(new Set());
  const [closingGap, setClosingGap] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const touchSwipeRef = useRef<{ id: string; startX: number } | null>(null);
  const [swipeDxById, setSwipeDxById] = useState<Record<string, number>>({});

  const cards = useMemo(() => items.slice(0, 3), [items]);
  const hasCards = cards.length > 0;

  useEffect(() => {
    if (!hasCards) {
      setExpanded(false);
      return undefined;
    }
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, [hasCards]);

  useLayoutEffect(() => {
    if (!hasCards) return undefined;
    const measureAll = () => {
      const next: Record<string, number> = {};
      for (const c of cards) {
        const el = cardRefs.current[c.id];
        if (el) next[c.id] = Math.ceil(el.scrollHeight);
      }
      setHeights((prev) => {
        const changed = Object.keys(next).some((k) => prev[k] !== next[k]);
        return changed ? { ...prev, ...next } : prev;
      });
    };
    measureAll();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(measureAll);
    for (const c of cards) {
      const el = cardRefs.current[c.id];
      if (el) ro.observe(el);
    }
    return () => ro.disconnect();
  }, [cards, hasCards]);

  useEffect(() => {
    const el = popoverRef.current;
    if (!el) return;
    try {
      const pop = el as HTMLElement & { showPopover?: () => void; hidePopover?: () => void };
      if (hasCards && !el.matches(':popover-open')) pop.showPopover?.();
      else if (!hasCards && el.matches(':popover-open')) pop.hidePopover?.();
    } catch {
      /* fallback to fixed positioning when Popover API is unavailable */
    }
  }, [hasCards]);

  const dismissCard = useCallback(
    (id: string) => {
      setExitingIds((prev) => {
        if (prev.has(id)) return prev;
        const next = new Set(prev);
        next.add(id);
        return next;
      });
      setClosingGap(true);
      window.setTimeout(() => {
        onDismiss(id);
        setExitingIds((prev) => {
          const next = new Set(prev);
          next.delete(id);
          return next;
        });
      }, 260);
      window.setTimeout(() => setClosingGap(false), 420);
    },
    [onDismiss],
  );

  const handleAction = useCallback(
    (entry: NotificationEntry, action: NotificationAction) => {
      onMarkRead(entry.id);
      void Promise.resolve(action.onClick()).finally(() => {
        if (action.keepOpen) return;
        if (entry.requiresDecision) onResolve(entry.id);
        else dismissCard(entry.id);
      });
    },
    [dismissCard, onMarkRead, onResolve],
  );

  if (!hasCards) return null;

  const frontHeight = Math.max(84, heights[cards[0].id] ?? 100);
  let expandedTop = 0;
  const expandedOffsets: number[] = [];
  for (const c of cards) {
    expandedOffsets.push(expandedTop);
    expandedTop += Math.max(84, heights[c.id] ?? 100) + 8;
  }
  const stackHeight = expanded
    ? expandedTop + 34
    : frontHeight + Math.max(0, cards.length - 1) * 12;

  return (
    <div
      ref={popoverRef}
      {...({ popover: 'manual' } as Record<string, string>)}
      aria-live="polite"
      onMouseEnter={() => {
        if (cards.length > 0) setExpanded(true);
      }}
      onMouseLeave={() => setExpanded(false)}
      style={{ height: `${stackHeight}px` }}
      className={cx(
        'tobi-top-layer tobi-notif-layer pointer-events-auto z-[120] w-[344px] max-w-[calc(100vw-32px)] app-no-drag',
        closingGap ? 'tobi-notif-card-gap-close' : 'tobi-notif-card',
      )}
    >
      <div className="relative h-full w-full">
        {cards.map((item, idx) => (
          <NotificationStackCard
            key={item.id}
            item={item}
            index={idx}
            expanded={expanded}
            closingGap={closingGap}
            isExiting={exitingIds.has(item.id)}
            naturalHeight={Math.max(84, heights[item.id] ?? 100)}
            frontHeight={frontHeight}
            yOffset={expanded ? expandedOffsets[idx] : idx * 12}
            scale={expanded ? 1 : 1 - idx * 0.05}
            swipeDx={swipeDxById[item.id] ?? 0}
            now={now}
            cardCount={cards.length}
            measureRef={(el) => {
              cardRefs.current[item.id] = el;
            }}
            onExpand={() => setExpanded(true)}
            onDismiss={dismissCard}
            onAction={handleAction}
            onTouchStart={(e) => {
              touchSwipeRef.current = { id: item.id, startX: e.touches[0]?.clientX ?? 0 };
            }}
            onTouchMove={(e) => {
              const st = touchSwipeRef.current;
              if (!st || st.id !== item.id) return;
              const dx = Math.max(0, (e.touches[0]?.clientX ?? st.startX) - st.startX);
              setSwipeDxById((prev) => ({ ...prev, [item.id]: dx }));
            }}
            onTouchEnd={() => {
              const dx = swipeDxById[item.id] ?? 0;
              setSwipeDxById((prev) => {
                const next = { ...prev };
                delete next[item.id];
                return next;
              });
              touchSwipeRef.current = null;
              if (dx > 60) dismissCard(item.id);
            }}
          />
        ))}

        {expanded && cards.length > 0 && (
          <div
            style={{ top: `${expandedTop}px` }}
            className="tobi-fade-in absolute right-0 flex justify-end pt-rel-tight"
          >
            <button
              type="button"
              onClick={() => {
                setExpanded(false);
                onClearScreen();
              }}
              className="inline-flex h-7 items-center gap-1 rounded-full border border-hairline bg-surface-container-lowest/95 px-3 font-label text-[12px] text-on-surface-variant shadow-card backdrop-blur transition-colors hover:bg-surface-container hover:text-on-surface"
            >
              <span>{t('notifications.clearAll')}</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
