/**
 * Root transport lifecycle, batched `thread.event` routing, focus refresh, and
 * slash-command catalog synchronization hook for `App.tsx`.
 *
 * Routes active-thread events directly into `StreamStore` (`enqueueEvents`)
 * so `item.delta` bursts never trigger React `setState` re-renders on `App`.
 */
import { useEffect, useRef, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type { CommandDescriptor, Effort, Telemetry, Thread, ThreadEventParams } from '../../../rpc/protocol';
import { parseTelemetry } from '../../../rpc/parse.mjs';
import { useI18n } from '../../i18n';
import type { StreamStore } from '../../state/stream';
import { applyPluginThemeById, loadThemeSnapshot } from '../../state/theme';
import { flagsToAgentMode, policiesToTier, type AgentMode, type SecurityTier } from '../Composer';
import { pullSettings, type SettingValue } from '../settings/model';
import { maybeSendSystemNotification, useFeedback } from '../ui';
import type { Theme } from './storage';
import { useBackendReloadEffect } from './useBackendReloadEffect';

export interface UseAppEffectsParams {
  client: TobiRpcClient;
  streamStore: StreamStore;
  activeThreadIdRef: MutableRefObject<string | null>;
  visibleThreadIdsRef?: MutableRefObject<Set<string>>;
  openThreadRef: MutableRefObject<(threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>>;
  thread: Thread | null;
  transportStatus: TransportStatus;
  serverReloadSeq: number;
  applySettingsValues: (vals: Record<string, SettingValue>) => void;
  setTheme: Dispatch<SetStateAction<Theme>>;
  setTelemetry: Dispatch<SetStateAction<Telemetry | null>>;
  setThread: Dispatch<SetStateAction<Thread | null>>;
  setTier?: Dispatch<SetStateAction<SecurityTier>>;
  setSelectedProvider?: Dispatch<SetStateAction<string | undefined>>;
  setSelectedModel?: Dispatch<SetStateAction<string | undefined>>;
  setReasoningEffort?: Dispatch<SetStateAction<Effort | 'default'>>;
  setAgentMode?: Dispatch<SetStateAction<AgentMode>>;
  setLlmAutoApprove?: Dispatch<SetStateAction<boolean>>;
  setDiffRefresh: Dispatch<SetStateAction<number>>;
  setTasksRefreshToken: Dispatch<SetStateAction<number>>;
  setTransportStatus: Dispatch<SetStateAction<TransportStatus>>;
  setBanner: Dispatch<SetStateAction<string | null>>;
  setConnectionError: Dispatch<SetStateAction<string | null>>;
  setConnecting: Dispatch<SetStateAction<boolean>>;
  setServerReloadSeq: Dispatch<SetStateAction<number>>;
  setRestartingServer: Dispatch<SetStateAction<boolean>>;
  setServerCommands: Dispatch<SetStateAction<CommandDescriptor[]>>;
  markThreadUnread?: (threadId: string) => void;
  onOpenThread?: (threadId: string) => void;
  onOpenAutomations?: () => void;
  refreshRecentThreads: () => Promise<void>;
  refreshProjects: () => Promise<void>;
  refreshProviders: () => Promise<void>;
  refreshExtensions: () => Promise<void>;
  refreshBackgroundCount: (tid?: string | null) => Promise<void>;
}

/** Connect to the RPC server and route live event batches into `StreamStore`. */
export function useAppEffects({
  client,
  streamStore,
  activeThreadIdRef,
  visibleThreadIdsRef,
  openThreadRef,
  thread,
  transportStatus,
  serverReloadSeq,
  applySettingsValues,
  setTheme,
  setTelemetry,
  setThread,
  setTier,
  setSelectedProvider,
  setSelectedModel,
  setReasoningEffort,
  setAgentMode,
  setLlmAutoApprove,
  setDiffRefresh,
  setTasksRefreshToken,
  setTransportStatus,
  setBanner: _setBanner,
  setConnectionError,
  setConnecting,
  setServerReloadSeq,
  setRestartingServer,
  setServerCommands,
  markThreadUnread,
  onOpenThread,
  onOpenAutomations,
  refreshRecentThreads,
  refreshProjects,
  refreshProviders,
  refreshExtensions,
  refreshBackgroundCount,
}: UseAppEffectsParams) {
  const { t } = useI18n();
  const { notify, resolveNotification } = useFeedback();
  const markThreadUnreadRef = useRef(markThreadUnread);
  markThreadUnreadRef.current = markThreadUnread;
  const onOpenThreadRef = useRef(onOpenThread);
  onOpenThreadRef.current = onOpenThread;
  const onOpenAutomationsRef = useRef(onOpenAutomations);
  onOpenAutomationsRef.current = onOpenAutomations;

  const { restartBackend, restartBackendRef } = useBackendReloadEffect({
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
  });

  useEffect(() => {
    let active = true;
    client.start();

    const handleBackgroundEvent = (evt: ThreadEventParams) => {
      if (evt.event !== 'turn.completed' && evt.event !== 'turn.failed') return;
      const isFailed = evt.event === 'turn.failed';
      markThreadUnreadRef.current?.(evt.thread_id);
      void refreshRecentThreads();
      const title = isFailed ? t('notifications.threadFailed') : t('notifications.threadCompleted');
      const body =
        typeof (evt.payload as Record<string, unknown>)?.error === 'string'
          ? String((evt.payload as Record<string, unknown>).error)
          : undefined;
      notify({
        id: `thread-done:${evt.thread_id}`,
        title,
        body,
        icon: isFailed ? 'error_outline' : 'chat_bubble_outline',
        tone: isFailed ? 'error' : 'success',
        actions: onOpenThreadRef.current
          ? [{ label: t('notifications.openThread'), primary: true, onClick: () => onOpenThreadRef.current?.(evt.thread_id) }]
          : [],
      });
      maybeSendSystemNotification(title, body, `thread-done:${evt.thread_id}`);
    };

    const handleLifecycleSideEffects = (evt: ThreadEventParams) => {
      if (evt.event === 'item.delta') return;
      const p = evt.payload as Record<string, unknown>;

      if (evt.event === 'item.completed' || evt.event === 'item.started') {
        const rawItem = (p.item as Record<string, unknown> | undefined) ?? p;
        if (rawItem.kind === 'telemetry' && rawItem.telemetry) {
          try {
            setTelemetry(parseTelemetry(rawItem.telemetry));
          } catch {
            /* ignore malformed telemetry */
          }
        }
        return;
      }

      if (evt.event === 'turn.started') {
        void refreshRecentThreads();
        void refreshBackgroundCount(evt.thread_id);
        return;
      }
      if (
        evt.event === 'turn.completed' ||
        evt.event === 'turn.cancelled' ||
        evt.event === 'turn.failed' ||
        evt.event === 'error'
      ) {
        setDiffRefresh((n) => n + 1);
        setTasksRefreshToken((n) => n + 1);
        void refreshBackgroundCount(evt.thread_id);
        void refreshRecentThreads();
        return;
      }
      if (evt.event === 'task.updated' || evt.event === 'subagent.updated' || evt.event === 'swarm.message') {
        setTasksRefreshToken((n) => n + 1);
        void refreshBackgroundCount(evt.thread_id);
        return;
      }
      if (evt.event === 'thread.renamed') {
        const newTitle = p.title;
        if (typeof newTitle === 'string') {
          setThread((prev) => (prev ? { ...prev, title: newTitle } : prev));
        }
        void refreshRecentThreads();
        return;
      }
      if (evt.event === 'thread.configured') {
        const settings = p.settings;
        if (settings && typeof settings === 'object') {
          const s = settings as Record<string, unknown>;
          const hasPm = typeof s.plan_mode === 'boolean';
          const hasGm = typeof s.goal_mode === 'boolean';
          if (hasPm || hasGm) {
            setThread((prev) => {
              if (!prev || prev.thread_id !== evt.thread_id) return prev;
              const nextPm = hasPm ? (s.plan_mode as boolean) : Boolean(prev.plan_mode);
              const nextGm = hasGm ? (s.goal_mode as boolean) : Boolean(prev.goal_mode);
              setAgentMode?.(flagsToAgentMode(nextPm, nextGm));
              return { ...prev, plan_mode: nextPm, goal_mode: nextGm };
            });
            if (!activeThreadIdRef.current) {
              setAgentMode?.(
                flagsToAgentMode(
                  hasPm ? (s.plan_mode as boolean) : false,
                  hasGm ? (s.goal_mode as boolean) : false,
                ),
              );
            }
          }
          const la = s.llm_auto_approve;
          if (typeof la === 'boolean') {
            setLlmAutoApprove?.(la);
            setThread((prev) =>
              prev && prev.thread_id === evt.thread_id ? { ...prev, llm_auto_approve: la } : prev,
            );
          }
          const hasProvider = typeof s.provider === 'string';
          const hasModel = typeof s.model === 'string';
          if (hasProvider) setSelectedProvider?.(s.provider as string);
          if (hasModel) setSelectedModel?.(s.model as string);
          if (hasProvider || hasModel) {
            setThread((prev) => {
              if (!prev || prev.thread_id !== evt.thread_id) return prev;
              return {
                ...prev,
                ...(hasProvider ? { provider: s.provider as string } : {}),
                ...(hasModel ? { model: s.model as string } : {}),
              };
            });
          }
          const hasSandbox = typeof s.sandbox_policy === 'string';
          const hasApproval = typeof s.approval_policy === 'string';
          if (hasSandbox || hasApproval) {
            setThread((prev) => {
              if (!prev || prev.thread_id !== evt.thread_id) return prev;
              const nextSandbox = hasSandbox
                ? (s.sandbox_policy as Thread['sandbox_policy'])
                : prev.sandbox_policy;
              const nextApproval = hasApproval
                ? (s.approval_policy as Thread['approval_policy'])
                : prev.approval_policy;
              setTier?.(policiesToTier(nextSandbox, nextApproval));
              return { ...prev, sandbox_policy: nextSandbox, approval_policy: nextApproval };
            });
          }
          if (typeof s.reasoning_effort === 'string' || s.reasoning_effort === null) {
            const rawEff = s.reasoning_effort as Effort | 'default' | '' | null;
            const nextEffState: Effort | 'default' = !rawEff || rawEff === 'default' ? 'default' : rawEff;
            const nextThreadEff: Effort | null = !rawEff || rawEff === 'default' ? null : rawEff;
            setReasoningEffort?.(nextEffState);
            setThread((prev) =>
              prev && prev.thread_id === evt.thread_id ? { ...prev, reasoning_effort: nextThreadEff } : prev,
            );
          }
        }
        return;
      }
      if (evt.event === 'plan.mode_changed') {
        const pm = p.plan_mode;
        if (typeof pm === 'boolean') {
          if (pm) {
            setAgentMode?.('plan');
            setThread((prev) => (prev ? { ...prev, plan_mode: true, goal_mode: false } : prev));
          } else {
            setAgentMode?.((cur) => (cur === 'plan' ? 'normal' : cur));
            setThread((prev) => (prev ? { ...prev, plan_mode: false } : prev));
          }
        }
        return;
      }
      if (evt.event === 'thread.rolled_back') {
        setDiffRefresh((n) => n + 1);
        void refreshRecentThreads();
      }
    };

    const unsub = client.onThreadEventBatch((events) => {
      const activeTid = activeThreadIdRef.current;
      const activeBatch: ThreadEventParams[] = [];
      for (let i = 0; i < events.length; i += 1) {
        const evt = events[i];
        if (evt.thread_id !== activeTid) {
          if (!visibleThreadIdsRef?.current.has(evt.thread_id)) {
            handleBackgroundEvent(evt);
          }
        } else {
          activeBatch.push(evt);
        }
      }
      if (activeBatch.length > 0) {
        streamStore.enqueueEvents(activeBatch);
        for (let i = 0; i < activeBatch.length; i += 1) {
          handleLifecycleSideEffects(activeBatch[i]);
        }
      }
    });

    const unsubAuto = client.onNotification((msg) => {
      if (
        msg.method === 'automation.run.started' ||
        msg.method === 'automation.run.completed' ||
        msg.method === 'thread.created' ||
        msg.method === 'thread.updated' ||
        msg.method === 'thread.deleted'
      ) {
        void refreshRecentThreads();
        void refreshBackgroundCount();
      }
      if (msg.method === 'thread.reloaded') {
        const p = msg.params && typeof msg.params === 'object' ? (msg.params as Record<string, unknown>) : {};
        const oldId = typeof p.old_thread_id === 'string' ? p.old_thread_id : '';
        const newId = typeof p.new_thread_id === 'string' ? p.new_thread_id : '';
        void refreshRecentThreads();
        void refreshExtensions();
        if (newId && oldId && activeThreadIdRef.current === oldId) {
          onOpenThreadRef.current?.(newId);
        }
      }
      if (msg.method === 'theme.saved' || msg.method === 'theme.updated') {
        const p = msg.params && typeof msg.params === 'object' ? (msg.params as Record<string, unknown>) : {};
        const activeThemeId = loadThemeSnapshot()?.themeId;
        if (activeThemeId) {
          const singleId = typeof p.theme_id === 'string' ? p.theme_id : '';
          const changedIds = Array.isArray(p.changed_theme_ids)
            ? p.changed_theme_ids.filter((x): x is string => typeof x === 'string')
            : [];
          const matchesActive =
            (singleId && singleId === activeThemeId) ||
            changedIds.includes(activeThemeId) ||
            (!singleId && changedIds.length === 0);
          if (matchesActive) {
            void applyPluginThemeById(client, activeThemeId, setTheme).catch(() => undefined);
          }
        }
      }
      if (
        msg.method === 'subagent.updated' ||
        msg.method === 'swarm.message' ||
        msg.method === 'approval.updated'
      ) {
        setTasksRefreshToken((n) => n + 1);
        void refreshBackgroundCount();
      }
      if (msg.method === 'automation.run.completed') {
        const p = msg.params && typeof msg.params === 'object' ? (msg.params as Record<string, unknown>) : {};
        const runId = typeof p.run_id === 'string' ? p.run_id : '';
        const name =
          (typeof p.automation_name === 'string' && p.automation_name.trim()) ||
          (typeof p.name === 'string' && p.name.trim()) ||
          (typeof p.automation_id === 'string' && p.automation_id.trim()) ||
          undefined;
        const failed = p.status === 'failed' || p.status === 'error';
        const title = t('notifications.automationCompleted');
        notify({
          id: `auto-run:${runId || Date.now()}`,
          title,
          body: name,
          icon: failed ? 'error_outline' : 'bolt',
          tone: failed ? 'error' : 'success',
          actions: onOpenAutomationsRef.current
            ? [{ label: t('notifications.automationAction'), primary: true, onClick: () => onOpenAutomationsRef.current?.() }]
            : [],
        });
        maybeSendSystemNotification(title, name, `auto-run:${runId}`);
      }
    });

    void (async () => {
      try {
        const current = await window.tobi.getStatus();
        const finalStatus = current.connected ? current : await window.tobi.connect({});
        if (!active) return;
        setTransportStatus(finalStatus);
        if (!finalStatus.connected) {
          const errMsg = finalStatus.error ?? 'transport not connected';
          setConnectionError(`Could not reach tobi-app-server: ${errMsg}`);
          notify({
            id: 'backend-disconnected',
            title: t('notifications.backendDisconnected'),
            body: errMsg,
            icon: 'cloud_off',
            tone: 'error',
            requiresDecision: true,
            actions: [{ label: t('notifications.reconnect'), primary: true, onClick: () => void restartBackendRef.current() }],
          });
        } else {
          setConnectionError(null);
          resolveNotification('backend-disconnected');
          await Promise.all([
            refreshRecentThreads(),
            refreshProjects(),
            refreshProviders(),
            refreshExtensions(),
            refreshBackgroundCount(),
          ]);
          const pulled = await pullSettings(client, 'user');
          if (active) {
            applySettingsValues(pulled);
            const activeThemeId =
              typeof pulled['ui.theme_id'] === 'string' && pulled['ui.theme_id'].trim()
                ? pulled['ui.theme_id'].trim()
                : null;
            void applyPluginThemeById(client, activeThemeId, setTheme).catch(() => undefined);
          }
        }
      } catch (e) {
        if (!active) return;
        const msg = e instanceof Error ? e.message : String(e);
        setTransportStatus({ connected: false, error: msg });
        setConnectionError(`Could not reach tobi-app-server: ${msg}`);
        notify({
          id: 'backend-disconnected',
          title: t('notifications.backendDisconnected'),
          body: msg,
          icon: 'cloud_off',
          tone: 'error',
          requiresDecision: true,
          actions: [{ label: t('notifications.reconnect'), primary: true, onClick: () => void restartBackendRef.current() }],
        });
      } finally {
        if (active) setConnecting(false);
      }
    })();

    return () => {
      active = false;
      unsub();
      unsubAuto();
      client.stop();
    };
  }, [
    activeThreadIdRef,
    applySettingsValues,
    client,
    notify,
    refreshBackgroundCount,
    refreshExtensions,
    refreshProjects,
    refreshProviders,
    refreshRecentThreads,
    resolveNotification,
    restartBackendRef,
    setConnecting,
    setConnectionError,
    setDiffRefresh,
    setLlmAutoApprove,
    setAgentMode,
    setReasoningEffort,
    setSelectedModel,
    setSelectedProvider,
    setTasksRefreshToken,
    setTelemetry,
    setTheme,
    setThread,
    setTier,
    setTransportStatus,
    streamStore,
    t,
  ]);

  const lastFocusRefreshRef = useRef(0);
  useEffect(() => {
    if (!transportStatus.connected) return;
    const onFocusOrVisible = () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - lastFocusRefreshRef.current < 1500) return;
      lastFocusRefreshRef.current = now;
      void refreshRecentThreads();
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    return () => {
      window.removeEventListener('focus', onFocusOrVisible);
      document.removeEventListener('visibilitychange', onFocusOrVisible);
    };
  }, [refreshRecentThreads, transportStatus.connected]);

  useEffect(() => {
    if (!transportStatus.connected) return;
    let active = true;
    const tid = thread?.thread_id;
    void client
      .call('command.list', tid ? { thread_id: tid } : {})
      .then((res) => {
        if (!active) return;
        setServerCommands(Array.isArray(res) ? res : (res.commands ?? []));
      })
      .catch(() => {
        /* ignore transient command.list errors */
      });
    return () => {
      active = false;
    };
  }, [client, serverReloadSeq, setServerCommands, thread?.thread_id, transportStatus.connected]);

  return { restartBackend };
}
