/**
 * Tobi Desktop renderer root (`App` shell).
 *
 * Delegates state and hook wiring to `useAppController`, rendering only the
 * active shell surface (`LeftRail`, `AppMainContent`, `AppOverlays`, and
 * lazy `UndoTurnModal`). Zero re-renders per streaming token.
 */
import { Suspense, lazy, useCallback, useMemo } from 'react';
import { isLocalRestartableTransport } from '../../rpc/client';
import type { PendingApproval } from '../../rpc/protocol';
import { APP_VERSION } from '../appVersion';
import { CollapsedRailBar, LeftRail } from './LeftRail';
import { createPortal } from 'react-dom';
import { TobiLogoMark, WindowControls, isMacDesktop, useDelayedFlag } from './ui';
import { AppMainContent } from './app/AppMainContent';
import { AppOverlays } from './app/AppOverlays';
import { ThemeWallpaperLayer } from './app/ThemeWallpaperLayer';
import { normalizeSlotPath } from './plugins/PluginSlotHost';
import { AppOnboardingScreen, AppSettingsScreen, BridgeMissingView } from './app/AppSecondaryViews';
import { useAppController } from './app/useAppController';

const LazyUndoTurnModal = lazy(() =>
  import('./stream/UndoTurnModal').then((m) => ({ default: m.UndoTurnModal })),
);

/**
 * Combine primary and secondary split-pane pending approvals into a single
 * deduplicated list, prioritizing the focused pane's approvals first.
 */
export function computeEffectivePending(
  primaryPending: PendingApproval[],
  secondaryPending: PendingApproval | null,
  focusedPane: 'primary' | 'secondary',
): PendingApproval[] {
  if (!secondaryPending) return primaryPending;
  if (primaryPending.length === 0) return [secondaryPending];
  const seen = new Set<string>();
  const ordered =
    focusedPane === 'secondary'
      ? [secondaryPending, ...primaryPending]
      : [...primaryPending, secondaryPending];
  const merged: PendingApproval[] = [];
  for (const ap of ordered) {
    if (!seen.has(ap.approval_id)) {
      seen.add(ap.approval_id);
      merged.push(ap);
    }
  }
  return merged;
}

