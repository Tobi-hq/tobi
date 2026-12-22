/**
 * Inspector — resizable right-hand workbench with a browser-style closable tab
 * bar and `+` tool launcher (Review, Files, Terminal, Browser, Side Question,
 * Tasks, Plugins, and plugin-contributed inspector tabs).
 *
 * Pure JSON-RPC client: never accesses local fs, git, or sockets directly.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ProviderSummary, WidgetPayload } from '../../rpc/protocol';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import { DeclarativeUiRenderer } from './plugins/DeclarativeUiRenderer';
import { entryLayer } from './plugins/PluginSlotHost';
import { SandboxedWebview } from './plugins/SandboxedWebview';
import { IntelligentWidgetCard } from './stream/IntelligentWidgetCard';
import { SideQuestionPane } from './SideQuestionPane';
import { TasksPane } from './TasksPane';
import { TerminalPane } from './TerminalPane';
import { SwarmBoardPane } from './panes/SwarmBoardPane';
import { EmptyState, ResizeOverlay, ScrollArea, cx, usePanelResize } from './ui';
import {
  FileViewerPane,
  FilesExplorerPane,
  PLAN_DOC_PATH,
  type PlanDocument,
} from './inspector/FilesPanes';
import { InspectorBrowserTab } from './inspector/InspectorBrowserTab';
import { InspectorContextTab } from './inspector/InspectorContextTab';
import { InspectorLauncher } from './inspector/InspectorLauncher';
import { InspectorPluginsTab } from './inspector/InspectorPluginsTab';
import { InspectorSandboxTab } from './inspector/InspectorSandboxTab';
import { InspectorTabStrip } from './inspector/InspectorTabStrip';
import type { InspectorTabRequest } from './inspector/inspectorTypes';
import { ReviewDiffPane } from './inspector/ReviewDiffPane';
import { useInspectorState } from './inspector/useInspectorState';

export type { InspectorTabRequest } from './inspector/inspectorTypes';

interface Props {
  open?: boolean;
  client: TobiRpcClient;
  threadId: string;
  rootThreadId?: string;
  threadTitle?: string;
  workspaceRoot?: string;
  providers?: ProviderSummary[];
  provider?: string;
  model?: string;
  sendShortcut?: 'enter' | 'ctrl-enter';
  vimMode?: boolean;
  terminalLines?: { id: string; text: string; tone: 'normal' | 'add' | 'del' | 'muted' }[];
  onClose?: () => void;
  onOpenPlugins?: () => void;
  onOpenThread?: (threadId: string) => void;
  refreshToken?: number;
  tabRequest?: InspectorTabRequest | null;
  planDoc?: PlanDocument | null;
  widgetDoc?: WidgetPayload | null;
  onSendWidgetPrompt?: (text: string) => void;
}

/** Resizable right-hand Inspector workbench panel. */
export const Inspector = memo(function Inspector({
  open = true,
  client,
  threadId,
  rootThreadId,
  threadTitle,
  workspaceRoot,
  providers = [],
  provider,
  model,
  sendShortcut = 'enter',
  vimMode = false,
  onClose,
  onOpenPlugins,
  onOpenThread,
  refreshToken,
  tabRequest,
  planDoc = null,
  widgetDoc = null,
  onSendWidgetPrompt,
}: Props) {
  const { t } = useI18n();
  const shellRef = useRef<HTMLDivElement>(null);
  const {
    width,
    resizing,
    handleProps: resizeHandleProps,
    resetWidth,
  } = usePanelResize({
    storageKey: 'tobi.desktop.inspectorWidth.v1',
    defaultWidth: 560,
    minWidth: 320,
    maxWidth: 960,
    edge: 'left',
    minRemainingCenter: 420,
  });

  const state = useInspectorState({
    open,
    client,
    threadId,
    refreshToken,
    tabRequest,
    onClose,
  });

  const tabStripRef = useRef<HTMLDivElement>(null);
  const tabItemRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const [tabOverflow, setTabOverflow] = useState<{ left: boolean; right: boolean }>({
    left: false,
    right: false,
  });

  const updateTabOverflow = useCallback(() => {
    const el = tabStripRef.current;
    if (!el) {
      setTabOverflow({ left: false, right: false });
      return;
    }
    const left = el.scrollLeft > 4;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 4;
    setTabOverflow((prev) =>
      prev.left === left && prev.right === right ? prev : { left, right },
    );
  }, []);

  useEffect(() => {
    updateTabOverflow();
    const el = tabStripRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(updateTabOverflow);
    ro.observe(el);
    return () => ro.disconnect();
  }, [state.tabs.length, updateTabOverflow]);

  useEffect(() => {
    if (!state.activeTab?.id) return;
    tabItemRefs.current[state.activeTab.id]?.scrollIntoView({
      inline: 'nearest',
      block: 'nearest',
    });
    updateTabOverflow();
  }, [state.activeTab?.id, state.tabs.length, updateTabOverflow]);

  useEffect(() => {
    if (shellRef.current) {
      shellRef.current.inert = !open;
    }
  }, [open]);

  const scrollTabsBy = useCallback((delta: number) => {
    tabStripRef.current?.scrollBy({ left: delta, behavior: 'smooth' });
  }, []);

  const activeTab = state.activeTab;
  const activeTabRefreshing =
    (activeTab?.kind === 'review' && state.loading) ||
    (activeTab?.kind === 'files' &&
      (state.filesLoading ||
        Boolean(
          state.selectedExplorerFile &&
            state.selectedExplorerFile !== PLAN_DOC_PATH &&
            state.fileLoadingPath === state.selectedExplorerFile,
        ))) ||
    (activeTab?.kind === 'file' &&
      Boolean(activeTab.filePath && state.fileLoadingPath === activeTab.filePath)) ||
    (activeTab?.kind === 'plugins' && state.pluginsLoading);

  const canRefresh =
    activeTab?.kind === 'review' ||
    activeTab?.kind === 'context' ||
    activeTab?.kind === 'files' ||
    activeTab?.kind === 'file' ||
    activeTab?.kind === 'plugins' ||
    activeTab?.kind === 'swarm' ||
    activeTab?.kind === 'tasks' ||
    activeTab?.kind === 'browser' ||
    activeTab?.kind === 'plugin_view';

  const terminalTabs = useMemo(
    () => state.tabs.filter((tab) => tab.kind === 'terminal'),
    [state.tabs],
  );
  const btwTabs = useMemo(() => state.tabs.filter((tab) => tab.kind === 'btw'), [state.tabs]);

  return (
    <div
      ref={shellRef}
      aria-hidden={!open}
      style={{ width: open ? width : 0 }}
      className={cx(
        'relative flex h-full shrink-0 overflow-hidden',
        !resizing && 'transition-[width] duration-[240ms] ease-move motion-reduce:transition-none',
      )}
    >
      <aside
        style={{ width }}
        className={cx(
          'relative flex h-full shrink-0 flex-col border-l border-hairline bg-surface-container-low min-w-0',
          !resizing &&
            'transition-[opacity,transform] duration-[160ms] ease-move motion-reduce:transition-none',
          open ? 'opacity-100 translate-x-0' : 'pointer-events-none opacity-0 translate-x-2',
        )}
      >
        {open && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize side workbench"
            onDoubleClick={resetWidth}
            {...resizeHandleProps}
            className={cx(
              'app-no-drag absolute inset-y-0 -left-1 z-20 w-2 cursor-col-resize transition-colors',
              resizing ? 'bg-primary/35' : 'hover:bg-primary/25',
            )}
          />
        )}
        <ResizeOverlay active={resizing} />

        <InspectorTabStrip
          tabs={state.tabs}
          activeTab={activeTab}
          diffFileCount={state.files.length}
          tabStripRef={tabStripRef}
          tabItemRefs={tabItemRefs}
          tabOverflow={tabOverflow}
          canRefresh={canRefresh}
          activeTabRefreshing={activeTabRefreshing}
          onUpdateOverflow={updateTabOverflow}
          onScrollTabsBy={scrollTabsBy}
          onSelectTab={state.setActiveTabId}
          onCloseTab={state.closeTab}
          onOpenLauncher={state.openLauncherTab}
          onRefresh={() => void state.refreshActiveTab()}
          onClose={onClose}
        />

        {(!activeTab || activeTab.kind === 'launcher') && (
          <InspectorLauncher
            pluginViews={state.inspectorPluginViews}
            tasks={state.launcherTasks}
            runs={state.launcherRuns}
            onOpenTool={(kind) => state.openOrFocusTool(kind)}
            onOpenPluginView={state.openPluginViewTab}
          />
        )}

        {activeTab?.kind === 'review' && (
          <div key={activeTab.id} className="tobi-view-in flex min-h-0 flex-1 flex-col">
            <ReviewDiffPane
              files={state.files}
              current={state.current}
              diff={state.diff}
              gitStatus={state.gitStatus}
              diffError={state.diffError}
              loading={state.loading}
              selectedDiffFile={state.selectedDiffFile}
              setSelectedDiffFile={state.setSelectedDiffFile}
              reviewScope={state.reviewScope}
              onChangeScope={(scope) => {
                state.setReviewScope(scope);
                state.setReviewTurnFilter(null);
                void state.loadDiff({ scope, turnFilter: null });
              }}
              turnFilter={state.reviewTurnFilter}
              onClearTurnFilter={() => {
                state.setReviewScope('uncommitted');
                state.setReviewTurnFilter(null);
                void state.loadDiff({ scope: 'uncommitted', turnFilter: null });
              }}
              ignoreWhitespace={state.ignoreWhitespace}
              onToggleIgnoreWhitespace={() => {
                const next = !state.ignoreWhitespace;
                state.setIgnoreWhitespace(next);
                void state.loadDiff({ ignoreWhitespace: next });
              }}
              focusDiffFile={state.focusDiffFile}
              onRefreshDiff={() => void state.loadDiff()}
              client={client}
              threadId={threadId}
              onOpenFile={state.openFileInExplorer}
            />
          </div>
        )}

        {activeTab?.kind === 'widget' && (
          <div key={activeTab.id} className="tobi-view-in flex min-h-0 flex-1 flex-col">
            {widgetDoc ? (
              <IntelligentWidgetCard
                key={widgetDoc.widget_id}
                widget={widgetDoc}
                mode="inspector"
                onSendWidgetPrompt={onSendWidgetPrompt}
              />
            ) : (
              <EmptyState icon="auto_awesome" title={t('widget.emptyTitle')} />
            )}
          </div>
        )}

        {activeTab?.kind === 'files' && (
          <div key={activeTab.id} className="tobi-view-in flex min-h-0 flex-1 flex-col">
            <FilesExplorerPane
              entries={state.entries}
              fileQuery={state.fileQuery}
              setFileQuery={state.setFileQuery}
              filesLoading={state.filesLoading}
              filesError={state.filesError}
              selectedPath={state.selectedExplorerFile}
              onSelectFile={state.selectExplorerFile}
              fileData={
                state.selectedExplorerFile && state.selectedExplorerFile !== PLAN_DOC_PATH
                  ? state.fileCache[state.selectedExplorerFile]
                  : undefined
              }
              fileError={
                state.selectedExplorerFile && state.selectedExplorerFile !== PLAN_DOC_PATH
                  ? state.fileErrors[state.selectedExplorerFile]
                  : undefined
              }
              fileLoading={Boolean(
                state.selectedExplorerFile &&
                  state.selectedExplorerFile !== PLAN_DOC_PATH &&
                  state.fileLoadingPath === state.selectedExplorerFile,
              )}
              copiedFile={state.copiedFile}
              setCopiedFile={state.setCopiedFile}
              planDoc={planDoc}
              inspectorWidth={width}
              client={client}
              threadId={threadId}
            />
          </div>
        )}

        {activeTab?.kind === 'file' && activeTab.filePath && (
          <div key={activeTab.id} className="tobi-view-in flex min-h-0 flex-1 flex-col">
            <FileViewerPane
              filePath={activeTab.filePath}
              title={activeTab.title}
              fileData={state.fileCache[activeTab.filePath]}
              fileError={state.fileErrors[activeTab.filePath]}
              loading={state.fileLoadingPath === activeTab.filePath}
              copiedFile={state.copiedFile}
              setCopiedFile={state.setCopiedFile}
              client={client}
              threadId={threadId}
              onOpenWorkspaceFile={state.openFileInExplorer}
            />
          </div>
        )}

        {terminalTabs.map((tabItem) => (
          <TerminalPane
            key={tabItem.id}
            client={client}
            threadId={threadId}
            workspaceRoot={workspaceRoot}
            active={activeTab?.id === tabItem.id}
            onTitleChange={(nextTitle) => {
              state.setTabs((prev) =>
                prev.map((tab) =>
                  tab.id === tabItem.id ? { ...tab, title: nextTitle } : tab,
                ),
              );
            }}
          />
        ))}

        {activeTab?.kind === 'browser' && (
          <InspectorBrowserTab
            browserDraft={state.browserDraft}
            browserUrl={state.browserUrl}
            browserNonce={state.browserNonce}
            resizing={resizing}
            onChangeDraft={state.setBrowserDraft}
            onNavigate={() => {
              state.setBrowserUrl(state.browserDraft.trim() || 'http://localhost:5173');
              state.setBrowserNonce((n) => n + 1);
            }}
          />
        )}

        {btwTabs.map((tabItem) => (
          <SideQuestionPane
            key={tabItem.id}
            client={client}
            threadId={threadId}
            workspaceRoot={workspaceRoot}
            active={activeTab?.id === tabItem.id}
            providers={providers}
            defaultProvider={provider}
            defaultModel={model}
            sendShortcut={sendShortcut}
            vimMode={vimMode}
            request={state.btwRequest}
            onOpenBrowser={() => state.openOrFocusTool('browser', { allowMultiple: false })}
            onOpenPlugins={onOpenPlugins}
          />
        ))}

        {activeTab?.kind === 'swarm' && (
          <SwarmBoardPane
            client={client}
            rootThreadId={rootThreadId || threadId}
            activeThreadId={threadId}
            threadTitle={threadTitle}
            coordinatorModel={model}
            refreshToken={(refreshToken ?? 0) + state.tasksRefreshSeq}
            onOpenThread={(tid) => onOpenThread?.(tid)}
          />
        )}

        {activeTab?.kind === 'tasks' && (
          <TasksPane
            client={client}
            threadId={threadId}
            refreshToken={(refreshToken ?? 0) + state.tasksRefreshSeq}
          />
        )}

        {activeTab?.kind === 'context' && (
          <InspectorContextTab
            client={client}
            threadId={threadId}
            refreshToken={(refreshToken ?? 0) + state.tasksRefreshSeq}
          />
        )}

        {activeTab?.kind === 'sandbox' && (
          <InspectorSandboxTab
            client={client}
            threadId={threadId}
            workspaceRoot={workspaceRoot}
            sandboxStatus={state.sandboxStatus}
            sandboxPorts={state.sandboxPorts}
            sandboxSync={state.sandboxSync}
            sandboxBusy={state.sandboxBusy}
            onSetSandboxBusy={state.setSandboxBusy}
            onSetSandboxStatus={state.setSandboxStatus}
            onSetSandboxSync={state.setSandboxSync}
            onReloadSandboxPorts={state.loadSandboxPorts}
            onReloadSandboxSync={state.loadSandboxSync}
            onOpenUrlInBrowser={state.openUrlInBrowser}
          />
        )}

        {activeTab?.kind === 'plugins' && (
          <InspectorPluginsTab
            loading={state.pluginsLoading}
            plugins={state.threadPlugins}
            mcpServers={state.threadMcp}
            onOpenPlugins={onOpenPlugins}
          />
        )}

        {activeTab?.kind === 'plugin_view' && activeTab.pluginView && (
          <ScrollArea
            axis="y"
            noEndClearance
            viewportRole="tabpanel"
            viewportAriaLabel={activeTab.pluginView.title}
            className="flex min-h-0 flex-1 flex-col"
            viewportClassName="flex min-h-0 flex-1 flex-col bg-surface-container-lowest p-gutter-md"
          >
            {entryLayer(activeTab.pluginView) === 'webview' ? (
              <SandboxedWebview
                key={`${activeTab.pluginView.plugin_id}:${activeTab.pluginView.view_id}:${state.pluginRefreshSeq}`}
                client={client}
                pluginId={activeTab.pluginView.plugin_id}
                viewId={activeTab.pluginView.view_id}
                slot="inspector.tabs"
                threadId={threadId}
                title={activeTab.pluginView.title}
                className="flex-1"
                minHeight={360}
              />
            ) : (
              <DeclarativeUiRenderer
                key={`${activeTab.pluginView.plugin_id}:${activeTab.pluginView.view_id}:${state.pluginRefreshSeq}`}
                client={client}
                pluginId={activeTab.pluginView.plugin_id}
                viewId={activeTab.pluginView.view_id}
                threadId={threadId}
              />
            )}
          </ScrollArea>
        )}
      </aside>
    </div>
  );
});
