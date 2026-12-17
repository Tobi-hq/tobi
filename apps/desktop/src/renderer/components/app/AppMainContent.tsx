/**
 * Primary workspace router for `App.tsx` (plugins, automations, active
 * thread + lazy inspector, or new conversation view).
 *
 * Lazy-loads `PluginsView`, `AutomationsView`, and `Inspector` via `React.lazy`
 * so initial boot only loads the core chat shell.
 */
import { Suspense, lazy, memo, useCallback, useState, type DragEvent } from 'react';
import { isLocalRestartableTransport } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { folderName } from '../LeftRail';
import { ThreadView } from '../ThreadView';
import { Button, Icon, ResizeOverlay, cx, useFeedback } from '../ui';
import { AppInspectorSlot } from './AppInspectorSlot';
import { AppNewConversationPane } from './AppNewConversationPane';
import { AppPluginViewPane } from './AppPluginViewPane';
import { SplitDropOverlay, type SplitDropZone } from './SplitDropOverlay';
import { SplitThreadPane } from './SplitThreadPane';
import { TOBI_THREAD_DRAG_MIME } from './useSplitPanes';
import type { AppMainContentProps } from './appMainContentTypes';

export type { AppMainContentProps } from './appMainContentTypes';

const LazyPluginsView = lazy(() =>
  import('../plugins/PluginsView').then((m) => ({ default: m.PluginsView })),
);
const LazyAutomationsView = lazy(() =>
  import('../automations/AutomationsView').then((m) => ({ default: m.AutomationsView })),
);

