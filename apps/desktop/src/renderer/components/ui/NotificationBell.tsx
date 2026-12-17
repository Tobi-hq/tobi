/**
 * NotificationBell — top-bar notification bell button and inbox popover
 * mounted inside `WindowControls`.
 */
import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n';
import {
  useFeedback,
  type NotificationAction,
  type NotificationEntry,
} from './feedbackTypes';
import {
  formatNotificationRelativeTime,
  notificationIconName,
  notificationIconToneClass,
} from './notificationHelpers';
import { Icon, Tooltip, cx } from './primitives';
import { ScrollArea } from './scroll';

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function NotificationInboxRow({
  entry,
  now,
  onDismiss,
  onRunAction,
}: {
  entry: NotificationEntry;
  now: number;
  onDismiss: (id: string) => void;
  onRunAction: (entry: NotificationEntry, action: NotificationAction) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="group relative flex flex-col gap-rel-related rounded-xl border border-hairline/80 bg-surface-container-low/50 p-inset-sm transition-colors hover:bg-surface-container-low">
      <div className="flex items-start gap-rel-related">
        <div
          className={cx(
            'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg',
            notificationIconToneClass(entry),
          )}
        >
          <Icon name={notificationIconName(entry)} size={16} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate font-label text-[13px] font-semibold text-on-surface">
              {entry.title}
            </span>
            <span className="shrink-0 font-label text-[11px] text-on-surface-variant tabular-nums">
              {formatNotificationRelativeTime(entry.createdAt, now, t as never)}
            </span>
          </div>
          {entry.requiresDecision && !entry.resolved && (
            <span className="mt-rel-tight inline-flex items-center rounded-full bg-error-container px-inset-xs py-0 leading-4 font-label text-[10px] font-medium text-error">
              {t('notifications.decisionRequired')}
            </span>
          )}
          {entry.body && (
            <p className="mt-1 line-clamp-3 font-body text-[12px] leading-[18px] text-on-surface-variant">
              {entry.body}
            </p>
          )}
        </div>
        {!entry.requiresDecision && (
          <button
            type="button"
            aria-label={t('common.dismiss')}
            onClick={() => onDismiss(entry.id)}
            className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-on-surface-variant opacity-0 transition-opacity hover:bg-surface-container hover:text-on-surface group-hover:opacity-100 focus-visible:opacity-100"
          >
            <Icon name="close" size={13} />
          </button>
        )}
      </div>

      {entry.actions.length > 0 && (
        <div className="flex items-center justify-end gap-2">
          {entry.actions.slice(0, 2).map((act, idx) => (
            <button
              key={`${entry.id}-inbox-act-${idx}`}
              type="button"
              onClick={() => onRunAction(entry, act)}
              className={cx(
                'inline-flex h-7 items-center justify-center rounded-md px-inset-sm font-label text-[12px] font-medium transition-colors',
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
  );
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Top-bar Notification Bell + Inbox popover. */
export function NotificationBell() {
  const { t } = useI18n();
  const {
    notifications,
    unreadCount,
    markAllNotificationsRead,
    clearInboxNotifications,
    dismissNotification,
    resolveNotification,
  } = useFeedback();
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const containerRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (
        (containerRef.current && target && containerRef.current.contains(target)) ||
        (panelRef.current && target && panelRef.current.contains(target))
      ) {
        return;
      }
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, [open]);

  const runInboxAction = (entry: NotificationEntry, action: NotificationAction) => {
    void Promise.resolve(action.onClick()).finally(() => {
      if (!action.keepOpen) {
        if (entry.requiresDecision) resolveNotification(entry.id);
        else dismissNotification(entry.id);
      }
      setOpen(false);
    });
  };

  return (
    <div ref={containerRef} className="relative app-no-drag">
      <Tooltip label={t('notifications.bellLabel')} side="bottom" disabled={open}>
        <button
          type="button"
          aria-label={t('notifications.bellLabel')}
          aria-expanded={open}
          aria-haspopup="dialog"
          onClick={() => {
            setOpen((v) => {
              const next = !v;
              if (next && unreadCount > 0) markAllNotificationsRead();
              return next;
            });
          }}
          className={cx(
            'relative inline-flex h-8 w-8 items-center justify-center rounded-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container hover:text-on-surface',
            open && 'bg-surface-container text-on-surface',
          )}
        >
          <Icon name="notifications" size={16} weight={375} animated={false} />
          {unreadCount > 0 && (
            <span
              aria-hidden="true"
              className="absolute top-1 right-1 inline-flex h-3.5 min-w-[14px] items-center justify-center rounded-full bg-error px-1 font-label text-[9px] font-semibold leading-none text-on-error tabular-nums"
            >
              {unreadCount > 9 ? '9+' : unreadCount}
            </span>
          )}
        </button>
      </Tooltip>

      {open &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={panelRef}
            role="dialog"
            aria-label={t('notifications.title')}
            style={{ '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties}
            className="tobi-popover-in fixed top-14 right-float-edge z-[130] flex w-[360px] max-w-[calc(100vw-24px)] max-h-[min(480px,calc(100vh-80px))] flex-col overflow-hidden rounded-2xl border border-hairline bg-surface-container-lowest shadow-popover app-no-drag"
            onMouseDown={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-rel-related border-b border-hairline px-inset-md py-inset-sm">
              <span className="font-title text-[14px] font-semibold text-on-surface">
                {t('notifications.title')}
              </span>
              <div className="flex items-center gap-rel-tight">
                {notifications.length > 0 && (
                  <button
                    type="button"
                    onClick={() => clearInboxNotifications()}
                    className="rounded-md px-inset-xs py-inset-micro font-label text-[12px] text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                  >
                    {t('notifications.clearAll')}
                  </button>
                )}
              </div>
            </div>

            <ScrollArea
              axis="y"
              variant="menu"
              className="flex min-h-0 flex-1 flex-col"
              viewportClassName="flex-1 p-inset-sm"
            >
              {notifications.length === 0 ? (
                <div className="flex flex-col items-center justify-center gap-rel-related py-space-10 text-center">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-surface-container text-on-surface-variant">
                    <Icon name="notifications_none" size={18} />
                  </div>
                  <span className="font-body text-body-sm text-on-surface-variant">
                    {t('notifications.empty')}
                  </span>
                </div>
              ) : (
                <div className="flex flex-col gap-rel-related">
                  {notifications.map((entry) => (
                    <NotificationInboxRow
                      key={entry.id}
                      entry={entry}
                      now={now}
                      onDismiss={dismissNotification}
                      onRunAction={runInboxAction}
                    />
                  ))}
                </div>
              )}
            </ScrollArea>
          </div>,
          document.body,
        )}
    </div>
  );
}
