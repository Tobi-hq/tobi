/**
 * FeedbackProvider — unified feedback context providing top-center Toasts,
 * stacked Notifications, screen-reader live regions, and the Bell inbox.
 */
import { useCallback, useMemo, useRef, useState, type ReactNode } from 'react';
import { FeedbackContext, type FeedbackApi, type ToastOptions } from './feedbackTypes';
import { NotificationStack } from './NotificationCenter';
import { ToastHost } from './ToastHost';
import { useNotificationController } from './useNotificationController';
import { useToastController } from './useToastController';

export * from './feedbackTypes';
export { maybeSendSystemNotification } from './feedbackHelpers';

/** Root provider mounting `ToastHost`, `NotificationStack`, and ARIA live regions. */
export function FeedbackProvider({ children }: { children: ReactNode }) {
  const [liveStatusText, setLiveStatusText] = useState('');
  const [liveAlertText, setLiveAlertText] = useState('');

  const announceStatus = useCallback((text: string) => {
    setLiveStatusText((prev) => (prev === text ? `${text}\u200B` : text));
  }, []);

  const announceAlert = useCallback((text: string) => {
    setLiveAlertText((prev) => (prev === text ? `${text}\u200B` : text));
  }, []);

  const toastRef = useRef<(message: string, opts?: ToastOptions) => string>(() => '');
  const forwardToast = useCallback(
    (message: string, opts?: ToastOptions) => toastRef.current(message, opts),
    [],
  );

  const notifCtrl = useNotificationController({
    announceStatus,
    announceAlert,
    toast: forwardToast,
  });

  const toastCtrl = useToastController({
    announceStatus,
    notify: notifCtrl.notify,
  });
  toastRef.current = toastCtrl.toast;

  const api = useMemo<FeedbackApi>(
    () => ({
      toast: toastCtrl.toast,
      dismissToast: toastCtrl.dismissToast,
      startToastProgress: toastCtrl.startToastProgress,
      completeToastProgress: toastCtrl.completeToastProgress,
      failToastProgress: toastCtrl.failToastProgress,
      notify: notifCtrl.notify,
      dismissNotification: notifCtrl.dismissNotification,
      resolveNotification: notifCtrl.resolveNotification,
      clearScreenNotifications: notifCtrl.clearScreenNotifications,
      clearInboxNotifications: notifCtrl.clearInboxNotifications,
      markAllNotificationsRead: notifCtrl.markAllNotificationsRead,
      notifications: notifCtrl.notifications,
      unreadCount: notifCtrl.unreadCount,
      startProgress: notifCtrl.startProgress,
      updateProgress: notifCtrl.updateProgress,
      completeProgress: notifCtrl.completeProgress,
      failProgress: notifCtrl.failProgress,
      dismissProgress: notifCtrl.dismissProgress,
    }),
    [notifCtrl, toastCtrl],
  );

  const screenNotifications = useMemo(
    () => notifCtrl.notifications.filter((n) => n.visible && n.onScreen),
    [notifCtrl.notifications],
  );

  return (
    <FeedbackContext.Provider value={api}>
      {children}

      <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">
        {liveStatusText}
      </div>
      <div role="alert" aria-live="assertive" aria-atomic="true" className="sr-only">
        {liveAlertText}
      </div>

      <ToastHost
        toast={toastCtrl.activeToast}
        paused={toastCtrl.toastPaused}
        onPausedChange={toastCtrl.setToastPaused}
        onAction={toastCtrl.handleToastAction}
        onDismiss={toastCtrl.dismissToast}
      />

      <NotificationStack
        items={screenNotifications}
        onDismiss={notifCtrl.dismissNotification}
        onResolve={notifCtrl.resolveNotification}
        onClearScreen={notifCtrl.clearScreenNotifications}
        onMarkRead={notifCtrl.markRead}
      />
    </FeedbackContext.Provider>
  );
}
