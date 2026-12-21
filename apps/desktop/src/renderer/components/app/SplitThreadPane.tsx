/**
 * Secondary split conversation pane (`SplitThreadPane`) hosting either an
 * empty New Conversation landing view bound to the split slot, or an active
 * `ThreadView` powered by `useSplitPaneThread`.
 */
import { Suspense, lazy, memo, useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import type { TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type { StreamStore } from '../../state/stream';
import type {
  ActivityEvent,
  CommandDescriptor,
  Effort,
  PendingApproval,
  PluginUiViewDescriptor,
  ProjectSummary,
  ProviderSummary,
  SandboxBackendInfo,
  SandboxEnforcementInfo,
  SlotConflict,
  SubagentRunRecord,
  Thread,
  ThreadSummary,
  TurnAttachment,
  WidgetPayload,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import type { PaletteScope } from '../CommandPalette';
import {
  agentModeToFlags,
  tierToPolicies,
  type AgentMode,
  type ExecEnv,
  type SecurityTier,
} from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import { folderName, type NavView } from '../LeftRail';
import type { WorkspaceOption } from '../NewConversationView';
import type { RunningAgentThread } from '../RunningAgentsPopover';
import { ThreadView } from '../ThreadView';
import type { PlanDocument } from '../inspector/FilesPanes';
import { Icon, IconButton, WindowControls, cancelPendingFlight, cx, useDismiss } from '../ui';
import { deriveThreadTitle, normalizeWorkspaceKey } from './storage';
import type { SecondarySplitPane } from './useSplitPanes';
import { useSplitPaneThread } from './useSplitPaneThread';

const LazyNewConversationView = lazy(() =>
  import('../NewConversationView').then((m) => ({ default: m.NewConversationView })),
);

export interface SplitThreadPaneProps {
  pane: SecondarySplitPane;
  isFocused: boolean;
  onFocus: () => void;
  onSplitRight: () => void;
  onSplitDown: () => void;
  onReplaceWithNew: () => void;
  onClosePane: () => void;
  onSelectPaneThread: (threadId: string) => void;
  isThreadOpenElsewhere: (tid: string, exclude: 'primary' | 'secondary') => boolean;
  onSecondaryThreadChange: (thread: Thread | null) => void;
  onPendingApprovalChange: (approval: PendingApproval | null) => void;
  onSecondaryInspectorBridgeChange?: (
    bridge: { streamStore: StreamStore; onSendWidgetPrompt: (text: string) => void } | null,
  ) => void;
  client: TobiRpcClient;
  transportStatus: TransportStatus;
  serverReloadSeq: number;
  recentThreads: ThreadSummary[];
  managedProjects: ProjectSummary[];
  resolvedWorkspaceRoot: string;
  activeManagedProject: ProjectSummary | null;
  workspaceOptions: WorkspaceOption[];
  setActiveWorkspaceRoot: (root: string) => void;
  setActiveProjectId: (id: string | null) => void;
  addProjectFolder: () => Promise<void>;
  pickFolder: () => Promise<string | null>;
  providers: ProviderSummary[];
  selectedProvider: string | undefined;
  selectedModel: string | undefined;
  tier: SecurityTier;
  changeTier: (next: SecurityTier) => Promise<void>;
  llmAutoApprove: boolean;
  toggleLlmAutoApprove: (next: boolean) => Promise<void>;
  approverModelLabel?: string;
  env: ExecEnv;
  setEnv: (next: ExecEnv) => void;
  reasoningEffort: Effort | 'default';
  selectReasoningEffort: (next: Effort | 'default') => Promise<void>;
  selectModel: (provName: string | undefined, modelName: string) => Promise<void>;
  agentMode: AgentMode;
  selectAgentMode: (next: AgentMode) => Promise<void>;
  sandboxBackends: SandboxBackendInfo[];
  selectedSandboxBackend: string | undefined;
  setSelectedSandboxBackend: (next: string | undefined) => void;
  sandboxEnforcement?: SandboxEnforcementInfo | null;
  allCommands: CommandDescriptor[];
  vimMode: boolean;
  sendShortcut: 'enter' | 'ctrl-enter';
  inspectorOpen: boolean;
  setInspectorOpen: (open: boolean) => void;
  openInspectorTab: (
    kind: InspectorTabRequest['kind'],
    prefill?: string,
    filePath?: string,
    autoSubmit?: boolean,
    reviewTurn?: InspectorTabRequest['reviewTurn'],
  ) => void;
  openPalette: (scope?: PaletteScope) => void;
  setView: (v: NavView) => void;
  setRemoteModalOpen: (open: boolean) => void;
  setRemoteError: (err: string | null) => void;
  remoteEndpoint: string;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  activity: ActivityEvent;
  onPluginNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
  runningBackgroundCount: number;
  runningAgentThreads: RunningAgentThread[];
  runningSubagents: SubagentRunRecord[];
  threadTitlesById: Record<string, string>;
  stopAgentThread: (threadId: string, turnId?: string | null) => Promise<void>;
  stopSubagentRun: (runId: string) => Promise<void>;
  refreshRunningAgents: () => void;
  onOpenPlanDoc: (doc: PlanDocument) => void;
  onOpenWidget: (widget: WidgetPayload) => void;
  refreshRecentThreads: () => Promise<void>;
  refreshExtensions: () => Promise<void>;
  onServerReloadNeeded: () => void;
  onDiffRefreshNeeded: () => void;
  onTasksRefreshNeeded: () => void;
  archivedThreadIds?: string[];
  onOpenTiboPlugin?: () => void;
  showWindowControls: boolean;
}

const BoundSplitThreadView = memo(function BoundSplitThreadView(
  props: SplitThreadPaneProps & { threadId: string },
) {
  const { t } = useI18n();
  const {
    pane: _pane,
    threadId,
    isFocused,
    onFocus,
    onSplitRight,
    onSplitDown,
    onReplaceWithNew,
    onClosePane,
    onSelectPaneThread,
    isThreadOpenElsewhere,
    onSecondaryThreadChange,
    onPendingApprovalChange,
    onSecondaryInspectorBridgeChange,
    client,
    transportStatus,
    serverReloadSeq,
    recentThreads,
    providers,
    selectedProvider,
    selectedModel,
    sandboxBackends,
    sandboxEnforcement,
    allCommands,
    vimMode,
    sendShortcut,
    inspectorOpen,
    setInspectorOpen,
    openInspectorTab,
    openPalette,
    setView,
    setRemoteModalOpen,
    slotEntries,
    slotConflicts,
    activity,
    onPluginNotify,
    runningBackgroundCount,
    runningAgentThreads,
    runningSubagents,
    threadTitlesById,
    stopAgentThread,
    stopSubagentRun,
    refreshRunningAgents,
    onOpenPlanDoc,
    onOpenWidget,
    refreshRecentThreads,
    refreshExtensions,
    onServerReloadNeeded,
    onDiffRefreshNeeded,
    onTasksRefreshNeeded,
    archivedThreadIds,
    addProjectFolder,
    showWindowControls,
  } = props;

  const sp = useSplitPaneThread({
    client,
    threadId,
    serverReloadSeq,
    allCommands,
    isThreadOpenElsewhere,
    onSelectThread: onSelectPaneThread,
    onThreadLoaded: onSecondaryThreadChange,
    onPendingApprovalChange,
    openInspectorTab: (kind, prefill, filePath, autoSubmit) => {
      onFocus();
      openInspectorTab(kind, prefill, filePath, autoSubmit);
    },
    refreshRecentThreads,
    refreshExtensions,
    onServerReloadNeeded,
    onDiffRefreshNeeded,
    onTasksRefreshNeeded,
  });

  const sendTurnRef = useRef(sp.sendTurn);
  sendTurnRef.current = sp.sendTurn;
  const runningRef = useRef(sp.running);
  runningRef.current = sp.running;

  const sendSecondaryWidgetPrompt = useCallback((text: string) => {
    const clean = text.trim();
    if (!clean || runningRef.current) return;
    void sendTurnRef.current(clean);
  }, []);

  useEffect(() => {
    onSecondaryInspectorBridgeChange?.({
      streamStore: sp.streamStore,
      onSendWidgetPrompt: sendSecondaryWidgetPrompt,
    });
    return () => {
      onSecondaryInspectorBridgeChange?.(null);
    };
  }, [onSecondaryInspectorBridgeChange, sendSecondaryWidgetPrompt, sp.streamStore]);

  if (!sp.thread) {
    return (
      <main
        onMouseDownCapture={onFocus}
        className="flex min-h-0 min-w-0 flex-1 flex-col bg-surface-container-lowest"
      >
        <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-2 border-b border-hairline px-4">
          <span className="truncate font-body text-body-sm text-on-surface-variant">
            {t('nav.untitledSession')}
          </span>
          <div className="app-no-drag flex items-center gap-1">
            <IconButton icon="close" label={t('thread.closePane')} onClick={onClosePane} />
            {showWindowControls && <WindowControls />}
          </div>
        </header>
        <div className="flex flex-1 items-center justify-center font-body text-body-sm text-on-surface-variant">
          <Icon name="progress_activity" size={18} spin className="mr-2" />
        </div>
      </main>
    );
  }

  const parentIsArchived = Boolean(
    sp.thread.parent_thread_id &&
      !sp.thread.subagent_meta &&
      archivedThreadIds?.includes(sp.thread.parent_thread_id),
  );

  return (
    <ThreadView
      project={folderName(sp.thread.workspace_root)}
      title={
        sp.thread.title ||
        recentThreads.find((rt) => rt.thread_id === sp.thread?.thread_id)?.title ||
        t('nav.untitledSession')
      }
      streamStore={sp.streamStore}
      client={client}
      threadId={sp.thread.thread_id}
      sandboxBackend={sp.thread.sandbox_backend}
      parentThreadId={parentIsArchived ? null : (sp.thread.parent_thread_id ?? null)}
      parentThreadTitle={
        !parentIsArchived && sp.thread.parent_thread_id
          ? threadTitlesById[sp.thread.parent_thread_id]
          : undefined
      }
      subagentMeta={sp.thread.subagent_meta ?? null}
      onBackToParent={(pid) => onSelectPaneThread(pid)}
      workspaceRoot={sp.thread.workspace_root}
      running={sp.running}
      disabled={!transportStatus.connected}
      runningBackgroundCount={runningBackgroundCount}
      runningThreads={runningAgentThreads}
      runningSubagents={runningSubagents}
      threadTitlesById={threadTitlesById}
      onSelectRunningThread={(tid) => onSelectPaneThread(tid)}
      onStopRunningThread={stopAgentThread}
      onOpenSubagent={(tid) => onSelectPaneThread(tid)}
      onStopSubagent={stopSubagentRun}
      onRefreshRunningAgents={refreshRunningAgents}
      onOpenTasks={() => {
        onFocus();
        openInspectorTab('tasks');
      }}
      prompt={sp.prompt}
      onPromptChange={sp.setPrompt}
      onSend={(atts, promptText) => void sp.sendTurn(promptText, atts)}
      onCancel={() => void sp.cancelTurn()}
      tier={sp.tier}
      onTierChange={(nextTier) => void sp.changeTier(nextTier)}
      llmAutoApprove={sp.llmAutoApprove}
      onToggleLlmAutoApprove={(next) => void sp.toggleLlmAutoApprove(next)}
      approverModelLabel={props.approverModelLabel}
      env={sp.env}
      onEnvChange={sp.setEnv}
      onConfigureRemote={() => setRemoteModalOpen(true)}
      model={sp.thread.model ?? selectedModel}
      provider={sp.thread.provider ?? selectedProvider}
      providers={providers}
      onSelectModel={(prov, mod) => void sp.selectModel(prov, mod)}
      reasoningEffort={sp.reasoningEffort}
      onSelectReasoningEffort={(eff) => void sp.selectReasoningEffort(eff)}
      sandboxBackends={sandboxBackends}
      sandboxEnforcement={sandboxEnforcement}
      agentMode={sp.agentMode}
      onAgentModeChange={(next) => void sp.selectAgentMode(next)}
      planGoal={sp.shell.planGoal}
      planSteps={sp.shell.planSteps}
      pendingPlanApproval={sp.shell.pendingPlanApproval}
      pendingQuestion={sp.shell.pendingQuestion}
      pendingSecretPrompt={sp.shell.pendingSecretPrompt}
      onViewPlanInSidebar={() => {
        onFocus();
        openInspectorTab('plan');
      }}
      onOpenPlanDoc={(doc) => {
        onFocus();
        onOpenPlanDoc(doc);
      }}
      onOpenFile={(relPath) => {
        onFocus();
        openInspectorTab('file', undefined, relPath);
      }}
      onOpenWidget={(w) => {
        onFocus();
        onOpenWidget(w);
      }}
      onSendWidgetPrompt={(text) => {
        onFocus();
        if (text.trim() && !sp.running) void sp.sendTurn(text.trim());
      }}
      telemetry={sp.telemetry}
      onPin={(id, p) => void sp.onPin(id, p)}
      onOpenTelemetry={() => sp.setTelemetryOpen((v) => !v)}
      telemetryOpen={sp.telemetryOpen}
      onCloseTelemetry={() => sp.setTelemetryOpen(false)}
      onFork={(m, fromTurnId) => void sp.onFork(m, fromTurnId)}
      onRenameTitle={(nextTitle) => void sp.onRenameTitle(nextTitle)}
      onCompact={() => void sp.sendTurn('/compact')}
      onOpenCommands={() => openPalette('commands')}
      inspectorOpen={inspectorOpen}
      onToggleInspector={() => {
        onFocus();
        setInspectorOpen(!inspectorOpen);
      }}
      onAttach={() => void addProjectFolder()}
      onOpenBrowser={() => {
        onFocus();
        openInspectorTab('browser');
      }}
      onOpenContextDetails={() => {
        onFocus();
        openInspectorTab('context');
      }}
      onOpenPlugins={() => setView('plugins')}
      onQuoteText={sp.quoteIntoPrompt}
      onSideQuestion={(snippet) => {
        onFocus();
        openInspectorTab('btw', snippet.trim().slice(0, 400) || undefined);
      }}
      onViewChanges={() => {
        onFocus();
        openInspectorTab('review');
      }}
      onReviewTurn={(req) => {
        onFocus();
        openInspectorTab('review', undefined, undefined, undefined, req);
      }}
      onDismissCommandOutput={sp.dismissCommandOutput}
      onRunCommand={(cmd) => void sp.runSlashCommand(cmd)}
      composerFocusTrigger={sp.composerFocusSeq}
      pendingQuote={sp.pendingQuote}
      error={sp.composerError}
      onDismissError={() => sp.setComposerError(null)}
      banner={sp.banner}
      onDismissBanner={() => sp.setBanner(null)}
      vimMode={vimMode}
      sendShortcut={sendShortcut}
      commands={allCommands}
      onRunSlashCommand={(raw) => void sp.runSlashCommand(raw)}
      showWindowControls={showWindowControls}
      isSplitPane
      isFocusedPane={isFocused}
      onSplitRight={onSplitRight}
      onSplitDown={onSplitDown}
      onReplaceWithNew={onReplaceWithNew}
      onClosePane={onClosePane}
      slotEntries={slotEntries}
      slotConflicts={slotConflicts}
      activity={activity}
      onPluginNotify={onPluginNotify}
    />
  );
});

/** Render a secondary split pane in either empty-draft or live-thread mode. */
export const SplitThreadPane = memo(function SplitThreadPane(props: SplitThreadPaneProps) {
  const { t } = useI18n();
  const {
    pane,
    isFocused,
    onFocus,
    onSplitRight,
    onSplitDown,
    onClosePane,
    onSelectPaneThread,
    client,
    transportStatus,
    managedProjects,
    resolvedWorkspaceRoot,
    activeManagedProject,
    workspaceOptions,
    setActiveWorkspaceRoot,
    setActiveProjectId,
    addProjectFolder,
    pickFolder,
    providers,
    selectedProvider,
    selectedModel,
    tier,
    changeTier,
    llmAutoApprove,
    toggleLlmAutoApprove,
    approverModelLabel,
    env,
    setEnv,
    reasoningEffort,
    selectReasoningEffort,
    selectModel,
    agentMode,
    selectAgentMode,
    sandboxBackends,
    selectedSandboxBackend,
    setSelectedSandboxBackend,
    allCommands,
    vimMode,
    sendShortcut,
    inspectorOpen,
    setInspectorOpen,
    openPalette,
    setView,
    setRemoteModalOpen,
    setRemoteError,
    remoteEndpoint,
    slotEntries,
    slotConflicts,
    activity,
    onPluginNotify,
    refreshRecentThreads,
    showWindowControls,
  } = props;

  const [busy, setBusy] = useState(false);
  const [focusSeq, setFocusSeq] = useState(0);
  const [telemetryOpen, setTelemetryOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useDismiss(menuOpen, () => setMenuOpen(false));
  const targetWorkspace = pane.workspaceRoot || resolvedWorkspaceRoot;

  const launchInPane = useCallback(
    async (wsRoot: string, initialPrompt?: string, projId?: string | null, atts?: TurnAttachment[]) => {
      const target = wsRoot.trim();
      if (!target) return;
      setBusy(true);
      try {
        const normTarget = normalizeWorkspaceKey(target);
        const matchedProj =
          (projId ? managedProjects.find((p) => p.project_id === projId) : undefined) ??
          managedProjects.find((p) => p.folders.some((f) => normalizeWorkspaceKey(f.path) === normTarget));
        const additionalRoots = matchedProj
          ? matchedProj.folders.map((f) => f.path).filter((p) => normalizeWorkspaceKey(p) !== normTarget)
          : [];
        const created = await client.call('thread.create', {
          workspace_root: target,
          project_id: matchedProj?.project_id,
          additional_roots: additionalRoots.length > 0 ? additionalRoots : undefined,
          title: initialPrompt ? undefined : deriveThreadTitle(target),
          provider: selectedProvider,
          model: selectedModel,
          sandbox_backend: selectedSandboxBackend,
          ...agentModeToFlags(agentMode),
          llm_auto_approve: llmAutoApprove,
          ...tierToPolicies(tier),
        });
        if (reasoningEffort !== 'default') {
          await client
            .call('thread.configure', { thread_id: created.thread_id, reasoning_effort: reasoningEffort })
            .catch(() => undefined);
        }
        onSelectPaneThread(created.thread_id);
        await refreshRecentThreads();
        if ((initialPrompt && initialPrompt.trim()) || (atts && atts.length > 0)) {
          await client.call('turn.start', {
            thread_id: created.thread_id,
            prompt: initialPrompt?.trim() || '',
            ...(atts && atts.length > 0 ? { attachments: atts } : {}),
          });
        }
      } finally {
        setBusy(false);
      }
    },
    [
      client,
      llmAutoApprove,
      managedProjects,
      onSelectPaneThread,
      agentMode,
      reasoningEffort,
      refreshRecentThreads,
      selectedModel,
      selectedProvider,
      selectedSandboxBackend,
      tier,
    ],
  );

  if (pane.threadId) {
    return (
      <div onMouseDownCapture={onFocus} className="flex min-h-0 min-w-0 flex-1 flex-col">
        <BoundSplitThreadView {...props} threadId={pane.threadId} />
      </div>
    );
  }

  return (
    <main
      onMouseDownCapture={onFocus}
      className="flex min-h-0 min-w-0 flex-1 flex-col bg-surface-container-lowest"
    >
      <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-2 border-b border-hairline px-4">
        <h2
          className={cx(
            'truncate font-title text-title-sm',
            isFocused ? 'text-on-surface' : 'text-on-surface-variant',
          )}
        >
          {t('newConv.headerTitle')}
        </h2>
        <div className="app-no-drag flex shrink-0 items-center gap-1">
          {!inspectorOpen && (
            <IconButton
              icon="dock_to_left"
              label={t('thread.showWorkbench')}
              onClick={() => {
                onFocus();
                setInspectorOpen(true);
              }}
            />
          )}
          <div ref={menuRef} className="relative">
            <IconButton
              icon="more_horiz"
              label={t('thread.threadOptions')}
              active={menuOpen}
              onClick={() => setMenuOpen((v) => !v)}
            />
            {menuOpen && (
              <div
                role="menu"
                style={{ '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties}
                className="tobi-popover-in absolute right-0 top-9 z-30 w-52 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    onSplitRight();
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
                >
                  <Icon name="split_right" size={15} className="text-on-surface-variant" />
                  <span>{t('thread.splitRight')}</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    onSplitDown();
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
                >
                  <Icon name="split_down" size={15} className="text-on-surface-variant" />
                  <span>{t('thread.splitDown')}</span>
                </button>
              </div>
            )}
          </div>
          <IconButton icon="close" label={t('thread.closePane')} onClick={onClosePane} />
          {showWindowControls && <WindowControls />}
        </div>
      </header>

      <Suspense fallback={null}>
        <LazyNewConversationView
          activeWorkspaceRoot={targetWorkspace}
          workspaces={workspaceOptions}
          onWorkspaceChange={(root, projId) => {
            setActiveWorkspaceRoot(root);
            setActiveProjectId(projId ?? null);
            setFocusSeq((n) => n + 1);
          }}
          onOpenFolder={() => void addProjectFolder()}
          env={env}
          onEnvChange={setEnv}
          onOpenRemoteDialog={() => {
            setRemoteError(null);
            setRemoteModalOpen(true);
          }}
          remoteEndpoint={transportStatus.mode === 'attach' ? remoteEndpoint : undefined}
          tier={tier}
          onTierChange={(nextTier) => void changeTier(nextTier)}
          llmAutoApprove={llmAutoApprove}
          onToggleLlmAutoApprove={(next) => void toggleLlmAutoApprove(next)}
          approverModelLabel={approverModelLabel}
          model={selectedModel}
          provider={selectedProvider}
          providers={providers}
          onSelectModel={(prov, mod) => void selectModel(prov, mod)}
          reasoningEffort={reasoningEffort}
          onSelectReasoningEffort={(eff) => void selectReasoningEffort(eff)}
          telemetry={null}
          focusTrigger={focusSeq}
          onSend={(text, atts) => {
            if (targetWorkspace) {
              void launchInPane(targetWorkspace, text, activeManagedProject?.project_id, atts);
            } else {
              void (async () => {
                const chosen = await pickFolder();
                if (chosen) await launchInPane(chosen, text, undefined, atts);
                else cancelPendingFlight();
              })();
            }
          }}
          onAttach={() => void addProjectFolder()}
          onOpenPlugins={() => setView('plugins')}
          onOpenTiboPlugin={props.onOpenTiboPlugin}
          onOpenCommands={() => openPalette('commands')}
          onOpenTelemetry={() => setTelemetryOpen((v) => !v)}
          telemetryOpen={telemetryOpen}
          onCloseTelemetry={() => setTelemetryOpen(false)}
          busy={busy}
          error={null}
          vimMode={vimMode}
          sendShortcut={sendShortcut}
          commands={allCommands}
          onRunSlashCommand={(raw) => {
            if (targetWorkspace) {
              void launchInPane(targetWorkspace, raw, activeManagedProject?.project_id);
            }
          }}
          sandboxBackends={sandboxBackends}
          sandboxBackend={selectedSandboxBackend}
          onSandboxBackendChange={setSelectedSandboxBackend}
          agentMode={agentMode}
          onAgentModeChange={(next) => void selectAgentMode(next)}
          client={client}
          slotEntries={slotEntries}
          slotConflicts={slotConflicts}
          activity={activity}
          onPluginNotify={onPluginNotify}
        />
      </Suspense>
    </main>
  );
});
