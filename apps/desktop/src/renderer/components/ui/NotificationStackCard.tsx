/**
 * NotificationStackCard — single stacked notification card with macOS-style
 * close button, progress bar, touch swipe-to-dismiss, and action buttons.
 */
import type { CSSProperties, TouchEvent } from 'react';
import { useI18n } from '../../i18n';
import type { NotificationAction, NotificationEntry } from './feedbackTypes';
import {
  formatNotificationRelativeTime,
  notificationIconName,
  notificationIconToneClass,
} from './notificationHelpers';
import { Icon, cx } from './primitives';

/** Single card rendered inside `NotificationStack`. */
export function NotificationStackCard({
  item,
  index,
  expanded,
  closingGap,
  isExiting,
  naturalHeight,
  frontHeight,
  yOffset,
  scale,
  swipeDx,
  now,
  cardCount,
  measureRef,
  onExpand,
  onDismiss,
  onAction,
  onTouchStart,
  onTouchMove,
  onTouchEnd,
}: {
  item: NotificationEntry;
  index: number;
  expanded: boolean;
  closingGap: boolean;
  isExiting: boolean;
  naturalHeight: number;
  frontHeight: number;
  yOffset: number;
  scale: number;
  swipeDx: number;
  now: number;
  cardCount: number;
  measureRef: (el: HTMLDivElement | null) => void;
  onExpand: () => void;
  onDismiss: (id: string) => void;
  onAction: (entry: NotificationEntry, action: NotificationAction) => void;
  onTouchStart: (e: TouchEvent<HTMLDivElement>) => void;
  onTouchMove: (e: TouchEvent<HTMLDivElement>) => void;
  onTouchEnd: () => void;
}) {
  const { t } = useI18n();
  const subLine =
    item.status === 'error'
      ? item.body || t('common.couldNotSave')
      : item.status === 'running'
        ? [item.countText ?? item.body, item.etaText].filter(Boolean).join(' · ') ||
          (item.takingLonger ? t('common.takingLonger') : undefined)
        : item.body;
  const cardActions = item.actions.slice(0, 2);

  return (
    <div
      role="region"
      aria-label={item.title}
      tabIndex={index === 0 ? 0 : -1}
      onClick={() => {
        if (!expanded && cardCount > 1 && window.matchMedia?.('(hover: none)')?.matches) {
          onExpand();
        }
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          onDismiss(item.id);
        }
      }}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      style={
        {
          zIndex: 30 - index,
          height: expanded ? `${naturalHeight}px` : `${frontHeight}px`,
          transform: `translate3d(${swipeDx}px, ${yOffset}px, 0) scale(${scale})`,
          transformOrigin: 'top center',
          boxShadow: expanded
            ? 'var(--notif-shadow-list)'
            : index === 0
              ? 'var(--notif-shadow-front)'
              : 'none',
          borderColor: 'var(--toast-border)',
          opacity: swipeDx > 0 ? Math.max(0.25, 1 - swipeDx / 160) : 1,
        } as CSSProperties
      }
      className={cx(
        'tobi-notif-enter group absolute top-0 left-0 right-0 rounded-2xl border bg-surface-container-lowest/98 backdrop-blur',
        !expanded && index > 0 && 'overflow-hidden',
        closingGap ? 'tobi-notif-card-gap-close' : 'tobi-notif-card',
        isExiting && 'tobi-notif-dismiss',
      )}
    >
      <button
        type="button"
        aria-label={
          item.status === 'running' && item.cancellable
            ? t('common.cancel')
            : t('common.dismiss')
        }
        onClick={(e) => {
          e.stopPropagation();
          if (item.status === 'running' && item.cancellable) {
            item.onCancel?.();
          }
          onDismiss(item.id);
        }}
        className="tobi-touch-visible absolute -top-2 -left-2 z-20 inline-flex h-6 w-6 items-center justify-center rounded-[calc(var(--radius-2xl)-14px)] border border-hairline bg-surface-container-lowest text-on-surface-variant opacity-0 shadow-card transition-[opacity,background-color,color] duration-150 hover:bg-surface-container hover:text-on-surface group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      >
        <Icon name="close" size={13} />
      </button>

      <div ref={measureRef} className="flex flex-col p-3">
        <div className="flex items-start gap-3">
          <div
            className={cx(
              'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-colors duration-move ease-move',
              notificationIconToneClass(item),
            )}
          >
            <Icon name={notificationIconName(item)} size={18} />
          </div>

          <div className="min-w-0 flex-1">
            <div className="flex items-baseline justify-between gap-2">
              <p className="truncate font-label text-[14px] font-semibold leading-[20px] text-on-surface">
                {item.title}
              </p>
              <span className="shrink-0 font-label text-[11px] leading-4 text-on-surface-variant tabular-nums">
                {formatNotificationRelativeTime(item.createdAt, now, t as never)}
              </span>
            </div>

            {subLine && (
              <p
                className={cx(
                  'mt-rel-tight line-clamp-3 font-body text-[13px] leading-[20px]',
                  item.status === 'error' || item.tone === 'error'
                    ? 'text-error'
                    : 'text-on-surface-variant',
                )}
              >
                {subLine}
              </p>
            )}
          </div>
        </div>

        {item.status === 'running' && (
          <div className="mt-rel-sibling h-1 w-full overflow-hidden rounded-full bg-primary/10">
            {item.progress !== null && item.progress !== undefined ? (
              <div
                style={{
                  width: `${Math.max(4, Math.min(100, item.progress * 100))}%`,
                }}
                className="h-full rounded-full bg-primary transition-[width] duration-move ease-move"
              />
            ) : (
              <div className="tobi-progress-indeterminate h-full w-2/5 rounded-full bg-primary/70" />
            )}
          </div>
        )}

        {cardActions.length > 0 && (
          <div className="mt-rel-sibling flex items-center justify-end gap-rel-related">
            {cardActions.map((act, actionIdx) => (
              <button
                key={`${item.id}-act-${actionIdx}`}
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onAction(item, act);
                }}
                className={cx(
                  'inline-flex h-8 items-center justify-center rounded-lg px-3 font-label text-[12px] font-medium transition-colors',
                  act.primary
                    ? 'bg-primary text-on-primary hover:opacity-90'
                    : 'bg-surface-container text-on-surface hover:bg-surface-container-high',
                )}
              >
                {act.label}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
