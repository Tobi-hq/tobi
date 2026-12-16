/**
 * useNotificationController — manages stacked screen notifications, inbox
 * history, unread badge count / window title sync, and long-running progress cards.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useI18n } from '../../i18n';
import {
  createNotificationEntry,
  formatEta,
  nextFeedbackId,
} from './feedbackHelpers';
import type {
  NotificationAction,
  NotificationEntry,
  NotificationOptions,
  ProgressNotificationOptions,
  ToastOptions,
} from './feedbackTypes';

interface UseNotificationControllerDeps {
  announceStatus: (text: string) => void;
  announceAlert: (text: string) => void;
  toast: (message: string, opts?: ToastOptions) => string;
}

/** State and actions for stacked notifications and the Notification Bell inbox. */
export function useNotificationController({
  announceStatus,
  announceAlert,
  toast,
}: UseNotificationControllerDeps) {
  const { t } = useI18n();
  const [notifications, setNotifications] = useState<NotificationEntry[]>([]);
  const delayTimersRef = useRef<Map<string, number>>(new Map());
  const longTimersRef = useRef<Map<string, number>>(new Map());
  const baseTitleRef = useRef<string>(
    typeof document !== 'undefined' && document.title ? document.title : 'Tobi',
  );

  useEffect(() => {
    const delayMap = delayTimersRef.current;
    const longMap = longTimersRef.current;
    return () => {
      delayMap.forEach((id) => window.clearTimeout(id));
      longMap.forEach((id) => window.clearTimeout(id));
      delayMap.clear();
      longMap.clear();
    };
  }, []);

  const clearEntryTimers = useCallback((id: string) => {
    const dt = delayTimersRef.current.get(id);
    if (dt !== undefined) {
      window.clearTimeout(dt);
      delayTimersRef.current.delete(id);
    }
    const lt = longTimersRef.current.get(id);
    if (lt !== undefined) {
      window.clearTimeout(lt);
      longTimersRef.current.delete(id);
    }
  }, []);

  const unreadCount = useMemo(
    () => notifications.filter((n) => !n.read && n.visible).length,
    [notifications],
  );

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const base = baseTitleRef.current || 'Tobi';
    document.title = unreadCount > 0 ? `(${unreadCount}) ${base}` : base;
  }, [unreadCount]);

  const notify = useCallback(
    (opts: NotificationOptions): string => {
      const id = opts.id ?? nextFeedbackId('notif');
      clearEntryTimers(id);
      const startedAt = performance.now();
      const delayMs = opts.delayMs ?? 0;
      const tone = opts.tone ?? 'info';
      const entry = createNotificationEntry(id, opts, startedAt, t('common.estimating'));

      setNotifications((prev) => [entry, ...prev.filter((n) => n.id !== id)]);

      if (delayMs <= 0) {
        const msg = opts.body ? `${opts.title}: ${opts.body}` : opts.title;
        if (opts.requiresDecision || tone === 'error') {
          announceAlert(msg);
        } else {
          announceStatus(msg);
        }
      } else {
        const dt = window.setTimeout(() => {
          delayTimersRef.current.delete(id);
          setNotifications((prev) =>
            prev.map((n) => (n.id === id ? { ...n, visible: true } : n)),
          );
        }, delayMs);
        delayTimersRef.current.set(id, dt);
      }

      if (opts.status === 'running') {
        const lt = window.setTimeout(() => {
          longTimersRef.current.delete(id);
          setNotifications((prev) =>
            prev.map((n) =>
              n.id === id && n.status === 'running' ? { ...n, takingLonger: true } : n,
            ),
          );
        }, 10000);
        longTimersRef.current.set(id, lt);
      }

      return id;
    },
    [announceAlert, announceStatus, clearEntryTimers, t],
  );

  const dismissNotification = useCallback(
    (id: string) => {
      clearEntryTimers(id);
      setNotifications((prev) =>
        prev.flatMap((n) => {
          if (n.id !== id) return [n];
          // Decision items remain in the bell inbox until resolved even when cleared from screen.
          if (n.requiresDecision && !n.resolved) {
            return [{ ...n, onScreen: false }];
          }
          return [];
        }),
      );
    },
    [clearEntryTimers],
  );

  const resolveNotification = useCallback(
    (id: string) => {
      clearEntryTimers(id);
      setNotifications((prev) => prev.filter((n) => n.id !== id));
    },
    [clearEntryTimers],
  );

  const clearScreenNotifications = useCallback(() => {
    setNotifications((prev) =>
      prev.map((n) => (n.onScreen ? { ...n, onScreen: false, read: true } : n)),
    );
  }, []);

  const clearInboxNotifications = useCallback(() => {
    setNotifications((prev) => prev.filter((n) => n.requiresDecision && !n.resolved));
  }, []);

  const markAllNotificationsRead = useCallback(() => {
    setNotifications((prev) => prev.map((n) => (n.read ? n : { ...n, read: true })));
  }, []);

  const markRead = useCallback((id: string) => {
    setNotifications((prev) =>
      prev.map((n) => (n.id === id && !n.read ? { ...n, read: true } : n)),
    );
  }, []);

  const startProgress = useCallback(
    (opts: ProgressNotificationOptions): string =>
      notify({
        id: opts.id,
        title: opts.title,
        body: opts.detail,
        icon: opts.icon ?? 'sync',
        tone: 'info',
        status: 'running',
        progress: opts.progress ?? null,
        countText: opts.countText,
        cancellable: opts.cancellable,
        onCancel: opts.onCancel,
        actions: opts.onOpen
          ? [{ label: t('common.open'), primary: true, onClick: opts.onOpen }]
          : [],
        delayMs: opts.delayMs ?? 320,
      }),
    [notify, t],
  );

  const updateProgress = useCallback(
    (id: string, patch: Partial<Omit<ProgressNotificationOptions, 'id' | 'delayMs'>>) => {
      setNotifications((prev) =>
        prev.map((n) => {
          if (n.id !== id) return n;
          const nextProg = patch.progress !== undefined ? patch.progress : (n.progress ?? null);
          return {
            ...n,
            title: patch.title ?? n.title,
            body: patch.detail !== undefined ? patch.detail : n.body,
            icon: patch.icon ?? n.icon,
            progress: nextProg,
            countText: patch.countText !== undefined ? patch.countText : n.countText,
            cancellable: patch.cancellable !== undefined ? patch.cancellable : n.cancellable,
            onCancel: patch.onCancel ?? n.onCancel,
            etaText: formatEta(n.startedAt, nextProg, t('common.estimating')),
          };
        }),
      );
    },
    [t],
  );

  const completeProgress = useCallback(
    (
      id: string,
      patch: { title: string; detail?: string; icon?: string; onOpen?: () => void },
    ) => {
      clearEntryTimers(id);
      setNotifications((prev) => {
        const target = prev.find((n) => n.id === id);
        if (target && !target.visible) {
          toast(patch.title, {
            tone: 'success',
            icon: patch.icon,
            action: patch.onOpen
              ? { label: t('common.open'), onClick: patch.onOpen }
              : undefined,
          });
          return prev.filter((n) => n.id !== id);
        }
        const actions: NotificationAction[] = patch.onOpen
          ? [{ label: t('common.open'), primary: true, onClick: patch.onOpen }]
          : [];
        return prev.map((n) =>
          n.id === id
            ? {
                ...n,
                status: 'done',
                tone: 'success',
                visible: true,
                onScreen: true,
                title: patch.title,
                body: patch.detail,
                icon: patch.icon ?? 'check',
                progress: 1,
                cancellable: false,
                takingLonger: false,
                etaText: null,
                actions: actions.length > 0 ? actions : n.actions,
              }
            : n,
        );
      });
    },
    [clearEntryTimers, t, toast],
  );

  const failProgress = useCallback(
    (id: string, patch: { title: string; detail?: string; onRetry?: () => void }) => {
      clearEntryTimers(id);
      const retryActions: NotificationAction[] = patch.onRetry
        ? [{ label: t('common.retry'), primary: true, onClick: patch.onRetry }]
        : [];
      setNotifications((prev) => {
        const exists = prev.some((n) => n.id === id);
        if (!exists) {
          return [
            {
              id,
              title: patch.title,
              body: patch.detail,
              icon: 'error_outline',
              tone: 'error',
              createdAt: Date.now(),
              read: false,
              actions: retryActions,
              requiresDecision: true,
              resolved: false,
              onScreen: true,
              visible: true,
              status: 'error',
              startedAt: performance.now(),
            },
            ...prev,
          ];
        }
        return prev.map((n) =>
          n.id === id
            ? {
                ...n,
                status: 'error',
                tone: 'error',
                visible: true,
                onScreen: true,
                requiresDecision: true,
                title: patch.title,
                body: patch.detail,
                cancellable: false,
                takingLonger: false,
                etaText: null,
                actions: retryActions,
              }
            : n,
        );
      });
      announceAlert(patch.detail ? `${patch.title}: ${patch.detail}` : patch.title);
    },
    [announceAlert, clearEntryTimers, t],
  );

  const dismissProgress = useCallback(
    (id: string) => {
      dismissNotification(id);
    },
    [dismissNotification],
  );

  return {
    notifications,
    unreadCount,
    notify,
    dismissNotification,
    resolveNotification,
    clearScreenNotifications,
    clearInboxNotifications,
    markAllNotificationsRead,
    markRead,
    startProgress,
    updateProgress,
    completeProgress,
    failProgress,
    dismissProgress,
  };
}
