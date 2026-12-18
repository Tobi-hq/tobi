/**
 * Root UI and session state container hook for `App.tsx`.
 *
 * Isolates `StreamStore` (`useStreamShell`) and `streamRef` synchronization so
 * high-frequency `rows` mutations never re-render `App`.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type SetStateAction } from 'react';
import { TobiRpcClient, type TransportStatus } from '../../../rpc/client';
import type {
  CommandDescriptor,
  CommandExecuteResult,
  Effort,
  PluginUiViewDescriptor,
  ProjectSummary,
  ProviderSummary,
  SandboxBackendInfo,
  SandboxEnforcementInfo,
  SlotConflict,
  SubagentRunRecord,
  Telemetry,
  Thread,
  ThreadSummary,
  WidgetPayload,
} from '../../../rpc/protocol';
import { createStreamStore, useStreamShell, type StreamState } from '../../state/stream';
import { loadKeybindings, type KeybindingMap } from '../../state/keybindings';
import { loadThemeSnapshot } from '../../state/theme';
import type { PaletteScope } from '../CommandPalette';
import type { AgentMode, ExecEnv, SecurityTier } from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import type { PlanDocument } from '../inspector/FilesPanes';
import type { NavView } from '../LeftRail';
import { loadLocalSettings, type SettingsCategory, type SettingsScope } from '../settings/model';
import {
  ARCHIVED_THREADS_KEY,
  DELETED_THREADS_KEY,
  ONBOARDED_KEY,
  PINNED_PROJECTS_KEY,
  PINNED_THREADS_KEY,
  UNREAD_THREADS_KEY,
  loadHiddenWorkspaces,
  loadReasoningEffort,
  loadRecentWorkspaces,
  loadStringList,
  themeFromSetting,
  tierFromSetting,
  type Theme,
} from './storage';
import { createPromptStore } from './promptStore';

/** Initialize and manage root shell state and the isolated `StreamStore`. */
export function useAppShellState() {
  const client = useMemo(() => new TobiRpcClient(window.tobi), []);
  const streamStore = useMemo(() => createStreamStore(), []);
  const shell = useStreamShell(streamStore);
  const initialSettings = useMemo(() => loadLocalSettings(), []);

  const [transportStatus, setTransportStatus] = useState<TransportStatus>({ connected: false });
  const [connecting, setConnecting] = useState(true);
  const [opening, setOpening] = useState(false);
  const [thread, setThread] = useState<Thread | null>(null);
  const [recentWorkspaces, setRecentWorkspaces] = useState<string[]>(() => loadRecentWorkspaces());
  const [recentThreads, setRecentThreads] = useState<ThreadSummary[]>([]);
  const [managedProjects, setManagedProjects] = useState<ProjectSummary[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [settingsProjectKey, setSettingsProjectKey] = useState<string | null>(null);
  const [providers, setProviders] = useState<ProviderSummary[]>([]);
  const [selectedProvider, setSelectedProvider] = useState<string | undefined>(undefined);
  const selectedProviderRef = useRef<string | undefined>(selectedProvider);
  selectedProviderRef.current = selectedProvider;
  const [selectedModel, setSelectedModel] = useState<string | undefined>(undefined);
  const [reasoningEffort, setReasoningEffort] = useState<Effort | 'default'>(() => loadReasoningEffort());
  const [agentMode, setAgentMode] = useState<AgentMode>('normal');
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [telemetryOpen, setTelemetryOpen] = useState(false);
  const [pluginsFocus, setPluginsFocus] = useState<{
    tab?: 'marketplace' | 'installed';
    section?: 'mcp';
    capabilityFilter?: 'all' | 'backend' | 'sandbox' | 'frontend' | 'skills' | 'themes' | 'providers';
    pluginId?: string;
    query?: string;
    autoSelectQuery?: boolean;
    nonce: number;
  } | null>(null);
  const [commandOutputModal, setCommandOutputModal] = useState<{
    command: string;
    text: string;
    data?: CommandExecuteResult;
  } | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteScope, setPaletteScope] = useState<PaletteScope>('threads');
  const [folderCollapseCmd, setFolderCollapseCmd] = useState<{
    action: 'collapse' | 'expand';
    nonce: number;
  } | null>(null);
  const [serverCommands, setServerCommands] = useState<CommandDescriptor[]>([]);
  const [sandboxBackends, setSandboxBackends] = useState<SandboxBackendInfo[]>([]);
  const [selectedSandboxBackend, setSelectedSandboxBackend] = useState<string | undefined>(undefined);
  const [sandboxEnforcement, setSandboxEnforcement] = useState<SandboxEnforcementInfo | null>(null);
  const [slotEntries, setSlotEntries] = useState<PluginUiViewDescriptor[]>([]);
  const [slotConflicts, setSlotConflicts] = useState<SlotConflict[]>([]);
  const [activePluginView, setActivePluginView] = useState<PluginUiViewDescriptor | null>(null);
  const [serverReloadSeq, setServerReloadSeq] = useState(0);
  const [tasksRefreshToken, setTasksRefreshToken] = useState(0);
  const [runningBackgroundCount, setRunningBackgroundCount] = useState(0);
  const [runningSubagents, setRunningSubagents] = useState<SubagentRunRecord[]>([]);
  const [planDoc, setPlanDoc] = useState<PlanDocument | null>(null);
  const [widgetDoc, setWidgetDoc] = useState<WidgetPayload | null>(null);
  const lastAutoOpenedPlanIdRef = useRef<string | null>(null);
  const [restartingServer, setRestartingServer] = useState(false);
  const promptStore = useMemo(() => createPromptStore(''), []);
  const setPrompt = promptStore.set;
  const [vimMode, setVimMode] = useState<boolean>(() => Boolean(initialSettings['keyboard.vim']));
  const [sendShortcut, setSendShortcut] = useState<'enter' | 'ctrl-enter'>(() =>
    initialSettings['keyboard.send_shortcut'] === 'Ctrl + Enter' ? 'ctrl-enter' : 'enter',
  );
  const [inspectorKeepAliveLimit, setInspectorKeepAliveLimit] = useState<number>(() => {
    const raw = Number(initialSettings['ui.inspector_keep_alive_limit'] ?? 6);
    return Number.isFinite(raw) ? Math.min(24, Math.max(1, Math.round(raw))) : 6;
  });
  const [theme, setTheme] = useState<Theme>(() => {
    const snap = loadThemeSnapshot();
    return snap?.themeId ? snap.appearance : themeFromSetting(initialSettings['ui.theme']);
  });
  const [banner, setBanner] = useState<string | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [composerError, setComposerError] = useState<string | null>(null);
  const [view, setView] = useState<NavView>('conversation');
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [railCollapsed, setRailCollapsed] = useState(false);
  const [onboarded, setOnboarded] = useState<boolean | null>(() => {
    try {
      return window.localStorage.getItem(ONBOARDED_KEY) === '1' ? true : null;
    } catch {
      return null;
    }
  });
  const [tier, setTier] = useState<SecurityTier>(() => tierFromSetting(initialSettings['security.default_tier']));
  const [llmAutoApprove, setLlmAutoApprove] = useState<boolean>(() =>
    Boolean(initialSettings['security.llm_auto_approve']),
  );
  const [approverModelLabel, setApproverModelLabel] = useState<string>(() => {
    const raw =
      typeof initialSettings['models.approver'] === 'string'
        ? initialSettings['models.approver'].trim()
        : '';
    return raw && raw !== 'Inherit default' ? raw : '';
  });
  const [env, setEnv] = useState<ExecEnv>('local');
  const [hiddenWorkspaces, setHiddenWorkspaces] = useState<string[]>(() => loadHiddenWorkspaces());
  const [pinnedThreads, setPinnedThreads] = useState<string[]>(() => loadStringList(PINNED_THREADS_KEY));
  const [pinnedProjects, setPinnedProjects] = useState<string[]>(() => loadStringList(PINNED_PROJECTS_KEY));
  const [unreadThreads, setUnreadThreads] = useState<string[]>(() => loadStringList(UNREAD_THREADS_KEY));
  const [archivedThreads, setArchivedThreads] = useState<string[]>(() => loadStringList(ARCHIVED_THREADS_KEY));
  const [deletedThreads, setDeletedThreads] = useState<string[]>(() => loadStringList(DELETED_THREADS_KEY));
  const [activeWorkspaceRoot, setActiveWorkspaceRoot] = useState<string>(() => loadRecentWorkspaces()[0] ?? '');
  const [newConvFocusSeq, setNewConvFocusSeq] = useState(0);
  const [threadComposerFocusSeq, setThreadComposerFocusSeq] = useState(0);
  const [pendingQuote, setPendingQuote] = useState<{ nonce: number; text: string } | null>(null);
  const [inspectorTabRequest, setInspectorTabRequest] = useState<InspectorTabRequest | null>(null);
  const [settingsScope, setSettingsScope] = useState<SettingsScope>('user');
  const [settingsInitialCategory, setSettingsInitialCategory] = useState<SettingsCategory | null>(null);
  const [settingsInitialProviderName, setSettingsInitialProviderName] = useState<string | null>(null);
  const [remoteModalOpen, setRemoteModalOpen] = useState(false);
  const [remoteEndpoint, setRemoteEndpoint] = useState('http://127.0.0.1:8765');
  const [remoteToken, setRemoteToken] = useState('');
  const [remoteError, setRemoteError] = useState<string | null>(null);
  const [remoteBusy, setRemoteBusy] = useState(false);
  const [diffRefresh, setDiffRefresh] = useState(0);
  const [navHistory, setNavHistory] = useState<{ items: (string | null)[]; index: number }>({
    items: [null],
    index: 0,
  });
  const [keybindings, setKeybindings] = useState<KeybindingMap>(() => loadKeybindings());

  const streamRef = useRef<StreamState>(streamStore.getState());
  useEffect(() => {
    streamRef.current = streamStore.getState();
    return streamStore.subscribeState((next) => {
      streamRef.current = next;
    });
  }, [streamStore]);

  const setStream = useCallback(
    (updater: SetStateAction<StreamState>) => streamStore.setState(updater),
    [streamStore],
  );

  const activeThreadIdRef = useRef<string | null>(null);
  activeThreadIdRef.current = thread?.thread_id ?? null;
  const openThreadRef = useRef<(threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>>(
    async () => {},
  );
  const resolvedWorkspaceRootRef = useRef('');

  const pending = useMemo(() => Object.values(shell.pendingApprovals), [shell.pendingApprovals]);

  const openPalette = useCallback((scope: PaletteScope = 'threads') => {
    setPaletteScope(scope);
    setPaletteOpen(true);
  }, []);

  return {
    client,
    streamStore,
    shell,
    initialSettings,
    transportStatus, setTransportStatus,
    connecting, setConnecting,
    opening, setOpening,
    thread, setThread,
    recentWorkspaces, setRecentWorkspaces,
    recentThreads, setRecentThreads,
    managedProjects, setManagedProjects,
    activeProjectId, setActiveProjectId,
    settingsProjectKey, setSettingsProjectKey,
    providers, setProviders,
    selectedProvider, setSelectedProvider, selectedProviderRef,
    selectedModel, setSelectedModel,
    reasoningEffort, setReasoningEffort,
    agentMode, setAgentMode,
    telemetry, setTelemetry,
    telemetryOpen, setTelemetryOpen,
    pluginsFocus, setPluginsFocus,
    commandOutputModal, setCommandOutputModal,
    paletteOpen, setPaletteOpen, openPalette,
    paletteScope,
    folderCollapseCmd, setFolderCollapseCmd,
    serverCommands, setServerCommands,
    sandboxBackends, setSandboxBackends,
    selectedSandboxBackend, setSelectedSandboxBackend,
    sandboxEnforcement, setSandboxEnforcement,
    slotEntries, setSlotEntries,
    slotConflicts, setSlotConflicts,
    activePluginView, setActivePluginView,
    serverReloadSeq, setServerReloadSeq,
    tasksRefreshToken, setTasksRefreshToken,
    runningBackgroundCount, setRunningBackgroundCount,
    runningSubagents, setRunningSubagents,
    planDoc, setPlanDoc, lastAutoOpenedPlanIdRef,
    widgetDoc, setWidgetDoc,
    restartingServer, setRestartingServer,
    promptStore, setPrompt,
    vimMode, setVimMode,
    sendShortcut, setSendShortcut,
    inspectorKeepAliveLimit, setInspectorKeepAliveLimit,
    theme, setTheme,
    banner, setBanner,
    connectionError, setConnectionError,
    composerError, setComposerError,
    view, setView,
    inspectorOpen, setInspectorOpen,
    railCollapsed, setRailCollapsed,
    onboarded, setOnboarded,
    tier, setTier,
    llmAutoApprove, setLlmAutoApprove,
    approverModelLabel, setApproverModelLabel,
    env, setEnv,
    hiddenWorkspaces, setHiddenWorkspaces,
    pinnedThreads, setPinnedThreads,
    pinnedProjects, setPinnedProjects,
    unreadThreads, setUnreadThreads,
    archivedThreads, setArchivedThreads,
    deletedThreads, setDeletedThreads,
    activeWorkspaceRoot, setActiveWorkspaceRoot,
    newConvFocusSeq, setNewConvFocusSeq,
    threadComposerFocusSeq, setThreadComposerFocusSeq,
    pendingQuote, setPendingQuote,
    inspectorTabRequest, setInspectorTabRequest,
    settingsScope, setSettingsScope,
    settingsInitialCategory, setSettingsInitialCategory,
    settingsInitialProviderName, setSettingsInitialProviderName,
    remoteModalOpen, setRemoteModalOpen,
    remoteEndpoint, setRemoteEndpoint,
    remoteToken, setRemoteToken,
    remoteError, setRemoteError,
    remoteBusy, setRemoteBusy,
    diffRefresh, setDiffRefresh,
    navHistory, setNavHistory,
    keybindings, setKeybindings,
    streamRef, setStream,
    activeThreadIdRef, openThreadRef, resolvedWorkspaceRootRef,
    pending,
  };
}
