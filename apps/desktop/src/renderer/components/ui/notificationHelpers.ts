/**
 * Shared formatting and visual tone helpers for NotificationStack and NotificationBell.
 */
import type { NotificationEntry } from './feedbackTypes';

/** Format a notification timestamp relative to `now` using localized labels. */
export function formatNotificationRelativeTime(
  createdAt: number,
  now: number,
  t: (k: never, p?: never) => string,
): string {
  const diffMs = Math.max(0, now - createdAt);
  const mins = Math.floor(diffMs / 60000);
  if (mins < 1) return t('notifications.justNow' as never);
  if (mins < 60) return t('notifications.minutesAgo' as never, { count: mins } as never);
  const hrs = Math.floor(mins / 60);
  return t('notifications.hoursAgo' as never, { count: hrs } as never);
}

/** Resolve icon tile color classes for a notification entry. */
export function notificationIconToneClass(entry: NotificationEntry): string {
  if (entry.status === 'done' || entry.tone === 'success') {
    return 'bg-diff-add text-white';
  }
  if (entry.status === 'error' || entry.tone === 'error') {
    return 'bg-error-container text-error';
  }
  if (entry.tone === 'warning') {
    return 'bg-tertiary-container text-on-tertiary-container';
  }
  return 'bg-surface-container text-on-surface';
}

/** Resolve the icon glyph name for a notification entry based on status. */
export function notificationIconName(entry: NotificationEntry): string {
  if (entry.status === 'done') return 'check';
  if (entry.status === 'error') return 'error_outline';
  return entry.icon;
}
