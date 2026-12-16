/**
 * Backend hot-reload & manual server-restart synchronization hook for `App.tsx`.
 *
 * Extracted from `useAppEffects.ts` so transport reload handling stays concise.
 */
import { useCallback, useEffect, useRef, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TransportStatus } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { useFeedback } from '../ui';

export interface UseBackendReloadEffectParams {
  activeThreadIdRef: MutableRefObject<string | null>;
  openThreadRef: MutableRefObject<(threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>>;
  setTransportStatus: Dispatch<SetStateAction<TransportStatus>>;
  setConnectionError: Dispatch<SetStateAction<string | null>>;
  setServerReloadSeq: Dispatch<SetStateAction<number>>;
  setRestartingServer: Dispatch<SetStateAction<boolean>>;
  refreshRecentThreads: () => Promise<void>;
  refreshProjects: () => Promise<void>;
  refreshProviders: () => Promise<void>;
  refreshExtensions: () => Promise<void>;
  refreshBackgroundCount: (tid?: string | null) => Promise<void>;
}

/** Subscribe to main-process reload events and expose `restartBackend()`. */
export function useBackendReloadEffect({
  activeThreadIdRef,
  openThreadRef,
  setTransportStatus,
  setConnectionError,
  setServerReloadSeq,
  setRestartingServer,
  refreshRecentThreads,
  refreshProjects,
  refreshProviders,
  refreshExtensions,
  refreshBackgroundCount,
}: UseBackendReloadEffectParams) {
  const { t } = useI18n();
  const {
    toast,
    notify,
    resolveNotification,
    startToastProgress,
    completeToastProgress,
    failToastProgress,
  } = useFeedback();

  const manualRestartInFlightRef = useRef(false);
  const restartBackendRef = useRef<() => Promise<void>>(() => Promise.resolve());

  const restartBackend = useCallback(async () => {
    if (typeof window.tobi?.restartServer !== 'function') return;
    setRestartingServer(true);
    manualRestartInFlightRef.current = true;
    const progId = startToastProgress({
      id: 'restart-backend',
      title: t('server.restarting'),
      icon: 'restart_alt',
    });
    try {
      const nextStatus = await window.tobi.restartServer();
      setTransportStatus(nextStatus);
      if (!nextStatus.connected) {
        throw new Error(nextStatus.error || 'Server did not reconnect');
      }
      setConnectionError(null);
      resolveNotification('backend-disconnected');
      completeToastProgress(progId, { title: t('server.reloadedManual') });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setConnectionError(`Backend restart failed: ${msg}`);
      failToastProgress(progId, {
        title: t('server.restartBackend'),
        detail: msg,
        onRetry: () => void restartBackend(),
      });
    } finally {
      manualRestartInFlightRef.current = false;
      setRestartingServer(false);
    }
  }, [
    completeToastProgress,
    failToastProgress,
    resolveNotification,
    setConnectionError,
    setRestartingServer,
    setTransportStatus,
    startToastProgress,
    t,
  ]);
  restartBackendRef.current = restartBackend;

  useEffect(() => {
    const unsubReload = window.tobi?.onServerReloaded?.((evt) => {
      setTransportStatus(evt.status);
      if (!evt.status.connected) {
        if (evt.status.error) {
          const msg = `tobi-app-server restart failed: ${evt.status.error}`;
          setConnectionError(msg);
          notify({
            id: 'backend-disconnected',
            title: t('notifications.backendDisconnected'),
            body: evt.status.error,
            icon: 'cloud_off',
            tone: 'error',
            requiresDecision: true,
            actions: [
              {
                label: t('notifications.reconnect'),
                primary: true,
                onClick: () => void restartBackendRef.current(),
              },
            ],
          });
        }
        return;
      }
      setConnectionError(null);
      resolveNotification('backend-disconnected');
      setServerReloadSeq((n) => n + 1);
      void refreshRecentThreads();
      void refreshProjects();
      void refreshProviders();
      void refreshExtensions();
      void refreshBackgroundCount();
      const curTid = activeThreadIdRef.current;
      if (curTid) {
        void openThreadRef.current(curTid, 0, false).catch((e) => {
          notify({
            id: `reattach:${curTid}`,
            title: 'Re-attach after backend reload failed',
            body: e instanceof Error ? e.message : String(e),
            tone: 'error',
            status: 'error',
            actions: [
              {
                label: t('common.retry'),
                primary: true,
                onClick: () => void openThreadRef.current(curTid, 0, false),
              },
            ],
          });
        });
      }
      if (evt.reason === 'watch') {
        toast(
          evt.file ? t('server.reloadedWatch', { file: evt.file }) : t('server.reloadedManual'),
          { tone: 'info' },
        );
      } else if (!manualRestartInFlightRef.current) {
        toast(t('server.reloadedManual'), { tone: 'success' });
      }
    });
    return () => {
      unsubReload?.();
    };
  }, [
    activeThreadIdRef,
    notify,
    openThreadRef,
    refreshBackgroundCount,
    refreshExtensions,
    refreshProjects,
    refreshProviders,
    refreshRecentThreads,
    resolveNotification,
    setConnectionError,
    setServerReloadSeq,
    setTransportStatus,
    t,
    toast,
  ]);

  return { restartBackend, restartBackendRef };
}