/** Root React application component for Tobi Desktop. */
export function App() {
  const {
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
  } = useAppController();

  const showBootLoading = useDelayedFlag(s.onboarded === null, 300, 500);
  const openThreadIds = useMemo(
    () => [s.thread?.thread_id, split.secondaryPane?.threadId].filter((id): id is string => Boolean(id)),
    [s.thread?.thread_id, split.secondaryPane?.threadId],
  );
  const effectivePending = useMemo(
    () =>
      computeEffectivePending(
        s.pending,
        split.secondaryPendingApproval,
        split.focusedPane,
      ),
    [s.pending, split.secondaryPendingApproval, split.focusedPane],
  );
  const handleDismissComposerError = useCallback(() => s.setComposerError(null), [s.setComposerError]);
  const handleRequestUndo = useCallback((turnId: string) => void actions.requestUndo(turnId), [actions.requestUndo]);
  const handleOpenProviderSettings = useCallback(
    (providerId?: string) => {
      s.setSettingsScope('user');
      s.setSettingsProjectKey(null);
      s.setSettingsInitialCategory('models');
      s.setSettingsInitialProviderName(providerId ?? null);
      s.setView('settings');
    },
    [s.setSettingsScope, s.setSettingsProjectKey, s.setSettingsInitialCategory, s.setSettingsInitialProviderName, s.setView],
  );
  const handleOpenAutomationSettings = useCallback(() => {
    s.setSettingsScope('user');
    s.setSettingsProjectKey(null);
    s.setSettingsInitialCategory('automations');
    s.setView('settings');
  }, [s.setSettingsScope, s.setSettingsProjectKey, s.setSettingsInitialCategory, s.setView]);
  const handleOpenTiboPlugin = useCallback(() => {
    s.setPluginsFocus({
      tab: 'marketplace',
      capabilityFilter: 'providers',
      query: 'chatgpt',
      autoSelectQuery: true,
      nonce: Date.now(),
    });
    s.setView('plugins');
  }, [s.setPluginsFocus, s.setView]);

  if (typeof window === 'undefined' || !window.tobi) return <BridgeMissingView />;

  if (s.onboarded === null) {
    return (
      <div className="flex h-full items-center justify-center bg-surface-container-lowest">
        {showBootLoading && (
          <div
            aria-label="Loading"
            className="tobi-view-in flex h-11 w-11 items-center justify-center rounded-2xl bg-surface-container-low text-on-surface-variant shadow-xs"
          >
            <span className="animate-pulse">
              <TobiLogoMark size={24} />
            </span>
          </div>
        )}
      </div>
    );
  }

  if (!s.onboarded) {
    return (
      <AppOnboardingScreen
        client={s.client}
        theme={s.theme}
        setTheme={s.setTheme}
        recentWorkspaces={s.recentWorkspaces}
        pickFolder={workspace.pickFolder}
        setOnboarded={s.setOnboarded}
        refreshProviders={bootstrap.refreshProviders}
        openWorkspace={workspace.openWorkspace}
      />
    );
  }

  const isSettingsView = s.view === 'settings';
  const canGoBack = s.navHistory.index > 0;
  const canGoForward = s.navHistory.index < s.navHistory.items.length - 1;
  const primaryActiveThreadId =
    s.thread?.subagent_meta && s.thread.parent_thread_id
      ? s.thread.parent_thread_id
      : (s.thread?.thread_id ?? null);
  const railActiveThreadId =
    split.focusedPane === 'secondary' && split.secondaryPane?.threadId
      ? split.secondaryPane.threadId
      : primaryActiveThreadId;
  const handleNewConversation = () => {
    if (split.secondaryPane && split.focusedPane === 'secondary') {
      split.setSecondaryThreadId(
        null,
        derived.resolvedWorkspaceRoot || s.activeWorkspaceRoot || undefined,
      );
    } else {
      workspace.goNewConversation();
    }
  };
  const railControls = s.railCollapsed ? (
    <CollapsedRailBar
      onToggleCollapse={() => s.setRailCollapsed(false)}
      canGoBack={canGoBack}
      canGoForward={canGoForward}
      onBack={workspace.goBack}
      onForward={workspace.goForward}
      onSearch={() => s.openPalette('threads')}
      onNewConversation={handleNewConversation}
    />
  ) : undefined;

  const hasWindowsSideRail =
    !isMacDesktop() &&
    s.slotEntries.some((e) => {
      const canon = normalizeSlotPath(e.canonical_slot ?? e.slot ?? '');
      return canon === 'workbench.side_panel' || canon === 'workbench.right_rail';
    });

  return (
    <>
      <ThemeWallpaperLayer endpoint={s.transportStatus?.endpoint} />
      {hasWindowsSideRail &&
        !isSettingsView &&
        typeof document !== 'undefined' &&
        createPortal(
          <div className="fixed top-0 right-0 z-30 flex h-12 items-center pr-2 app-no-drag">
            <WindowControls />
          </div>,
          document.body,
        )}
      {isSettingsView && (
        <div className="relative z-10 h-full w-full">
          <AppSettingsScreen
          client={s.client}
          resolvedWorkspaceRoot={derived.resolvedWorkspaceRoot}
          projects={derived.projects}
          workspaceOptions={derived.workspaceOptions}
          managedProjects={s.managedProjects}
          visibleWorkspaces={derived.visibleWorkspaces}
          settingsProjectKey={s.settingsProjectKey}
          settingsScope={s.settingsScope}
          settingsInitialCategory={s.settingsInitialCategory}
          settingsInitialProviderName={s.settingsInitialProviderName}
          transportStatus={s.transportStatus}
          restartingServer={s.restartingServer}
          slotEntries={s.slotEntries}
          slotConflicts={s.slotConflicts}
          archivedThreads={derived.archivedThreadItems}
          onOpenArchivedThread={(id) => {
            s.setSettingsInitialCategory(null);
            s.setSettingsInitialProviderName(null);
            s.setView('conversation');
            void workspace.resumeThread(id);
          }}
          onUnarchiveThread={actions.unarchiveThread}
          onDeleteThread={actions.deleteThread}
          onRestoreAllArchived={actions.unarchiveAllThreads}
          onDeleteAllArchived={actions.deleteAllArchivedThreads}
          setSettingsInitialCategory={s.setSettingsInitialCategory}
          setSettingsInitialProviderName={s.setSettingsInitialProviderName}
          onOpenProviderPlugins={() => {
            s.setPluginsFocus({
              tab: 'marketplace',
              capabilityFilter: 'providers',
              nonce: Date.now(),
            });
            s.setView('plugins');
          }}
          onOpenPluginDetail={(pluginId) => {
            s.setPluginsFocus({
              tab: 'installed',
              pluginId,
              nonce: Date.now(),
            });
            s.setView('plugins');
          }}
          setView={s.setView}
          setActiveWorkspaceRoot={s.setActiveWorkspaceRoot}
          setActiveProjectId={s.setActiveProjectId}
          setTheme={s.setTheme}
          applySettingsValues={bootstrap.applySettingsValues}
          refreshProjects={bootstrap.refreshProjects}
          refreshRecentThreads={bootstrap.refreshRecentThreads}
          refreshProviders={bootstrap.refreshProviders}
          refreshExtensions={bootstrap.refreshExtensions}
          restartBackend={restartBackend}
        />
        </div>
      )}

      <div
        data-tobi-side-rail={hasWindowsSideRail ? '1' : undefined}
        className={isSettingsView ? 'hidden' : 'relative z-10 flex h-full min-h-0'}
      >
      <LeftRail
        activeView={s.view}
        onNavigate={(v) => {
          if (v === 'settings') {
            s.setSettingsScope('user');
            s.setSettingsProjectKey(null);
            s.setSettingsInitialCategory(null);
          }
          s.setView(v);
        }}
        onNewConversation={handleNewConversation}
        threads={derived.visibleThreads}
        workspaces={derived.visibleWorkspaces}
        managedProjects={s.managedProjects}
        activeThreadId={railActiveThreadId}
        openThreadIds={openThreadIds}
        appVersion={APP_VERSION}
        onZoom={bootstrap.handleZoom}
        onCheckUpdates={bootstrap.handleCheckUpdates}
        pinnedThreadIds={s.pinnedThreads}
        pinnedProjects={s.pinnedProjects}
        unreadThreadIds={s.unreadThreads}
        archivedThreads={derived.archivedThreadItems}
        onSelectThread={(id) => {
          if (id === s.thread?.thread_id) {
            s.setView('conversation');
            split.setFocusedPane('primary');
            return;
          }
          if (split.secondaryPane && id === split.secondaryPane.threadId) {
            s.setView('conversation');
            split.setFocusedPane('secondary');
            return;
          }
          if (split.secondaryPane && split.focusedPane === 'secondary') {
            split.setSecondaryThreadId(id);
            return;
          }
          void workspace.resumeThread(id);
        }}
        onOpenThreadInSplit={(id, dir) => split.openInSplit(id, dir)}
        onNewConversationInProject={(wsRoot, projId) => workspace.goNewConversation(true, wsRoot, projId)}
        onOpenProjectSettings={workspace.openProjectSettings}
        onRemoveProject={workspace.removeProjectFromSidebar}
        onRenameThread={(id, nextTitle) => void actions.renameThreadById(id, nextTitle)}
        onTogglePinThread={actions.togglePinThread}
        onTogglePinProject={actions.togglePinProject}
        onToggleUnreadThread={actions.toggleUnreadThread}
        onForkThread={(id, mode) => void actions.forkThreadById(id, mode)}
        onArchiveThread={actions.archiveThread}
        onUnarchiveThread={actions.unarchiveThread}
        onDeleteThread={actions.deleteThread}
        onOpenArchivedSettings={() => {
          s.setSettingsScope('user');
          s.setSettingsProjectKey(null);
          s.setSettingsInitialCategory('archived');
          s.setView('settings');
        }}
        threadMeta={derived.threadMeta}
        onAddProject={() => void workspace.addProjectFolder()}
        onSearch={() => s.openPalette('threads')}
        onOpenCommandPalette={() => s.openPalette('commands')}
        folderCollapseCmd={s.folderCollapseCmd}
        canGoBack={canGoBack}
        canGoForward={canGoForward}
        onBack={workspace.goBack}
        onForward={workspace.goForward}
        collapsed={s.railCollapsed}
        onToggleCollapse={() => s.setRailCollapsed((v) => !v)}
        pluginRailViews={pluginRailViews}
        activePluginViewKey={
          s.activePluginView ? `${s.activePluginView.plugin_id}:${s.activePluginView.view_id}` : null
        }
        onSelectPluginView={(pv) => {
          s.setActivePluginView(pv);
          s.setView('plugin_view');
        }}
        canRestartServer={isLocalRestartableTransport(s.transportStatus)}
        restartingServer={s.restartingServer}
        onRestartServer={() => void restartBackend()}
      />

      <AppMainContent
        view={s.view}
        showThread={Boolean(s.view === 'conversation' && s.thread)}
        client={s.client}
        thread={s.thread}
        streamStore={s.streamStore}
        shell={s.shell}
        recentThreads={s.recentThreads}
        visibleThreads={derived.visibleThreads}
        visibleWorkspaces={derived.visibleWorkspaces}
        resolvedWorkspaceRoot={derived.resolvedWorkspaceRoot}
        activeWorkspaceRoot={s.activeWorkspaceRoot}
        activeManagedProject={derived.activeManagedProject}
        workspaceOptions={derived.workspaceOptions}
        pluginsFocus={s.pluginsFocus}
        telemetry={s.telemetry}
        telemetryOpen={s.telemetryOpen}
        setTelemetryOpen={s.setTelemetryOpen}
        railControls={railControls}
        serverReloadSeq={s.serverReloadSeq}
        setServerReloadSeq={s.setServerReloadSeq}
        refreshExtensions={bootstrap.refreshExtensions}
        refreshProviders={bootstrap.refreshProviders}
        onOpenProviderSettings={handleOpenProviderSettings}
        handleSwitchThread={actions.handleSwitchThread}
        handleThreadsReloaded={actions.handleThreadsReloaded}
        archivedThreadIds={s.archivedThreads}
        activePluginView={s.activePluginView}
        setBanner={s.setBanner}
        banner={s.banner}
        connectionError={s.connectionError}
        composerError={s.composerError}
        onDismissComposerError={handleDismissComposerError}
        resumeThread={workspace.resumeThread}
        running={running}
        runningBackgroundCount={s.runningBackgroundCount}
        runningAgentThreads={agents.runningAgentThreads}
        runningSubagents={s.runningSubagents}
        threadTitlesById={agents.threadTitlesById}
        stopAgentThread={agents.stopAgentThread}
        stopSubagentRun={agents.stopSubagentRun}
        openSubagentThread={agents.openSubagentThread}
        refreshRunningAgents={agents.refreshRunningAgents}
        planDoc={s.planDoc}
        onOpenPlanDoc={openPlanDoc}
        widgetDoc={s.widgetDoc}
        onOpenWidget={openWidgetDoc}
        onSendWidgetPrompt={sendWidgetPrompt}
        openInspectorTab={actions.openInspectorTab}
        promptStore={s.promptStore}
        setPrompt={s.setPrompt}
        queuedMessages={queue.activeQueuedMessages}
        pendingDraft={queue.pendingComposerDraft}
        onQueueMessage={queue.enqueueMessage}
        onSendQueuedNow={queue.sendQueuedMessageNow}
        onEditQueued={queue.editQueuedMessage}
        onRemoveQueued={queue.removeQueuedMessage}
        onRecallLastQueued={queue.recallLastQueuedMessage}
        sendTurn={actions.sendTurn}
        cancelTurn={actions.cancelTurn}
        tier={s.tier}
        changeTier={actions.changeTier}
        llmAutoApprove={s.llmAutoApprove}
        toggleLlmAutoApprove={actions.toggleLlmAutoApprove}
        approverModelLabel={s.approverModelLabel}
        env={s.env}
        setEnv={s.setEnv}
        setRemoteModalOpen={s.setRemoteModalOpen}
        setRemoteError={s.setRemoteError}
        remoteEndpoint={s.remoteEndpoint}
        selectedModel={s.selectedModel}
        selectedProvider={s.selectedProvider}
        providers={s.providers}
        selectModel={actions.selectModel}
        reasoningEffort={s.reasoningEffort}
        selectReasoningEffort={actions.selectReasoningEffort}
        agentMode={s.agentMode}
        selectAgentMode={actions.selectAgentMode}
        onRequestUndo={handleRequestUndo}
        onPin={actions.onPin}
        forkThreadById={actions.forkThreadById}
        renameThreadById={actions.renameThreadById}
        openPalette={s.openPalette}
        inspectorOpen={s.inspectorOpen}
        setInspectorOpen={s.setInspectorOpen}
        addProjectFolder={workspace.addProjectFolder}
        setView={s.setView}
        quoteIntoPrompt={actions.quoteIntoPrompt}
        askSideQuestion={actions.askSideQuestion}
        dismissCommandOutput={actions.dismissCommandOutput}
        runSlashCommand={actions.runSlashCommand}
        threadComposerFocusSeq={s.threadComposerFocusSeq}
        newConvFocusSeq={s.newConvFocusSeq}
        setNewConvFocusSeq={s.setNewConvFocusSeq}
        pendingQuote={s.pendingQuote}
        vimMode={s.vimMode}
        sendShortcut={s.sendShortcut}
        inspectorKeepAliveLimit={s.inspectorKeepAliveLimit}
        allCommands={actions.allCommands}
        slotEntries={s.slotEntries}
        slotConflicts={s.slotConflicts}
        activity={derived.activity}
        diffRefresh={s.diffRefresh}
        tasksRefreshToken={s.tasksRefreshToken}
        inspectorTabRequest={s.inspectorTabRequest}
        transportStatus={s.transportStatus}
        statusText={statusText}
        connecting={s.connecting}
        opening={s.opening}
        restartingServer={s.restartingServer}
        ensureConnected={bootstrap.ensureConnected}
        restartBackend={restartBackend}
        setActiveWorkspaceRoot={s.setActiveWorkspaceRoot}
        setActiveProjectId={s.setActiveProjectId}
        openWorkspace={workspace.openWorkspace}
        pickFolder={workspace.pickFolder}
        sandboxBackends={s.sandboxBackends}
        selectedSandboxBackend={s.selectedSandboxBackend}
        setSelectedSandboxBackend={s.setSelectedSandboxBackend}
        sandboxEnforcement={s.sandboxEnforcement}
        managedProjects={s.managedProjects}
        goNewConversation={workspace.goNewConversation}
        split={split}
        onOpenAutomationSettings={handleOpenAutomationSettings}
        onOpenTiboPlugin={handleOpenTiboPlugin}
      />

      <AppOverlays
        client={s.client}
        slotEntries={s.slotEntries}
        slotConflicts={s.slotConflicts}
        thread={
          split.focusedPane === 'secondary' && split.secondaryThread
            ? split.secondaryThread
            : (s.thread ?? (effectivePending.length > 0 ? split.secondaryThread : null))
        }
        activity={derived.activity}
        pending={effectivePending}
        paletteOpen={s.paletteOpen}
        paletteScope={s.paletteScope}
        setPaletteOpen={s.setPaletteOpen}
        desktopCommands={desktopCommands}
        visibleThreads={derived.visibleThreads}
        archivedThreads={derived.archivedThreadItems}
        resolvedWorkspaceRoot={derived.resolvedWorkspaceRoot}
        workspaceOptions={derived.workspaceOptions}
        resumeThread={workspace.resumeThread}
        openInspectorTab={actions.openInspectorTab}
        setView={s.setView}
        setPrompt={s.setPrompt}
        setNewConvFocusSeq={s.setNewConvFocusSeq}
        goNewConversation={workspace.goNewConversation}
        setSettingsScope={s.setSettingsScope}
        setSettingsProjectKey={s.setSettingsProjectKey}
        setSettingsInitialCategory={s.setSettingsInitialCategory}
        commandOutputModal={s.commandOutputModal}
        setCommandOutputModal={s.setCommandOutputModal}
        onPin={actions.onPin}
        runSlashCommand={actions.runSlashCommand}
        remoteModalOpen={s.remoteModalOpen}
        setRemoteModalOpen={s.setRemoteModalOpen}
        remoteEndpoint={s.remoteEndpoint}
        setRemoteEndpoint={s.setRemoteEndpoint}
        remoteToken={s.remoteToken}
        setRemoteToken={s.setRemoteToken}
        remoteError={s.remoteError}
        remoteBusy={s.remoteBusy}
        transportStatus={s.transportStatus}
        setEnv={s.setEnv}
        ensureConnected={bootstrap.ensureConnected}
        connectRemoteServer={workspace.connectRemoteServer}
        setBanner={s.setBanner}
      />

      {actions.undoModal.open && (
        <Suspense fallback={null}>
          <LazyUndoTurnModal
            open={actions.undoModal.open}
            loading={actions.undoModal.loading}
            busy={actions.undoModal.busy}
            preview={actions.undoModal.preview}
            error={actions.undoModal.error}
            onCancel={actions.cancelUndo}
            onConfirm={(restore) => void actions.confirmUndo(restore)}
          />
        </Suspense>
      )}
      </div>
    </>
  );
}
