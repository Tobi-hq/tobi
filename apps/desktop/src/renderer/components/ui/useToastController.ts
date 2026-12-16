/**
 * useToastController — manages the single active top-center toast pill,
 * pause-on-hover/focus countdown timer, in-place progress morphs, and
 * background-escalation to the notification center.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useI18n } from '../../i18n';
import {
  defaultStatusDuration,
  maybeSendSystemNotification,
  nextFeedbackId,
} from './feedbackHelpers';
import type {
  NotificationAction,
  NotificationOptions,
  ToastEntry,
  ToastOptions,
  ToastProgressOptions,
} from './feedbackTypes';

interface UseToastControllerDeps {
  announceStatus: (text: string) => void;
  notify: (opts: NotificationOptions) => string;
}

/** State and actions for the top-center `ToastHost` pill. */
export function useToastController({ announceStatus, notify }: UseToastControllerDeps) {
  const { t } = useI18n();
  const [activeToast, setActiveToast] = useState<ToastEntry | null>(null);
  const [toastPaused, setToastPaused] = useState(false);

  const remainingMsRef = useRef<number>(0);
  const timerStartedAtRef = useRef<number>(0);
  const toastTimerRef = useRef<number | null>(null);
  const toastEscalationRef = useRef<Map<string, ToastProgressOptions>>(new Map());

  useEffect(() => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    if (!activeToast) return undefined;
    if (activeToast.kind === 'progress' && activeToast.progressStatus === 'running') {
      return undefined;
    }
    if (!Number.isFinite(activeToast.durationMs) || activeToast.durationMs <= 0) {
      return undefined;
    }
    if (toastPaused) {
      const elapsed = performance.now() - timerStartedAtRef.current;
      remainingMsRef.current = Math.max(250, remainingMsRef.current - elapsed);
      return undefined;
    }

    timerStartedAtRef.current = performance.now();
    const waitMs = Math.max(250, remainingMsRef.current);
    const currentId = activeToast.id;
    const currentPhase = activeToast.phase;
    toastTimerRef.current = window.setTimeout(() => {
      toastTimerRef.current = null;
      setActiveToast((cur) =>
        cur && cur.id === currentId && cur.phase === currentPhase ? null : cur,
      );
    }, waitMs);

    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
        toastTimerRef.current = null;
      }
    };
  }, [activeToast, toastPaused]);

  useEffect(() => {
    if (!toastPaused) return undefined;
    const resetPause = () => setToastPaused(false);
    window.addEventListener('blur', resetPause);
    return () => window.removeEventListener('blur', resetPause);
  }, [toastPaused]);

  const dismissToast = useCallback((id?: string) => {
    setActiveToast((cur) => {
      if (!cur) return null;
      if (id && cur.id !== id) return cur;
      return null;
    });
  }, []);

  const toast = useCallback(
    (message: string, opts?: ToastOptions): string => {
      const id = opts?.id ?? nextFeedbackId('toast');
      const kind = opts?.kind ?? (opts?.action ? 'action' : 'status');
      const tone = opts?.tone ?? 'success';
      const durationMs =
        opts?.durationMs ?? (kind === 'action' ? 6000 : defaultStatusDuration(message));

      remainingMsRef.current = durationMs;
      timerStartedAtRef.current = performance.now();
      setToastPaused(false);
      announceStatus(message);
      setActiveToast((cur) => ({
        id,
        kind,
        tone,
        message,
        icon: opts?.icon,
        durationMs,
        action: opts?.action,
        phase: cur && cur.id === id ? cur.phase + 1 : 0,
        sheen: kind === 'status' && tone !== 'error',
        createdAt: performance.now(),
      }));
      return id;
    },
    [announceStatus],
  );

  const startToastProgress = useCallback(
    (opts: ToastProgressOptions): string => {
      const id = opts.id ?? nextFeedbackId('tprog');
      if (opts.escalateOnLeave) {
        toastEscalationRef.current.set(id, opts);
      }
      remainingMsRef.current = 0;
      setToastPaused(false);
      announceStatus(opts.title);
      setActiveToast({
        id,
        kind: 'progress',
        tone: 'info',
        message: opts.title,
        icon: opts.icon,
        durationMs: 0,
        progressStatus: 'running',
        action: opts.action,
        phase: 0,
        sheen: false,
        createdAt: performance.now(),
      });
      return id;
    },
    [announceStatus],
  );

  const completeToastProgress = useCallback(
    (id: string, patch: { title: string; action?: ToastEntry['action']; icon?: string }) => {
      const esc = toastEscalationRef.current.get(id);
      toastEscalationRef.current.delete(id);
      const shouldEscalate =
        Boolean(esc) &&
        typeof document !== 'undefined' &&
        (document.hidden || !document.hasFocus());

      if (shouldEscalate) {
        setActiveToast((cur) => (cur && cur.id === id ? null : cur));
        const actions: NotificationAction[] = [];
        if (patch.action) {
          actions.push({
            label: patch.action.label,
            primary: true,
            onClick: patch.action.onClick,
          });
        } else if (esc?.onLeaveEscalate?.onOpen) {
          actions.push({
            label: t('common.open'),
            primary: true,
            onClick: esc.onLeaveEscalate.onOpen,
          });
        }
        notify({
          id,
          title: patch.title,
          body: esc?.onLeaveEscalate?.detail,
          icon: patch.icon ?? 'check',
          tone: 'success',
          status: 'done',
          actions,
        });
        maybeSendSystemNotification(patch.title, esc?.onLeaveEscalate?.detail, id);
        return;
      }

      const durationMs = 3000;
      remainingMsRef.current = durationMs;
      timerStartedAtRef.current = performance.now();
      setToastPaused(false);
      announceStatus(patch.title);

      setActiveToast((cur) => {
        if (cur && cur.id === id) {
          return {
            ...cur,
            kind: 'progress',
            tone: 'success',
            message: patch.title,
            icon: patch.icon ?? 'check',
            durationMs,
            action: patch.action ?? cur.action,
            progressStatus: 'done',
            phase: cur.phase + 1,
            sheen: true,
            createdAt: performance.now(),
          };
        }
        return {
          id,
          kind: patch.action ? 'action' : 'status',
          tone: 'success',
          message: patch.title,
          icon: patch.icon ?? 'check',
          durationMs,
          action: patch.action,
          phase: 0,
          sheen: true,
          createdAt: performance.now(),
        };
      });
    },
    [announceStatus, notify, t],
  );

  const failToastProgress = useCallback(
    (id: string, patch: { title: string; detail?: string; onRetry?: () => void }) => {
      toastEscalationRef.current.delete(id);
      setActiveToast((cur) => (cur && cur.id === id ? null : cur));
      notify({
        id,
        title: patch.title,
        body: patch.detail,
        tone: 'error',
        status: 'error',
        requiresDecision: true,
        actions: patch.onRetry
          ? [{ label: t('common.retry'), primary: true, onClick: patch.onRetry }]
          : [],
      });
    },
    [notify, t],
  );

  const handleToastAction = useCallback(
    (entry: ToastEntry) => {
      const act = entry.action;
      if (!act) return;
      void Promise.resolve(act.onClick());
      if (!act.afterLabel) {
        setActiveToast((cur) => (cur && cur.id === entry.id ? null : cur));
        return;
      }
      const nextDuration = 1500;
      remainingMsRef.current = nextDuration;
      timerStartedAtRef.current = performance.now();
      setToastPaused(false);
      announceStatus(act.afterLabel);
      setActiveToast((cur) =>
        cur && cur.id === entry.id
          ? {
              ...cur,
              kind: 'status',
              tone: 'success',
              message: act.afterLabel!,
              icon: 'check',
              durationMs: nextDuration,
              action: undefined,
              phase: cur.phase + 1,
              sheen: true,
              createdAt: performance.now(),
            }
          : cur,
      );
    },
    [announceStatus],
  );

  return {
    activeToast,
    toastPaused,
    setToastPaused,
    toast,
    dismissToast,
    startToastProgress,
    completeToastProgress,
    failToastProgress,
    handleToastAction,
  };
}
