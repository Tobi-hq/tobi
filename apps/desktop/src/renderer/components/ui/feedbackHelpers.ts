/**
 * Pure formatting and state-builder helpers for `FeedbackProvider`,
 * `useToastController`, and `useNotificationController`.
 */
import type {
  NotificationEntry,
  NotificationOptions,
} from './feedbackTypes';

let seq = 1;

/** Allocate a monotonically increasing feedback ID (`toast-N`, `notif-N`, `tprog-N`). */
export function nextFeedbackId(prefix: string): string {
  return `${prefix}-${seq++}`;
}

/** Format remaining ETA string for running progress notifications. */
export function formatEta(
  startedAt: number,
  progress: number | null,
  estimatingLabel: string,
): string | null {
  if (progress === null || progress < 0) return null;
  const elapsedMs = performance.now() - startedAt;
  if (elapsedMs < 1000 || progress <= 0.02) return estimatingLabel;
  if (progress >= 0.995) return null;
  const totalEstMs = elapsedMs / progress;
  const remSec = Math.max(1, Math.round((totalEstMs - elapsedMs) / 1000));
  return remSec < 60 ? `${remSec}s left` : `${Math.ceil(remSec / 60)}m left`;
}

/** Compute toast visibility duration proportional to message length (3s–5s). */
export function defaultStatusDuration(message: string): number {
  return Math.min(5000, Math.max(3000, 2600 + message.length * 45));
}

/** Dispatch a native OS notification via the preload bridge when the app is unfocused. */
export function maybeSendSystemNotification(
  title: string,
  body?: string,
  tag?: string,
): void {
  if (typeof document === 'undefined') return;
  const hiddenOrBlurred = document.hidden || !document.hasFocus();
  if (!hiddenOrBlurred) return;
  void window.tobi?.showSystemNotification?.({ title, body, tag });
}

/** Build a normalized `NotificationEntry` from caller options. */
export function createNotificationEntry(
  id: string,
  opts: NotificationOptions,
  startedAt: number,
  estimatingLabel: string,
): NotificationEntry {
  const delayMs = opts.delayMs ?? 0;
  const tone = opts.tone ?? 'info';
  const defaultIcon =
    tone === 'error'
      ? 'error_outline'
      : tone === 'success'
        ? 'check'
        : tone === 'warning'
          ? 'warning_amber'
          : 'notifications';

  return {
    id,
    title: opts.title,
    body: opts.body,
    icon: opts.icon ?? defaultIcon,
    tone,
    createdAt: opts.createdAt ?? Date.now(),
    read: false,
    actions: opts.actions ?? [],
    requiresDecision: Boolean(opts.requiresDecision),
    resolved: false,
    onScreen: opts.showOnScreen !== false,
    visible: delayMs <= 0,
    status: opts.status,
    progress: opts.progress ?? null,
    countText: opts.countText,
    cancellable: Boolean(opts.cancellable && opts.onCancel),
    onCancel: opts.onCancel,
    takingLonger: Boolean(opts.takingLonger),
    etaText:
      opts.etaText ??
      (opts.status === 'running'
        ? formatEta(startedAt, opts.progress ?? null, estimatingLabel)
        : null),
    startedAt,
  };
}
