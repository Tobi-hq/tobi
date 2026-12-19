/**
 * Root controller hook composing bootstrap, workspace, effects, actions,
 * queue, agents, derived state, commands, and keybindings for `App.tsx`.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CliPathStatus } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import type { PlanDocument } from '../inspector/FilesPanes';
import type { WidgetPayload } from '../../../rpc/protocol';
import { resolveSlotEntries } from '../plugins/PluginSlotHost';
import type { SettingValue } from '../settings/model';
import { useFeedback } from '../ui';
import { buildDesktopCommands } from './buildDesktopCommands';
import {
  UNREAD_THREADS_KEY,
  WORKSPACE_SANDBOX_KEY,
  loadStringRecord,
  normalizeWorkspaceKey,
  persistStringList,
  persistStringRecord,
} from './storage';
import { useAppActions } from './useAppActions';
import { useAppAgents } from './useAppAgents';
import { useAppBootstrap } from './useAppBootstrap';
import { useAppDerived } from './useAppDerived';
import { useAppEffects } from './useAppEffects';
import { useAppKeybindings } from './useAppKeybindings';
import { useAppQueue } from './useAppQueue';
import {
  WEBVIEW_COMPOSER_INSERT_EVENT,
  WEBVIEW_NAVIGATE_THREAD_EVENT,
  WEBVIEW_THEME_OVERRIDDEN_EVENT,
  mergeComposerInsertText,
  type WebviewComposerInsertDetail,
  type WebviewNavigateThreadDetail,
} from '../plugins/sandboxedWebviewHelpers';
import { applyPluginThemeById, loadThemeSnapshot } from '../../state/theme';
import { useAppShellState } from './useAppShellState';
import { useAppWorkspace } from './useAppWorkspace';
import { useSplitPanes } from './useSplitPanes';

/** Wire all desktop application hooks and expose the unified controller state. */
export function useAppController() {
  const s = useAppShellState();
  const { setLocale, t } = useI18n();
  const { toast } = useFeedback();
  const [cliPathStatus, setCliPathStatus] = useState<CliPathStatus | null>(null);
  const visibleThreadIdsRef = useRef<Set<string>>(new Set());
  const secondaryThreadIdRef = useRef<string | null>(null);
  const skipViewHistoryPushRef = useRef(false);
  const pluginRailViewsRef = useRef<ReturnType<typeof resolveSlotEntries>>([]);

  useEffect(() => {
    let active = true;
    const fn = window.tobi?.getCliPathStatus;
    if (!fn) return undefined;
    void fn()
      .then((res) => {
        if (active) setCliPathStatus(res);
      })
      .catch(() => {
        if (active) setCliPathStatus(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const toggleCliPath = useCallback(async () => {
    const latest = (await window.tobi?.getCliPathStatus?.().catch(() => null)) ?? cliPathStatus;
    if (!latest?.supported) return;
    const action = latest.installed
      ? window.tobi?.uninstallCliFromPath
      : window.tobi?.installCliInPath;
    if (!action) return;
    try {
      const res = await action();
      setCliPathStatus(res);
      if (res.cancelled) {
        toast(t('settings.cliPath.cancelledToast'), { tone: 'info' });
      } else if (!res.ok) {
        toast(t('settings.cliPath.failedToast', { error: res.error || 'unknown error' }), {
          tone: 'error',
        });
      } else if (res.installed) {
        toast(t('settings.cliPath.installedToast', { path: res.linkPath }), { tone: 'success' });
      } else {
        toast(t('settings.cliPath.uninstalledToast'), { tone: 'success' });
      }
    } catch (e) {
      toast(
        t('settings.cliPath.failedToast', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    }
  }, [cliPathStatus, t, toast]);

  const bootstrap = useAppBootstrap({
    client: s.client,
    initialSettings: s.initialSettings as Record<string, SettingValue>,
    activeThreadIdRef: s.activeThreadIdRef,
    selectedProviderRef: s.selectedProviderRef,
    transportStatus: s.transportStatus,
    theme: s.theme,
    view: s.view,
    onboarded: s.onboarded,
    pending: s.pending,
    setLocale,
    setTheme: s.setTheme,
    setVimMode: s.setVimMode,
    setSendShortcut: s.setSendShortcut,
    setInspectorKeepAliveLimit: s.setInspectorKeepAliveLimit,
    setTier: s.setTier,
    setLlmAutoApprove: s.setLlmAutoApprove,
    setApproverModelLabel: s.setApproverModelLabel,
    setConnecting: s.setConnecting,
    setTransportStatus: s.setTransportStatus,
    setBanner: s.setBanner,
    setConnectionError: s.setConnectionError,
    setRecentThreads: s.setRecentThreads,
    setRecentWorkspaces: s.setRecentWorkspaces,
    setProviders: s.setProviders,
    setSelectedProvider: s.setSelectedProvider,
    setSelectedModel: s.setSelectedModel,
    setManagedProjects: s.setManagedProjects,
    setSandboxBackends: s.setSandboxBackends,
    setSlotEntries: s.setSlotEntries,
    setSlotConflicts: s.setSlotConflicts,
    setSelectedSandboxBackend: s.setSelectedSandboxBackend,
    setKeybindings: s.setKeybindings,
    setOnboarded: s.setOnboarded,
    setView: s.setView,
  });

  const pluginRailViews = useMemo(
    () => resolveSlotEntries(s.slotEntries, 'workbench.left_rail', 'list'),
    [s.slotEntries],
  );
  pluginRailViewsRef.current = pluginRailViews;

  useEffect(() => {
    if (skipViewHistoryPushRef.current) {
      skipViewHistoryPushRef.current = false;
      return;
    }
    let token: string | null = null;
    if (s.view === 'automations') token = 'view:automations';
    else if (s.view === 'plugins') token = 'view:plugins';
    else if (s.view === 'settings') token = 'view:settings';
    else if (s.view === 'plugin_view' && s.activePluginView) {
      token = `plugin:${s.activePluginView.plugin_id}:${s.activePluginView.view_id}`;
    } else {
      return;
    }
    s.setNavHistory((prev) => {
      if (prev.items[prev.index] === token) return prev;
      const next = prev.items.slice(0, prev.index + 1);
      next.push(token);
      if (next.length > 50) next.shift();
      return { items: next, index: next.length - 1 };
    });
  }, [s.view, s.activePluginView, s.setNavHistory]);

  const statusText = s.connecting
    ? 'connecting…'
    : s.transportStatus.connected
      ? `connected (${s.transportStatus.mode ?? 'spawn'})`
      : s.transportStatus.error
        ? `error: ${s.transportStatus.error}`
        : 'disconnected';

  const workspace = useAppWorkspace({
    client: s.client,
    activeThreadIdRef: s.activeThreadIdRef,
    openThreadRef: s.openThreadRef,
    transportStatus: s.transportStatus,
    ensureConnected: bootstrap.ensureConnected,
    managedProjects: s.managedProjects,
    activeProjectId: s.activeProjectId,
    setActiveProjectId: s.setActiveProjectId,
    activeWorkspaceRoot: s.activeWorkspaceRoot,
    setActiveWorkspaceRoot: s.setActiveWorkspaceRoot,
    tier: s.tier,
    setTier: s.setTier,
    llmAutoApprove: s.llmAutoApprove,
    setLlmAutoApprove: s.setLlmAutoApprove,
    selectedProvider: s.selectedProvider,
    selectedModel: s.selectedModel,
    reasoningEffort: s.reasoningEffort,
    setReasoningEffort: s.setReasoningEffort,
    agentMode: s.agentMode,
    setAgentMode: s.setAgentMode,
    selectedSandboxBackend: s.selectedSandboxBackend,
    navHistory: s.navHistory,
    setNavHistory: s.setNavHistory,
    remoteEndpoint: s.remoteEndpoint,
    remoteToken: s.remoteToken,
    setOpening: s.setOpening,
    setBanner: s.setBanner,
    setRunningBackgroundCount: s.setRunningBackgroundCount,
    setRunningSubagents: s.setRunningSubagents,
    setTelemetry: s.setTelemetry,
    setStream: s.setStream,
    setThread: s.setThread,
    setUnreadThreads: s.setUnreadThreads,
    setRecentWorkspaces: s.setRecentWorkspaces,
    setHiddenWorkspaces: s.setHiddenWorkspaces,
    setView: s.setView,
    setDiffRefresh: s.setDiffRefresh,
    setTasksRefreshToken: s.setTasksRefreshToken,
    setNewConvFocusSeq: s.setNewConvFocusSeq,
    setSettingsProjectKey: s.setSettingsProjectKey,
    setSettingsScope: s.setSettingsScope,
    setSettingsInitialCategory: s.setSettingsInitialCategory,
    setRemoteBusy: s.setRemoteBusy,
    setRemoteError: s.setRemoteError,
    setRemoteModalOpen: s.setRemoteModalOpen,
    setEnv: s.setEnv,
    refreshRecentThreads: bootstrap.refreshRecentThreads,
    refreshProjects: bootstrap.refreshProjects,
    isThreadOpenInSplit: (tid) => secondaryThreadIdRef.current === tid,
    onNavigateViewTarget: (target) => {
      if (target === 'view:automations') {
        skipViewHistoryPushRef.current = true;
        s.setView('automations');
        return true;
      }
      if (target === 'view:plugins') {
        skipViewHistoryPushRef.current = true;
        s.setView('plugins');
        return true;
      }
      if (target === 'view:settings') {
        skipViewHistoryPushRef.current = true;
        s.setView('settings');
        return true;
      }
      if (target.startsWith('plugin:')) {
        const rest = target.slice('plugin:'.length);
        const sep = rest.indexOf(':');
        if (sep > 0) {
          const pluginId = rest.slice(0, sep);
          const viewId = rest.slice(sep + 1);
          const match = pluginRailViewsRef.current.find(
            (v) => v.plugin_id === pluginId && v.view_id === viewId,
          );
          if (match) {
            skipViewHistoryPushRef.current = true;
            s.setActivePluginView(match);
            s.setView('plugin_view');
            return true;
          }
        }
      }
      return false;
    },
  });

  const split = useSplitPanes({
    primaryThreadId: s.thread?.thread_id ?? null,
    setView: s.setView,
    openPrimaryThread: workspace.openThread,
    goNewConversation: workspace.goNewConversation,
    onSecondaryThreadIdSync: (tid) => {
      secondaryThreadIdRef.current = tid;
    },
  });

  secondaryThreadIdRef.current = split.secondaryPane?.threadId ?? null;
  const nextVisible = new Set<string>();
  if (s.thread?.thread_id) nextVisible.add(s.thread.thread_id);
  if (split.secondaryPane?.threadId) nextVisible.add(split.secondaryPane.threadId);
  visibleThreadIdsRef.current = nextVisible;

  const { restartBackend } = useAppEffects({
    client: s.client,
    streamStore: s.streamStore,
    activeThreadIdRef: s.activeThreadIdRef,
    visibleThreadIdsRef,
    openThreadRef: s.openThreadRef,
    thread: s.thread,
    transportStatus: s.transportStatus,
    serverReloadSeq: s.serverReloadSeq,
    applySettingsValues: bootstrap.applySettingsValues,
    setTheme: s.setTheme,
    setTelemetry: s.setTelemetry,
    setThread: s.setThread,
    setTier: s.setTier,
    setSelectedProvider: s.setSelectedProvider,
    setSelectedModel: s.setSelectedModel,
    setReasoningEffort: s.setReasoningEffort,
    setAgentMode: s.setAgentMode,
    setLlmAutoApprove: s.setLlmAutoApprove,
    setDiffRefresh: s.setDiffRefresh,
    setTasksRefreshToken: s.setTasksRefreshToken,
    setTransportStatus: s.setTransportStatus,
    setBanner: s.setBanner,
    setConnectionError: s.setConnectionError,
    setConnecting: s.setConnecting,
    setServerReloadSeq: s.setServerReloadSeq,
    setRestartingServer: s.setRestartingServer,
    setServerCommands: s.setServerCommands,
    markThreadUnread: (tid) => {
      s.setUnreadThreads((prev) => {
        if (prev.includes(tid)) return prev;
        const next = [...prev, tid];
        persistStringList(UNREAD_THREADS_KEY, next);
        return next;
      });
    },
    onOpenThread: (tid) => {
      void s.openThreadRef.current(tid, 0);
    },
    onOpenAutomations: () => s.setView('automations'),
    refreshRecentThreads: bootstrap.refreshRecentThreads,
    refreshProjects: bootstrap.refreshProjects,
    refreshProviders: bootstrap.refreshProviders,
    refreshExtensions: bootstrap.refreshExtensions,
    refreshBackgroundCount: workspace.refreshBackgroundCount,
  });

  const activeDraftScope = s.thread?.thread_id ?? '__new__';
  const prevDraftScopeRef = useRef(activeDraftScope);
  useLayoutEffect(() => {
    s.promptStore.setScope(activeDraftScope);
    if (prevDraftScopeRef.current !== activeDraftScope) {
      prevDraftScopeRef.current = activeDraftScope;
      s.setComposerError(null);
      s.setPendingQuote(null);
    }
  }, [activeDraftScope, s.promptStore, s.setComposerError, s.setPendingQuote]);

  const actions = useAppActions({
    client: s.client,
    streamRef: s.streamRef,
    activeThreadIdRef: s.activeThreadIdRef,
    resolvedWorkspaceRootRef: s.resolvedWorkspaceRootRef,
    thread: s.thread,
    setThread: s.setThread,
    view: s.view,
    setView: s.setView,
    getPrompt: s.promptStore.get,
    setPrompt: s.setPrompt,
    tier: s.tier,
    setTier: s.setTier,
    llmAutoApprove: s.llmAutoApprove,
    setLlmAutoApprove: s.setLlmAutoApprove,
    serverCommands: s.serverCommands,
    setTheme: s.setTheme,
    setVimMode: s.setVimMode,
    setBanner: s.setBanner,
    setComposerError: s.setComposerError,
    pickFolder: workspace.pickFolder,
    openWorkspace: workspace.openWorkspace,
    openThread: workspace.openThread,
    goNewConversation: workspace.goNewConversation,
    refreshExtensions: bootstrap.refreshExtensions,
    refreshRecentThreads: bootstrap.refreshRecentThreads,
    setServerReloadSeq: s.setServerReloadSeq,
    setInspectorOpen: s.setInspectorOpen,
    setInspectorTabRequest: s.setInspectorTabRequest,
    setStream: s.setStream,
    setPluginsFocus: s.setPluginsFocus,
    setSettingsScope: s.setSettingsScope,
    setSettingsProjectKey: s.setSettingsProjectKey,
    setSettingsInitialCategory: s.setSettingsInitialCategory,
    setTelemetry: s.setTelemetry,
    setTelemetryOpen: s.setTelemetryOpen,
    setRemoteError: s.setRemoteError,
    setRemoteModalOpen: s.setRemoteModalOpen,
    openPalette: s.openPalette,
    setDiffRefresh: s.setDiffRefresh,
    setCommandOutputModal: s.setCommandOutputModal,
    setPendingQuote: s.setPendingQuote,
    setThreadComposerFocusSeq: s.setThreadComposerFocusSeq,
    selectedProvider: s.selectedProvider,
    setSelectedProvider: s.setSelectedProvider,
    selectedModel: s.selectedModel,
    setSelectedModel: s.setSelectedModel,
    reasoningEffort: s.reasoningEffort,
    setReasoningEffort: s.setReasoningEffort,
    agentMode: s.agentMode,
    setAgentMode: s.setAgentMode,
    setRecentThreads: s.setRecentThreads,
    setPinnedThreads: s.setPinnedThreads,
    setPinnedProjects: s.setPinnedProjects,
    setUnreadThreads: s.setUnreadThreads,
    setArchivedThreads: s.setArchivedThreads,
    setDeletedThreads: s.setDeletedThreads,
  });

  useEffect(() => {
    s.setComposerError(null);
    s.setPlanDoc(null);
    s.setWidgetDoc(null);
    s.lastAutoOpenedPlanIdRef.current = null;
  }, [s.thread?.thread_id]);

  // Query active thread sandbox enforcement status (or doctor fallback) without blocking thread attach.
  useEffect(() => {
    const tid = s.thread?.thread_id;
    if (!s.transportStatus.connected) return;
    let active = true;
    const req = tid
      ? s.client
          .call('sandbox.session.status', { thread_id: tid })
          .then((res) => res.sandbox_enforcement ?? null)
          .catch(() => null)
      : s.client
          .call('doctor.check', {})
          .then((res) => res.sandbox_enforcement ?? null)
          .catch(() => null);
    void req.then((info) => {
      if (active) s.setSandboxEnforcement(info);
    });
    return () => {
      active = false;
    };
  }, [s.client, s.thread?.thread_id, s.transportStatus.connected]);

  useEffect(() => {
    const approval = s.shell.pendingPlanApproval;
    if (!approval) return;
    s.setPlanDoc({
      title: approval.title || t('plan.reviewTitle'),
      path: approval.plan_file || 'plan.md',
      content: approval.plan,
      approvalId: approval.approval_id,
    });
    if (s.lastAutoOpenedPlanIdRef.current !== approval.approval_id) {
      s.lastAutoOpenedPlanIdRef.current = approval.approval_id;
      actions.openInspectorTab('plan');
    }
  }, [actions, s.shell.pendingPlanApproval, t]);

  const openPlanDoc = useCallback(
    (doc: PlanDocument) => {
      s.setPlanDoc(doc);
      actions.openInspectorTab('plan');
    },
    [actions, s.setPlanDoc],
  );

  const openWidgetDoc = useCallback(
    (widget: WidgetPayload) => {
      s.setWidgetDoc(widget);
      actions.openInspectorTab('widget');
    },
    [actions, s.setWidgetDoc],
  );

  const running =
    s.shell.activeTurn !== null
      ? s.shell.activeTurn.status === 'running'
      : Boolean(s.thread?.active_turn && s.thread.active_turn.status === 'running');

  const queue = useAppQueue({
    thread: s.thread,
    running,
    activeTurn: s.shell.activeTurn,
    pendingPlanApproval: s.shell.pendingPlanApproval,
    pendingQuestion: s.shell.pendingQuestion,
    pendingSecretPrompt: s.shell.pendingSecretPrompt,
    pendingApprovals: s.pending,
    sendTurn: actions.sendTurn,
    cancelTurn: actions.cancelTurn,
    setThreadComposerFocusSeq: s.setThreadComposerFocusSeq,
  });

  // Handle plugin WebView `tobi:navigate_thread` and `tobi:composer:insert` bridge events.
  useEffect(() => {
    const onNavigateThread = (event: Event) => {
      const detail = (event as CustomEvent<WebviewNavigateThreadDetail>).detail;
      const tid = detail?.threadId?.trim();
      if (!tid) return;
      s.setView('conversation');
      void s.openThreadRef.current(tid, 0);
    };
    const onComposerInsert = (event: Event) => {
      const detail = (event as CustomEvent<WebviewComposerInsertDetail>).detail;
      if (!detail || typeof detail.text !== 'string' || !detail.text) return;
      const nextText = mergeComposerInsertText(s.promptStore.get(), detail.text, detail.mode);
      s.promptStore.set(nextText);
      queue.applyComposerDraft(nextText);
    };
    const onThemeOverridden = () => {
      const currentThemeId = loadThemeSnapshot()?.themeId ?? null;
      void applyPluginThemeById(s.client, currentThemeId, s.setTheme).catch(() => undefined);
    };
    window.addEventListener(WEBVIEW_NAVIGATE_THREAD_EVENT, onNavigateThread);
    window.addEventListener(WEBVIEW_COMPOSER_INSERT_EVENT, onComposerInsert);
    window.addEventListener(WEBVIEW_THEME_OVERRIDDEN_EVENT, onThemeOverridden);
    return () => {
      window.removeEventListener(WEBVIEW_NAVIGATE_THREAD_EVENT, onNavigateThread);
      window.removeEventListener(WEBVIEW_COMPOSER_INSERT_EVENT, onComposerInsert);
      window.removeEventListener(WEBVIEW_THEME_OVERRIDDEN_EVENT, onThemeOverridden);
    };
  }, [queue.applyComposerDraft, s.client, s.openThreadRef, s.promptStore, s.setTheme, s.setView]);

  const agents = useAppAgents({
    client: s.client,
    thread: s.thread,
    recentThreads: s.recentThreads,
    running,
    activeTurnId: s.shell.activeTurn?.turn_id,
    cancelTurn: actions.cancelTurn,
    resumeThread: workspace.resumeThread,
    openInspectorTab: actions.openInspectorTab,
    refreshRecentThreads: bootstrap.refreshRecentThreads,
    refreshBackgroundCount: workspace.refreshBackgroundCount,
    setTasksRefreshToken: s.setTasksRefreshToken,
  });

  const derived = useAppDerived({
    client: s.client,
    shell: s.shell,
    pending: s.pending,
    running,
    telemetry: s.telemetry,
    hiddenWorkspaces: s.hiddenWorkspaces,
    archivedThreads: s.archivedThreads,
    deletedThreads: s.deletedThreads,
    recentWorkspaces: s.recentWorkspaces,
    recentThreads: s.recentThreads,
    managedProjects: s.managedProjects,
    activeProjectId: s.activeProjectId,
    activeWorkspaceRoot: s.activeWorkspaceRoot,
    resolvedWorkspaceRootRef: s.resolvedWorkspaceRootRef,
    thread: s.thread,
    view: s.view,
    transportStatus: s.transportStatus,
    resumeThread: workspace.resumeThread,
    setView: s.setView,
    setThreadComposerFocusSeq: s.setThreadComposerFocusSeq,
    setNewConvFocusSeq: s.setNewConvFocusSeq,
    setBanner: s.setBanner,
  });

  const desktopCommands = useMemo(
    () =>
      buildDesktopCommands({
        t,
        thread: s.thread,
        view: s.view,
        pinnedThreads: s.pinnedThreads,
        keybindings: s.keybindings,
        transportStatus: s.transportStatus,
        setFolderCollapseCmd: s.setFolderCollapseCmd,
        selectRelativeThread: derived.selectRelativeThread,
        goBack: workspace.goBack,
        goForward: workspace.goForward,
        goNewConversation: workspace.goNewConversation,
        focusActiveComposer: derived.focusActiveComposer,
        setRailCollapsed: s.setRailCollapsed,
        setView: s.setView,
        setInspectorOpen: s.setInspectorOpen,
        setSettingsScope: s.setSettingsScope,
        setSettingsProjectKey: s.setSettingsProjectKey,
        setSettingsInitialCategory: s.setSettingsInitialCategory,
        setTheme: s.setTheme,
        setRemoteError: s.setRemoteError,
        setRemoteModalOpen: s.setRemoteModalOpen,
        restartBackend,
        downloadDiagnostics: derived.downloadDiagnostics,
        openInspectorTab: actions.openInspectorTab,
        togglePinThread: actions.togglePinThread,
        toggleUnreadThread: actions.toggleUnreadThread,
        archiveThread: actions.archiveThread,
        cliPathStatus,
        toggleCliPath,
      }),
    [
      actions.archiveThread,
      actions.openInspectorTab,
      actions.togglePinThread,
      actions.toggleUnreadThread,
      cliPathStatus,
      derived.downloadDiagnostics,
      derived.focusActiveComposer,
      derived.selectRelativeThread,
      restartBackend,
      s.keybindings,
      s.pinnedThreads,
      s.thread,
      s.transportStatus,
      s.view,
      t,
      toggleCliPath,
      workspace.goBack,
      workspace.goForward,
      workspace.goNewConversation,
    ],
  );

  useAppKeybindings({
    keybindings: s.keybindings,
    openPalette: s.openPalette,
    setRailCollapsed: s.setRailCollapsed,
    setInspectorOpen: s.setInspectorOpen,
    view: s.view,
    setView: s.setView,
    setSettingsScope: s.setSettingsScope,
    setSettingsProjectKey: s.setSettingsProjectKey,
    setSettingsInitialCategory: s.setSettingsInitialCategory,
    goNewConversation: workspace.goNewConversation,
    goBack: workspace.goBack,
    goForward: workspace.goForward,
    selectRelativeThread: derived.selectRelativeThread,
    thread: s.thread,
    paletteOpen: s.paletteOpen,
    openInspectorTab: actions.openInspectorTab,
    togglePinThread: actions.togglePinThread,
    archiveThread: actions.archiveThread,
    handleZoom: bootstrap.handleZoom,
    onSplitRight: () => split.splitRight(derived.resolvedWorkspaceRoot || s.activeWorkspaceRoot || undefined),
    onSplitDown: () => split.splitDown(derived.resolvedWorkspaceRoot || s.activeWorkspaceRoot || undefined),
  });

  // Auto-select per-workspace sandbox backend from local memory or `<project>/.tobi/config.toml` `[sandbox]`.
  const activeWsForSandbox = derived.resolvedWorkspaceRoot || s.activeWorkspaceRoot || '';
  const hydratedSandboxWsRef = useRef<string | null>(null);
  useEffect(() => {
    const ws = activeWsForSandbox.trim();
    if (!ws) return;
    const key = normalizeWorkspaceKey(ws);
    if (hydratedSandboxWsRef.current === key) return;
    hydratedSandboxWsRef.current = key;
    const savedMap = loadStringRecord(WORKSPACE_SANDBOX_KEY);
    const saved = savedMap[key];
    let cancelled = false;
    void s.client
      .call('sandbox.backend.list', { workspace_root: ws })
      .then((res) => {
        if (cancelled) return;
        const available = new Set((res.backends ?? []).map((b) => b.backend_id));
        const cfgDefault = res.default_backend;
        if (saved && available.has(saved)) {
          s.setSelectedSandboxBackend(saved);
        } else if (cfgDefault && available.has(cfgDefault)) {
          s.setSelectedSandboxBackend(cfgDefault);
        } else if (!saved && !cfgDefault && available.has('local-os')) {
          s.setSelectedSandboxBackend('local-os');
        }
      })
      .catch(() => {
        if (!cancelled && saved) s.setSelectedSandboxBackend(saved);
      });
    return () => {
      cancelled = true;
    };
  }, [activeWsForSandbox, s.client, s.setSelectedSandboxBackend]);

  useEffect(() => {
    const ws = activeWsForSandbox.trim();
    const backend = s.selectedSandboxBackend;
    if (!ws || !backend) return;
    const key = normalizeWorkspaceKey(ws);
    if (hydratedSandboxWsRef.current !== key) return;
    const savedMap = loadStringRecord(WORKSPACE_SANDBOX_KEY);
    if (savedMap[key] !== backend) {
      persistStringRecord(WORKSPACE_SANDBOX_KEY, { ...savedMap, [key]: backend });
    }
  }, [activeWsForSandbox, s.selectedSandboxBackend]);

  const sendWidgetPrompt = useCallback(
    (text: string) => {
      const clean = text.trim();
      if (!clean) return;
      if (running) {
        queue.enqueueMessage(clean);
      } else {
        void actions.sendTurn(clean);
      }
    },
    [actions, queue, running],
  );

  return {
    s,
    bootstrap,
    workspace,
    actions,
    queue,
    agents,
    derived,
    split,
    pluginRailViews,
    statusText,
    restartBackend,
    openPlanDoc,
    openWidgetDoc,
    sendWidgetPrompt,
    running,
    desktopCommands,
  };
}
