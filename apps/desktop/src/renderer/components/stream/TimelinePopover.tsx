/**
 * Hover popover card for `ConversationTimeline` displaying date metadata and
 * clickable turn previews for the inspected calendar day.
 */
import { memo } from 'react';
import { useI18n } from '../../i18n';
import { ScrollArea, cx } from '../ui';
import { formatTimeRange, type TimelineDayGroup } from './timelineHelpers';

/** Renders the date-grouped turn list popover beside the timeline dot rail. */
export const TimelinePopover = memo(function TimelinePopover({
  group,
  activeBlockId,
  onMouseEnter,
  onSelectTurn,
}: {
  group: TimelineDayGroup;
  activeBlockId: string | null;
  onMouseEnter: () => void;
  onSelectTurn: (blockId: string) => void;
}) {
  const { t } = useI18n();
  const timeRange = formatTimeRange(group.firstMs, group.lastMs);
  const turnCountLabel =
    group.turns.length === 1
      ? t('timeline.turnSingle')
      : t('timeline.turnsCount', { count: group.turns.length });
  const metaLine = [timeRange, turnCountLabel].filter(Boolean).join(' · ');

  return (
    <div onMouseEnter={onMouseEnter} className="pointer-events-auto pl-float-gap">
      <div
        role="region"
        aria-label={group.title}
        className="w-[288px] max-w-[calc(100vw-88px)] rounded-xl border border-hairline bg-surface-container-lowest/95 shadow-popover backdrop-blur-md"
      >
        <div className="border-b border-hairline/60 px-inset-md pb-inset-xs pt-inset-sm">
          <div className="flex items-center justify-between gap-rel-related">
            <h4 className="font-title text-title-sm font-semibold leading-snug text-on-surface">
              {group.title}
            </h4>
            {group.relativeBadge && (
              <span className="shrink-0 rounded-full bg-surface-container px-inset-xs py-0 leading-4 font-label text-[10px] font-medium text-on-surface-variant">
                {group.relativeBadge}
              </span>
            )}
          </div>
          {metaLine && (
            <p className="mt-rel-tight font-label text-label-sm tabular-nums text-on-surface-variant">
              {metaLine}
            </p>
          )}
        </div>

        <ScrollArea axis="y" variant="menu" viewportClassName="max-h-[260px] space-y-rel-tight p-inset-xs">
          {group.turns.map((turn) => {
            const isCurrent = turn.blockId === activeBlockId;
            return (
              <button
                key={turn.blockId}
                type="button"
                onClick={() => onSelectTurn(turn.blockId)}
                className={cx(
                  'flex w-full items-baseline gap-2 rounded-lg px-2 py-1 text-left transition-colors',
                  isCurrent
                    ? 'bg-surface-container/80 text-on-surface'
                    : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                )}
              >
                {turn.timeLabel && (
                  <span
                    className={cx(
                      'shrink-0 font-code text-[11px] tabular-nums',
                      isCurrent ? 'text-status-running' : 'text-on-surface-variant/80',
                    )}
                  >
                    {turn.timeLabel}
                  </span>
                )}
                <span className="min-w-0 flex-1 truncate font-body text-body-sm">
                  {turn.preview}
                </span>
              </button>
            );
          })}
        </ScrollArea>
      </div>
    </div>
  );
});
