/**
 * feedbackTypes — shared TypeScript types, context, and `useFeedback` hook
 * for Toasts, stacked Notifications, and progress tracking.
 */
import { createContext, useContext } from 'react';

export type ToastTone = 'success' | 'info' | 'error';
export type ToastKind = 'status' | 'action' | 'progress';

export interface ToastAction {
  label: string;
  onClick: () => void | Promise<void>;
  /** Label to morph into once clicked (e.g. "Conversation restored" for 1.5s). */
  afterLabel?: string;
}

export interface ToastOptions {
  id?: string;
  kind?: ToastKind;
  tone?: ToastTone;
  durationMs?: number;
  icon?: string;
  action?: ToastAction;
}

export interface ToastProgressOptions {
  id?: string;
  title: string;
  icon?: string;
  action?: ToastAction;
  /** If true and user switches away or window blurs before completion, escalate to Notification. */
  escalateOnLeave?: boolean;
  onLeaveEscalate?: {
    detail?: string;
    onOpen?: () => void;
  };
}

export interface ToastEntry {
  id: string;
  kind: ToastKind;
  tone: ToastTone;
  message: string;
  icon?: string;
  durationMs: number;
  action?: ToastAction;
  /** Progress state when `kind === 'progress'`. */
  progressStatus?: 'running' | 'done' | 'error';
  /** Phase counter incremented on in-place morphs so inner lines/icons animate cleanly. */
  phase: number;
  /** True only when completion sheen should play once (4A). */
  sheen: boolean;
  createdAt: number;
}

export interface NotificationAction {
  label: string;
  primary?: boolean;
  onClick: () => void | Promise<void>;
  /** Keep notification in inbox after clicking? Defaults to false (marks handled/removes). */
  keepOpen?: boolean;
}

export interface NotificationOptions {
  id?: string;
  title: string;
  body?: string;
  icon?: string;
  tone?: 'info' | 'success' | 'warning' | 'error';
  createdAt?: number;
  actions?: NotificationAction[];
  /** Decision items (security approvals, backend disconnects) remain in bell inbox even if cleared from screen until resolved. */
  requiresDecision?: boolean;
  /** Progress card fields (backwards compatibility + countable long jobs). */
  progress?: number | null;
  countText?: string;
  status?: 'running' | 'done' | 'error';
  cancellable?: boolean;
  onCancel?: () => void;
  takingLonger?: boolean;
  etaText?: string | null;
  /** Screen visibility toggle (false keeps in bell inbox only). */
  showOnScreen?: boolean;
  /** Visible delay before showing on screen (default 0 for normal notifications, ~320ms for progress). */
  delayMs?: number;
}

export interface NotificationEntry {
  id: string;
  title: string;
  body?: string;
  icon: string;
  tone: 'info' | 'success' | 'warning' | 'error';
  createdAt: number;
  read: boolean;
  actions: NotificationAction[];
  requiresDecision: boolean;
  resolved: boolean;
  onScreen: boolean;
  visible: boolean;
  status?: 'running' | 'done' | 'error';
  progress?: number | null;
  countText?: string;
  cancellable?: boolean;
  onCancel?: () => void;
  takingLonger?: boolean;
  etaText?: string | null;
  startedAt: number;
}

export interface ProgressNotificationOptions {
  id?: string;
  title: string;
  detail?: string;
  icon?: string;
  progress?: number | null;
  countText?: string;
  cancellable?: boolean;
  onCancel?: () => void;
  onOpen?: () => void;
  delayMs?: number;
}

export interface FeedbackApi {
  toast: (message: string, opts?: ToastOptions) => string;
  dismissToast: (id?: string) => void;
  startToastProgress: (opts: ToastProgressOptions) => string;
  completeToastProgress: (
    id: string,
    patch: { title: string; action?: ToastAction; icon?: string },
  ) => void;
  failToastProgress: (
    id: string,
    patch: { title: string; detail?: string; onRetry?: () => void },
  ) => void;
  notify: (opts: NotificationOptions) => string;
  dismissNotification: (id: string) => void;
  resolveNotification: (id: string) => void;
  clearScreenNotifications: () => void;
  clearInboxNotifications: () => void;
  markAllNotificationsRead: () => void;
  notifications: NotificationEntry[];
  unreadCount: number;
  startProgress: (opts: ProgressNotificationOptions) => string;
  updateProgress: (
    id: string,
    patch: Partial<Omit<ProgressNotificationOptions, 'id' | 'delayMs'>>,
  ) => void;
  completeProgress: (
    id: string,
    patch: { title: string; detail?: string; icon?: string; onOpen?: () => void },
  ) => void;
  failProgress: (
    id: string,
    patch: { title: string; detail?: string; onRetry?: () => void },
  ) => void;
  dismissProgress: (id: string) => void;
}

export const NOOP_FEEDBACK_API: FeedbackApi = {
  toast: () => '',
  dismissToast: () => undefined,
  startToastProgress: () => '',
  completeToastProgress: () => undefined,
  failToastProgress: () => undefined,
  notify: () => '',
  dismissNotification: () => undefined,
  resolveNotification: () => undefined,
  clearScreenNotifications: () => undefined,
  clearInboxNotifications: () => undefined,
  markAllNotificationsRead: () => undefined,
  notifications: [],
  unreadCount: 0,
  startProgress: () => '',
  updateProgress: () => undefined,
  completeProgress: () => undefined,
  failProgress: () => undefined,
  dismissProgress: () => undefined,
};

export const FeedbackContext = createContext<FeedbackApi>(NOOP_FEEDBACK_API);

/** Access the `FeedbackApi` for triggering toasts, notifications, and progress cards. */
export function useFeedback(): FeedbackApi {
  return useContext(FeedbackContext);
}