/** Memoized main-content switchboard for plugins, automations, threads, and new conversations. */
export const AppMainContent = memo(function AppMainContent(props: AppMainContentProps) {
  const {
    view,
    showThread,
    client,
    thread,
    streamStore,
    shell,
    recentThreads,
    visibleWorkspaces,
    resolvedWorkspaceRoot,
    activeWorkspaceRoot,
    pluginsFocus,
    telemetry,
    telemetryOpen,
    setTelemetryOpen,
    railControls,
    setServerReloadSeq,
    refreshExtensions,
    refreshProviders,
    onOpenProviderSettings,
    handleSwitchThread,
    archivedThreadIds,
    activePluginView,
    setBanner,
    banner,
    connectionError,
    composerError,
    onDismissComposerError,
    resumeThread,
    running,
    runningBackgroundCount,
    runningAgentThreads,
    runningSubagents,
    threadTitlesById,
    stopAgentThread,
    stopSubagentRun,
    openSubagentThread,
    refreshRunningAgents,
    planDoc,
    onOpenPlanDoc,
    widgetDoc,
    onOpenWidget,
    onSendWidgetPrompt,
    openInspectorTab,
    prompt,
    setPrompt,
    queuedMessages,
    pendingDraft,
    onQueueMessage,
    onSendQueuedNow,
    onEditQueued,
    onRemoveQueued,
    onRecallLastQueued,
    sendTurn,
    cancelTurn,
    tier,
    changeTier,
    llmAutoApprove,
    toggleLlmAutoApprove,
    approverModelLabel,
    env,
    setEnv,
    setRemoteModalOpen,
    selectedModel,
    selectedProvider,
    providers,
    selectModel,
    reasoningEffort,
    selectReasoningEffort,
    agentMode,
    selectAgentMode,
    onRequestUndo,
    onPin,
    forkThreadById,
    renameThreadById,
    openPalette,
    inspectorOpen,
    setInspectorOpen,
    addProjectFolder,
    setView,
    quoteIntoPrompt,
    askSideQuestion,
    dismissCommandOutput,
    runSlashCommand,
    threadComposerFocusSeq,
    pendingQuote,
    vimMode,
    sendShortcut,
    allCommands,
    slotEntries,
    slotConflicts,
    activity,
    diffRefresh,
    tasksRefreshToken,
    inspectorTabRequest,
    transportStatus,
    restartingServer,
    restartBackend,
    sandboxBackends,
    sandboxEnforcement,
    managedProjects,
    goNewConversation,
    split,
    onOpenAutomationSettings,
  } = props;

  const { t } = useI18n();
  const { toast, notify } = useFeedback();
  const [dragZone, setDragZone] = useState<SplitDropZone>(null);
  const parentIsArchived = Boolean(
    thread?.parent_thread_id &&
      !thread.subagent_meta &&
      archivedThreadIds?.includes(thread.parent_thread_id),
  );

  const hasSplit = Boolean(split.secondaryPane);
  const inspectorThread =
    split.focusedPane === 'secondary' && split.secondaryThread ? split.secondaryThread : thread;

  const computeDropZone = useCallback((e: DragEvent<HTMLDivElement>): SplitDropZone => {
    const box = e.currentTarget.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) return 'right';
    const relX = (e.clientX - box.left) / box.width;
    const relY = (e.clientY - box.top) / box.height;
    if (relX >= 0.28 && relX <= 0.72 && relY >= 0.28 && relY <= 0.72) {
      return 'replace';
    }
    const distances: Array<{ zone: 'left' | 'right' | 'top' | 'bottom'; dist: number }> = [
      { zone: 'left', dist: relX },
      { zone: 'right', dist: 1 - relX },
      { zone: 'top', dist: relY },
      { zone: 'bottom', dist: 1 - relY },
    ];
    distances.sort((a, b) => a.dist - b.dist);
    return distances[0].zone;
  }, []);

  const handleConversationDragOver = useCallback(
    (e: DragEvent<HTMLDivElement>) => {
      const types = Array.from(e.dataTransfer?.types ?? []);
      if (!types.includes(TOBI_THREAD_DRAG_MIME)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      const next = computeDropZone(e);
      setDragZone((cur) => (cur === next ? cur : next));
    },
    [computeDropZone],
  );

  const handleConversationDragLeave = useCallback((e: DragEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      setDragZone(null);
    }
  }, []);

  const handleConversationDrop = useCallback(
    (e: DragEvent<HTMLDivElement>) => {
      setDragZone(null);
      const raw = e.dataTransfer?.getData(TOBI_THREAD_DRAG_MIME);
      if (!raw) return;
      e.preventDefault();
      let tid = '';
      try {
        const parsed = JSON.parse(raw) as { threadId?: string };
        tid = String(parsed.threadId || '');
      } catch {
        return;
      }
      if (!tid) return;
      const zone = computeDropZone(e);
      if (zone === 'left') {
        split.openInSplitFirst(tid, 'horizontal');
      } else if (zone === 'top') {
        split.openInSplitFirst(tid, 'vertical');
      } else if (zone === 'right') {
        split.openInSplit(tid, 'horizontal');
      } else if (zone === 'bottom') {
        split.openInSplit(tid, 'vertical');
      } else if (split.focusedPane === 'secondary' && split.secondaryPane) {
        split.setSecondaryThreadId(tid);
      } else {
        void resumeThread(tid);
      }
    },
    [computeDropZone, resumeThread, split],
  );

  const handlePluginNotify = useCallback(
    (msg: string, level: 'info' | 'success' | 'warn' | 'error' = 'info') => {
      if (level === 'warn' || level === 'error') {
        notify({
          title: msg,
          tone: level === 'error' ? 'error' : 'warning',
          status: level === 'error' ? 'error' : undefined,
        });
      } else {
        toast(msg, { tone: level === 'success' ? 'success' : 'info' });
      }
    },
    [notify, toast],
  );

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {connectionError && (
        <div
          role="alert"
          className="flex shrink-0 items-center justify-between gap-rel-sibling border-b border-error/30 bg-error-container/70 px-inset-md py-inset-xs"
        >
          <div className="flex min-w-0 items-center gap-rel-related">
            <Icon name="cloud_off" size={15} className="shrink-0 text-error" />
            <span className="truncate font-body text-body-sm text-on-error-container">
              {connectionError}
            </span>
          </div>
          {isLocalRestartableTransport(transportStatus) && (
            <Button
              variant="secondary"
              size="sm"
              loading={restartingServer}
              onClick={() => void restartBackend()}
            >
              {t('notifications.reconnect')}
            </Button>
          )}
        </div>
      )}

      <div className="flex min-h-0 min-w-0 flex-1">
        {view === 'plugins' ? (
          <div key="view:plugins" className="tobi-view-in flex min-w-0 flex-1">
            <Suspense fallback={null}>
              <LazyPluginsView
                client={client}
                threadId={thread?.thread_id}
                workspaceRoot={resolvedWorkspaceRoot || activeWorkspaceRoot || null}
                initialFocus={pluginsFocus}
                ttlExpired={Boolean(telemetry?.cache_ttl?.ttl_expired)}
                railControls={railControls}
                onPluginsChanged={() => {
                  setServerReloadSeq((n) => n + 1);
                  void refreshExtensions();
                  void refreshProviders?.();
                }}
                onOpenProviderSettings={onOpenProviderSettings}
                onSelectThread={(nextTid, archiveParentId) =>
                  handleSwitchThread(nextTid, { archived_parent_thread_id: archiveParentId ?? null })
                }
              />
            </Suspense>
          </div>
        ) : view === 'plugin_view' && activePluginView ? (
          <AppPluginViewPane
            client={client}
            activePluginView={activePluginView}
            threadId={thread?.thread_id}
            railControls={railControls}
            onPluginNotify={handlePluginNotify}
          />
        ) : view === 'automations' ? (
          <div key="view:automations" className="tobi-view-in flex min-w-0 flex-1">
            <Suspense fallback={null}>
              <LazyAutomationsView
                client={client}
                workspaces={visibleWorkspaces}
                activeWorkspaceRoot={resolvedWorkspaceRoot || activeWorkspaceRoot || null}
                railControls={railControls}
                onOpenThread={(tid) => resumeThread(tid)}
                onOpenAutomationSettings={onOpenAutomationSettings}
              />
            </Suspense>
          </div>
        ) : (
          <>
            <div
              ref={split.containerRef}
              onDragOver={handleConversationDragOver}
              onDragLeave={handleConversationDragLeave}
              onDrop={handleConversationDrop}
              className={cx(
                'relative flex min-h-0 min-w-0 flex-1',
                split.direction === 'vertical' ? 'flex-col' : 'flex-row',
              )}
            >
              <ResizeOverlay active={split.resizing} />
              <div
                onMouseDownCapture={() => split.setFocusedPane('primary')}
                style={
                  hasSplit
                    ? { flexBasis: `${split.splitRatio * 100}%`, flexGrow: 0, flexShrink: 0 }
                    : undefined
                }
                className={cx(
                  'flex min-h-0 min-w-0 flex-col overflow-hidden',
                  !hasSplit && 'flex-1',
                )}
              >
                {showThread && thread ? (
                  <ThreadView
                    project={folderName(thread.workspace_root)}
                    title={
                      thread.title ||
                      recentThreads.find((rt) => rt.thread_id === thread.thread_id)?.title ||
                      t('nav.untitledSession')
                    }
                    streamStore={streamStore}
                    client={client}
                    threadId={thread.thread_id}
                    parentThreadId={parentIsArchived ? null : (thread.parent_thread_id ?? null)}
                    parentThreadTitle={
                      !parentIsArchived && thread.parent_thread_id
                        ? threadTitlesById[thread.parent_thread_id]
                        : undefined
                    }
                    subagentMeta={thread.subagent_meta ?? null}
                    onBackToParent={(pid) => void resumeThread(pid)}
                    workspaceRoot={thread.workspace_root}
                    running={running}
                    runningBackgroundCount={runningBackgroundCount}
                    runningThreads={runningAgentThreads}
                    runningSubagents={runningSubagents}
                    threadTitlesById={threadTitlesById}
                    onSelectRunningThread={(tid) => void resumeThread(tid)}
                    onStopRunningThread={stopAgentThread}
                    onOpenSubagent={(tid) => void openSubagentThread(tid)}
                    onStopSubagent={stopSubagentRun}
                    onRefreshRunningAgents={refreshRunningAgents}
                    onOpenTasks={() => {
                      const rootTid = thread.parent_thread_id || thread.thread_id;
                      const hasSubagents = runningSubagents.some(
                        (r) => r.thread_id === rootTid || r.child_thread_id === thread.thread_id,
                      );
                      openInspectorTab(hasSubagents ? 'swarm' : 'tasks');
                    }}
                    prompt={prompt}
                    onPromptChange={setPrompt}
                    queuedMessages={queuedMessages}
                    pendingDraft={pendingDraft}
                    onQueueMessage={onQueueMessage}
                    onSendQueuedNow={onSendQueuedNow}
                    onEditQueued={onEditQueued}
                    onRemoveQueued={onRemoveQueued}
                    onRecallLastQueued={onRecallLastQueued}
                    onSend={(atts, promptText) => void sendTurn(promptText, atts)}
                    onCancel={() => void cancelTurn()}
                    tier={tier}
                    onTierChange={(nextTier) => void changeTier(nextTier)}
                    llmAutoApprove={llmAutoApprove}
                    onToggleLlmAutoApprove={(next) => void toggleLlmAutoApprove(next)}
                    approverModelLabel={approverModelLabel}
                    env={env}
                    onEnvChange={setEnv}
                    onConfigureRemote={() => setRemoteModalOpen(true)}
                    model={thread.model ?? selectedModel}
                    provider={thread.provider ?? selectedProvider}
                    providers={providers}
                    onSelectModel={(prov, mod) => void selectModel(prov, mod)}
                    reasoningEffort={reasoningEffort}
                    onSelectReasoningEffort={(eff) => void selectReasoningEffort(eff)}
                    sandboxBackends={sandboxBackends}
                    sandboxEnforcement={sandboxEnforcement}
                    agentMode={agentMode}
                    onAgentModeChange={(next) => void selectAgentMode(next)}
                    planGoal={shell.planGoal}
                    planSteps={shell.planSteps}
                    pendingPlanApproval={shell.pendingPlanApproval}
                    pendingQuestion={shell.pendingQuestion}
                    onViewPlanInSidebar={() => openInspectorTab('plan')}
                    onOpenPlanDoc={onOpenPlanDoc}
                    onOpenFile={(relPath) => openInspectorTab('file', undefined, relPath)}
                    onOpenWidget={onOpenWidget}
                    onSendWidgetPrompt={onSendWidgetPrompt}
                    onRequestUndo={onRequestUndo}
                    telemetry={telemetry}
                    onPin={(id, p) => void onPin(id, p)}
                    onOpenTelemetry={() => setTelemetryOpen((v) => !v)}
                    telemetryOpen={telemetryOpen}
                    onCloseTelemetry={() => setTelemetryOpen(false)}
                    onFork={(m, fromTurnId) => void forkThreadById(thread.thread_id, m, fromTurnId)}
                    onRenameTitle={(nextTitle) => void renameThreadById(thread.thread_id, nextTitle)}
                    onCompact={() => void sendTurn('/compact')}
                    onOpenCommands={() => openPalette('commands')}
                    railControls={railControls}
                    inspectorOpen={inspectorOpen}
                    onToggleInspector={() => setInspectorOpen((v) => !v)}
                    onAttach={() => void addProjectFolder()}
                    onOpenBrowser={() => openInspectorTab('browser')}
                    onOpenPlugins={() => setView('plugins')}
                    onQuoteText={quoteIntoPrompt}
                    onSideQuestion={askSideQuestion}
                    onViewChanges={() => openInspectorTab('review')}
                    onDismissCommandOutput={dismissCommandOutput}
                    onRunCommand={(cmd) => void runSlashCommand(cmd)}
                    composerFocusTrigger={threadComposerFocusSeq}
                    pendingQuote={pendingQuote}
                    error={composerError}
                    onDismissError={onDismissComposerError}
                    banner={banner}
                    onDismissBanner={() => setBanner(null)}
                    vimMode={vimMode}
                    sendShortcut={sendShortcut}
                    commands={allCommands}
                    onRunSlashCommand={(raw) => void runSlashCommand(raw)}
                    showWindowControls={!inspectorOpen && (!hasSplit || split.direction === 'vertical')}
                    isSplitPane={hasSplit}
                    isFocusedPane={split.focusedPane === 'primary'}
                    onSplitRight={() =>
                      split.splitRight(resolvedWorkspaceRoot || activeWorkspaceRoot || undefined)
                    }
                    onSplitDown={() =>
                      split.splitDown(resolvedWorkspaceRoot || activeWorkspaceRoot || undefined)
                    }
                    onReplaceWithNew={() => goNewConversation(false)}
                    onClosePane={hasSplit ? split.closePrimaryPane : undefined}
                    slotEntries={slotEntries}
                    slotConflicts={slotConflicts}
                    activity={activity}
                    onPluginNotify={handlePluginNotify}
                  />
                ) : (
                  <AppNewConversationPane
                    client={props.client}
                    railControls={props.railControls}
                    slotEntries={props.slotEntries}
                    slotConflicts={props.slotConflicts}
                    runningAgentThreads={props.runningAgentThreads}
                    runningSubagents={props.runningSubagents}
                    threadTitlesById={props.threadTitlesById}
                    resumeThread={props.resumeThread}
                    stopAgentThread={props.stopAgentThread}
                    stopSubagentRun={props.stopSubagentRun}
                    openSubagentThread={props.openSubagentThread}
                    refreshRunningAgents={props.refreshRunningAgents}
                    transportStatus={props.transportStatus}
                    statusText={props.statusText}
                    connecting={props.connecting}
                    opening={props.opening}
                    restartingServer={props.restartingServer}
                    ensureConnected={props.ensureConnected}
                    restartBackend={props.restartBackend}
                    banner={props.banner}
                    setBanner={props.setBanner}
                    resolvedWorkspaceRoot={props.resolvedWorkspaceRoot}
                    activeManagedProject={props.activeManagedProject}
                    workspaceOptions={props.workspaceOptions}
                    setActiveWorkspaceRoot={props.setActiveWorkspaceRoot}
                    setActiveProjectId={props.setActiveProjectId}
                    setNewConvFocusSeq={props.setNewConvFocusSeq}
                    addProjectFolder={props.addProjectFolder}
                    env={props.env}
                    setEnv={props.setEnv}
                    setRemoteError={props.setRemoteError}
                    setRemoteModalOpen={props.setRemoteModalOpen}
                    remoteEndpoint={props.remoteEndpoint}
                    tier={props.tier}
                    changeTier={props.changeTier}
                    llmAutoApprove={props.llmAutoApprove}
                    toggleLlmAutoApprove={props.toggleLlmAutoApprove}
                    approverModelLabel={props.approverModelLabel}
                    selectedModel={props.selectedModel}
                    selectedProvider={props.selectedProvider}
                    providers={props.providers}
                    selectModel={props.selectModel}
                    reasoningEffort={props.reasoningEffort}
                    selectReasoningEffort={props.selectReasoningEffort}
                    telemetry={props.telemetry}
                    newConvFocusSeq={props.newConvFocusSeq}
                    runSlashCommand={props.runSlashCommand}
                    openWorkspace={props.openWorkspace}
                    pickFolder={props.pickFolder}
                    setView={props.setView}
                    openPalette={props.openPalette}
                    telemetryOpen={props.telemetryOpen}
                    setTelemetryOpen={props.setTelemetryOpen}
                    vimMode={props.vimMode}
                    sendShortcut={props.sendShortcut}
                    allCommands={props.allCommands}
                    sandboxBackends={props.sandboxBackends}
                    selectedSandboxBackend={props.selectedSandboxBackend}
                    setSelectedSandboxBackend={props.setSelectedSandboxBackend}
                    agentMode={props.agentMode}
                    selectAgentMode={props.selectAgentMode}
                    activity={props.activity}
                    onPluginNotify={handlePluginNotify}
                    onOpenTiboPlugin={props.onOpenTiboPlugin}
                    isSplitPane={hasSplit}
                    isFocusedPane={split.focusedPane === 'primary'}
                    onClosePane={hasSplit ? split.closePrimaryPane : undefined}
                    showWindowControls={!inspectorOpen && (!hasSplit || split.direction === 'vertical')}
                  />
                )}
              </div>

              {split.secondaryPane && (
                <>
                  <div
                    role="separator"
                    aria-orientation={split.direction === 'vertical' ? 'horizontal' : 'vertical'}
                    aria-label={t('thread.split')}
                    onPointerDown={split.onDividerPointerDown}
                    onDoubleClick={split.resetRatio}
                    className={cx(
                      'app-no-drag z-20 shrink-0 transition-colors',
                      split.direction === 'vertical'
                        ? 'h-1 w-full cursor-row-resize border-y border-hairline'
                        : 'w-1 h-full cursor-col-resize border-x border-hairline',
                      split.resizing ? 'bg-primary/40' : 'bg-surface-container-low hover:bg-primary/25',
                    )}
                  />
                  <div
                    style={{
                      flexBasis: `${(1 - split.splitRatio) * 100}%`,
                      flexGrow: 1,
                      flexShrink: 1,
                    }}
                    className="flex min-h-0 min-w-0 flex-col overflow-hidden"
                  >
                    <SplitThreadPane
                      key={split.secondaryPane.paneId}
                      pane={split.secondaryPane}
                      isFocused={split.focusedPane === 'secondary'}
                      onFocus={() => split.setFocusedPane('secondary')}
                      onSplitRight={() =>
                        split.splitRight(resolvedWorkspaceRoot || activeWorkspaceRoot || undefined)
                      }
                      onSplitDown={() =>
                        split.splitDown(resolvedWorkspaceRoot || activeWorkspaceRoot || undefined)
                      }
                      onReplaceWithNew={() =>
                        split.setSecondaryThreadId(
                          null,
                          resolvedWorkspaceRoot || activeWorkspaceRoot || undefined,
                        )
                      }
                      onClosePane={split.closeSecondaryPane}
                      onSelectPaneThread={(tid) => split.setSecondaryThreadId(tid)}
                      isThreadOpenElsewhere={split.isThreadOpenElsewhere}
                      onSecondaryThreadChange={split.setSecondaryThread}
                      onPendingApprovalChange={split.setSecondaryPendingApproval}
                      client={client}
                      transportStatus={transportStatus}
                      serverReloadSeq={transportStatus.connected ? 1 : 0}
                      recentThreads={recentThreads}
                      managedProjects={managedProjects}
                      resolvedWorkspaceRoot={resolvedWorkspaceRoot}
                      activeManagedProject={props.activeManagedProject}
                      workspaceOptions={props.workspaceOptions}
                      setActiveWorkspaceRoot={props.setActiveWorkspaceRoot}
                      setActiveProjectId={props.setActiveProjectId}
                      addProjectFolder={addProjectFolder}
                      pickFolder={props.pickFolder}
                      providers={providers}
                      selectedProvider={selectedProvider}
                      selectedModel={selectedModel}
                      tier={tier}
                      changeTier={changeTier}
                      llmAutoApprove={llmAutoApprove}
                      toggleLlmAutoApprove={toggleLlmAutoApprove}
                      approverModelLabel={approverModelLabel}
                      env={env}
                      setEnv={setEnv}
                      reasoningEffort={reasoningEffort}
                      selectReasoningEffort={selectReasoningEffort}
                      selectModel={selectModel}
                      agentMode={agentMode}
                      selectAgentMode={selectAgentMode}
                      sandboxBackends={sandboxBackends}
                      selectedSandboxBackend={props.selectedSandboxBackend}
                      setSelectedSandboxBackend={props.setSelectedSandboxBackend}
                      sandboxEnforcement={sandboxEnforcement}
                      allCommands={allCommands}
                      vimMode={vimMode}
                      sendShortcut={sendShortcut}
                      inspectorOpen={inspectorOpen}
                      setInspectorOpen={setInspectorOpen}
                      openInspectorTab={openInspectorTab}
                      openPalette={openPalette}
                      setView={setView}
                      setRemoteModalOpen={setRemoteModalOpen}
                      setRemoteError={props.setRemoteError}
                      remoteEndpoint={props.remoteEndpoint}
                      slotEntries={slotEntries}
                      slotConflicts={slotConflicts}
                      activity={activity}
                      onPluginNotify={handlePluginNotify}
                      runningBackgroundCount={runningBackgroundCount}
                      runningAgentThreads={runningAgentThreads}
                      runningSubagents={runningSubagents}
                      threadTitlesById={threadTitlesById}
                      stopAgentThread={stopAgentThread}
                      stopSubagentRun={stopSubagentRun}
                      refreshRunningAgents={refreshRunningAgents}
                      onOpenPlanDoc={onOpenPlanDoc}
                      onOpenWidget={onOpenWidget}
                      refreshRecentThreads={async () => undefined}
                      refreshExtensions={refreshExtensions}
                      onServerReloadNeeded={() => setServerReloadSeq((n) => n + 1)}
                      onDiffRefreshNeeded={() => undefined}
                      onTasksRefreshNeeded={() => undefined}
                      onOpenTiboPlugin={props.onOpenTiboPlugin}
                      archivedThreadIds={archivedThreadIds}
                      showWindowControls={!inspectorOpen && split.direction === 'horizontal'}
                    />
                  </div>
                </>
              )}

              <SplitDropOverlay zone={dragZone} />
            </div>

            {inspectorThread && (
              <AppInspectorSlot
                open={inspectorOpen}
                client={client}
                thread={inspectorThread}
                providers={providers}
                selectedProvider={selectedProvider}
                selectedModel={selectedModel}
                sendShortcut={sendShortcut}
                vimMode={vimMode}
                streamStore={streamStore}
                onClose={() => setInspectorOpen(false)}
                onOpenPlugins={() => setView('plugins')}
                onOpenThread={(tid) => void resumeThread(tid)}
                refreshToken={diffRefresh + tasksRefreshToken}
                tabRequest={inspectorTabRequest}
                planDoc={planDoc}
                widgetDoc={widgetDoc}
                onSendWidgetPrompt={onSendWidgetPrompt}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
});
