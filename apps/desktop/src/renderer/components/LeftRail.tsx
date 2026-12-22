/**
 * LeftRail — resizable navigation sidebar with workspace switcher, collapsible
 * project folders, thread hover/context actions, and Archived section.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { PluginUiViewDescriptor, ProjectSummary, ThreadSummary } from '../../rpc/protocol';
import { APP_VERSION } from '../appVersion';
import { useI18n } from '../i18n';
import {
  Button,
  ConfirmDialog,
  EmptyState,
  IconButton,
  LEFT_RAIL_RESIZE_CONFIG,
  ResizeOverlay,
  ScrollArea,
  cx,
  isMacDesktop,
  resolveDomGroupLabelAtRatio,
  usePanelResize,
} from './ui';
import { AppMenuButton } from './rail/AppMenu';
import { ArchivedSection } from './rail/ArchivedSection';
import { CollapsedRailBar, type RailControlsProps } from './rail/CollapsedRailBar';
import { PluginRailNavSection } from './rail/PluginRailNavSection';
import { NavItem, ProjectGroupRow } from './rail/ProjectGroupRow';
import { ThreadContextMenu, type ThreadMenuAnchor } from './rail/ThreadMenu';
import { groupByProject, normKey } from './rail/railHelpers';

export { CollapsedRailBar, type RailControlsProps };
export { folderName, parentHint, relativeTime } from './rail/railHelpers';

export type NavView =
  | 'conversation'
  | 'automations'
  | 'sandboxes'
  | 'plugins'
  | 'settings'
  | 'plugin_view';

export interface ThreadMeta {
  /** Per-thread delta counters, when the server has reported them. */
  add?: number;
  del?: number;
  running?: boolean;
}

interface Props {
  activeView: NavView;
  onNavigate: (view: NavView) => void;
  onNewConversation: () => void;
  threads: ThreadSummary[];
  workspaces: string[];
  managedProjects?: ProjectSummary[];
  activeThreadId: string | null;
  openThreadIds?: string[];
  appVersion?: string;
  onZoom?: (action: 'in' | 'out' | 'reset') => void;
  onCheckUpdates?: () => void;
  pinnedThreadIds?: string[];
  pinnedProjects?: string[];
  unreadThreadIds?: string[];
  archivedThreads?: ThreadSummary[];
  onSelectThread: (threadId: string) => void;
  onOpenThreadInSplit?: (threadId: string, direction: 'horizontal' | 'vertical') => void;
  onNewConversationInProject: (workspaceRoot: string, projectId?: string) => void;
  onOpenProjectSettings?: (workspaceRoot: string, projectId?: string) => void;
  onRemoveProject?: (workspaceRoot: string, projectId?: string) => void;
  onRenameThread?: (threadId: string, nextTitle: string) => void;
  onTogglePinThread?: (threadId: string) => void;
  onTogglePinProject?: (workspaceRoot: string) => void;
  onToggleUnreadThread?: (threadId: string) => void;
  onForkThread?: (threadId: string, mode: 'current' | 'worktree') => void;
  onArchiveThread?: (threadId: string) => void;
  onUnarchiveThread?: (threadId: string) => void;
  onDeleteThread?: (threadId: string) => void;
  onOpenArchivedSettings?: () => void;
  threadMeta?: Record<string, ThreadMeta>;
  onAddProject: () => void;
  onSearch?: () => void;
  onOpenCommandPalette?: () => void;
  folderCollapseCmd?: { action: 'collapse' | 'expand'; nonce: number } | null;
  canGoBack?: boolean;
  canGoForward?: boolean;
  onBack?: () => void;
  onForward?: () => void;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
  pluginRailViews?: PluginUiViewDescriptor[];
  activePluginViewKey?: string | null;
  onSelectPluginView?: (view: PluginUiViewDescriptor) => void;
  canRestartServer?: boolean;
  restartingServer?: boolean;
  onRestartServer?: () => void;
}

const EMPTY_MANAGED_PROJECTS: ProjectSummary[] = [];
const EMPTY_STRING_LIST: string[] = [];
const EMPTY_ARCHIVED_THREADS: ThreadSummary[] = [];
const EMPTY_THREAD_META: Record<string, ThreadMeta> = {};
const EMPTY_PLUGIN_VIEWS: PluginUiViewDescriptor[] = [];

/** Render the resizable left navigation sidebar. */
export const LeftRail = memo(function LeftRail({
  activeView,
  onNavigate,
  onNewConversation,
  threads,
  workspaces,
  managedProjects = EMPTY_MANAGED_PROJECTS,
  activeThreadId,
  openThreadIds = EMPTY_STRING_LIST,
  appVersion = APP_VERSION,
  onZoom,
  onCheckUpdates,
  pinnedThreadIds = EMPTY_STRING_LIST,
  pinnedProjects = EMPTY_STRING_LIST,
  unreadThreadIds = EMPTY_STRING_LIST,
  archivedThreads = EMPTY_ARCHIVED_THREADS,
  onSelectThread,
  onOpenThreadInSplit,
  onNewConversationInProject,
  onOpenProjectSettings,
  onRemoveProject,
  onRenameThread,
  onTogglePinThread,
  onTogglePinProject,
  onToggleUnreadThread,
  onForkThread,
  onArchiveThread,
  onUnarchiveThread,
  onDeleteThread,
  onOpenArchivedSettings,
  threadMeta = EMPTY_THREAD_META,
  onAddProject,
  onSearch,
  onOpenCommandPalette,
  folderCollapseCmd = null,
  canGoBack,
  canGoForward,
  onBack,
  onForward,
  collapsed = false,
  onToggleCollapse,
  pluginRailViews = EMPTY_PLUGIN_VIEWS,
  activePluginViewKey = null,
  onSelectPluginView,
  canRestartServer = false,
  restartingServer = false,
  onRestartServer,
}: Props) {
  const { t } = useI18n();
  const [collapsedProjects, setCollapsedProjects] = useState<Record<string, boolean>>({});
  const [threadMenu, setThreadMenu] = useState<ThreadMenuAnchor | null>(null);
  const [editingThreadId, setEditingThreadId] = useState<string | null>(null);
  const [pendingDeleteThread, setPendingDeleteThread] = useState<ThreadSummary | null>(null);

  const pinnedThreadSet = useMemo(() => new Set(pinnedThreadIds), [pinnedThreadIds]);
  const openThreadSet = useMemo(() => new Set(openThreadIds), [openThreadIds]);
  const pinnedProjectSet = useMemo(
    () => new Set(pinnedProjects.map(normKey)),
    [pinnedProjects],
  );
  const unreadSet = useMemo(() => new Set(unreadThreadIds), [unreadThreadIds]);

  const grouped = useMemo(
    () => groupByProject(threads, workspaces, managedProjects, pinnedProjectSet, pinnedThreadSet),
    [threads, workspaces, managedProjects, pinnedProjectSet, pinnedThreadSet],
  );
  const highlightedThreadId = activeView === 'conversation' ? activeThreadId : null;
  const macDesktop = isMacDesktop();
  const {
    width: railWidth,
    resizing: railResizing,
    handleProps: railResizeHandleProps,
    resetWidth: resetRailWidth,
  } = usePanelResize(
    macDesktop
      ? { ...LEFT_RAIL_RESIZE_CONFIG, defaultWidth: 280, minWidth: 276 }
      : LEFT_RAIL_RESIZE_CONFIG,
  );

  const railShellRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (railShellRef.current) {
      railShellRef.current.inert = collapsed;
    }
  }, [collapsed]);

  useEffect(() => {
    if (!folderCollapseCmd?.nonce) return;
    if (folderCollapseCmd.action === 'expand') {
      setCollapsedProjects({});
      return;
    }
    const next: Record<string, boolean> = {};
    for (const g of grouped) {
      const k = g.projectId ? `proj:${g.projectId}` : g.root;
      next[k] = true;
    }
    setCollapsedProjects(next);
  }, [folderCollapseCmd?.action, folderCollapseCmd?.nonce, grouped]);

  const toggleProject = useCallback(
    (root: string) => setCollapsedProjects((prev) => ({ ...prev, [root]: !prev[root] })),
    [],
  );
  const handleFinishEditing = useCallback(() => setEditingThreadId(null), []);
  const handleOpenThreadMenu = useCallback(
    (thread: ThreadSummary, x: number, y: number) => setThreadMenu({ thread, x, y }),
    [],
  );

  return (
    <div
      ref={railShellRef}
      aria-hidden={collapsed}
      style={{ width: collapsed ? 0 : railWidth }}
      className={cx(
        'relative flex h-full shrink-0 overflow-hidden',
        !railResizing && 'transition-[width] duration-[240ms] ease-move motion-reduce:transition-none',
      )}
    >
      <aside
        style={{ width: railWidth }}
        className={cx(
          'relative flex h-full shrink-0 flex-col justify-between border-r border-hairline bg-surface-container-low min-w-0',
          !railResizing && 'transition-[opacity,transform] duration-[200ms] ease-move motion-reduce:transition-none',
          collapsed ? 'pointer-events-none opacity-0 -translate-x-2' : 'opacity-100 translate-x-0',
        )}
      >
        {!collapsed && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize navigation sidebar"
            onDoubleClick={resetRailWidth}
            {...railResizeHandleProps}
            className={cx(
              'app-no-drag absolute inset-y-0 -right-1 z-20 w-2 cursor-col-resize transition-colors',
              railResizing ? 'bg-primary/35' : 'hover:bg-primary/25',
            )}
          />
        )}
        <ResizeOverlay active={railResizing} />

        <div className="flex flex-col min-h-0 flex-1">
          <div
            className={cx(
              'app-drag flex h-12 shrink-0 items-center justify-between border-b border-hairline',
              macDesktop ? 'pl-[80px] pr-inset-xs' : 'px-inset-sm',
            )}
          >
            <AppMenuButton
              collapsed={collapsed}
              appVersion={appVersion}
              canRestartServer={canRestartServer}
              restartingServer={restartingServer}
              onNewConversation={onNewConversation}
              onAddProject={onAddProject}
              onOpenCommandPalette={onOpenCommandPalette}
              onSearch={onSearch}
              onZoom={onZoom}
              onRestartServer={onRestartServer}
              onCheckUpdates={onCheckUpdates}
            />

            <div className="flex items-center gap-0">
              <IconButton icon="dock_to_right" label={t('nav.hideSidebar')} tooltipSide="bottom" onClick={onToggleCollapse} />
              <IconButton icon="arrow_back" label={t('nav.back')} tooltipSide="bottom" onClick={onBack} disabled={!canGoBack} />
              <IconButton
                icon="arrow_forward"
                label={t('nav.forward')}
                tooltipSide="bottom"
                onClick={onForward}
                disabled={!canGoForward}
              />
              <IconButton icon="search" label={t('nav.commandsSearch')} tooltipSide="bottom" onClick={onSearch} />
            </div>
          </div>

          <nav aria-label="Workspace navigation" className="flex flex-col gap-rel-tight px-inset-xs pt-inset-xs">
            <NavItem
              icon="edit_square"
              label={t('nav.newConversation')}
              active={activeView === 'conversation' && !activeThreadId}
              onClick={onNewConversation}
            />
            <NavItem
              icon="bolt"
              label={t('nav.automations')}
              active={activeView === 'automations'}
              onClick={() => onNavigate('automations')}
            />
            <NavItem
              icon="deployed_code"
              label={t('nav.sandboxes')}
              active={activeView === 'sandboxes'}
              onClick={() => onNavigate('sandboxes')}
            />
            <NavItem
              icon="extension"
              label={t('nav.plugins')}
              active={activeView === 'plugins'}
              onClick={() => onNavigate('plugins')}
            />
            <PluginRailNavSection
              views={pluginRailViews}
              activeViewIsPlugin={activeView === 'plugin_view'}
              activePluginViewKey={activePluginViewKey}
              onSelectPluginView={onSelectPluginView}
              onOpenPlugins={() => onNavigate('plugins')}
            />
          </nav>

          <ScrollArea
            axis="y"
            variant="menu"
            getGroupLabelAtRatio={resolveDomGroupLabelAtRatio}
            className="mt-rel-group flex min-h-0 flex-1 flex-col"
            viewportClassName="flex min-h-0 flex-1 flex-col gap-rel-tight pl-inset-xs pr-inset-sm pb-inset-xs"
          >
            <div className="flex items-center justify-between px-inset-xs">
              <span className="font-label text-label-sm text-on-surface-variant">{t('nav.projects')}</span>
              <IconButton icon="add" label={t('nav.openProjectFolder')} onClick={onAddProject} />
            </div>

            {grouped.length === 0 && (
              <div className="px-inset-xs py-inset-xs">
                <EmptyState
                  size="card"
                  icon="folder_open"
                  title={t('nav.noProjects')}
                  action={
                    <Button variant="ghost" size="sm" onClick={onAddProject}>
                      {t('nav.openFolder')}
                    </Button>
                  }
                />
              </div>
            )}

            {grouped.map((group) => {
              const groupKey = group.projectId ? `proj:${group.projectId}` : group.root;
              return (
                <ProjectGroupRow
                  key={groupKey}
                  group={group}
                  isPinned={pinnedProjectSet.has(normKey(group.root))}
                  isCollapsed={Boolean(collapsedProjects[groupKey])}
                  onToggle={() => toggleProject(groupKey)}
                  activeThreadId={highlightedThreadId}
                  openThreadSet={activeView === 'conversation' ? openThreadSet : undefined}
                  pinnedThreadSet={pinnedThreadSet}
                  unreadSet={unreadSet}
                  menuOpenThreadId={threadMenu?.thread.thread_id ?? null}
                  editingThreadId={editingThreadId}
                  onFinishEditing={handleFinishEditing}
                  onRenameThread={onRenameThread}
                  threadMeta={threadMeta}
                  onSelectThread={onSelectThread}
                  onNewConversationInProject={onNewConversationInProject}
                  onOpenProjectSettings={onOpenProjectSettings}
                  onRemoveProject={onRemoveProject}
                  onTogglePinProject={onTogglePinProject}
                  onArchiveThread={onArchiveThread}
                  onOpenThreadMenu={handleOpenThreadMenu}
                />
              );
            })}

            <ArchivedSection
              archivedThreads={archivedThreads}
              highlightedThreadId={highlightedThreadId}
              onSelectThread={onSelectThread}
              onUnarchiveThread={onUnarchiveThread}
              onRequestDeleteThread={onDeleteThread ? setPendingDeleteThread : undefined}
              onOpenArchivedSettings={onOpenArchivedSettings}
            />
          </ScrollArea>
        </div>

        <div className="border-t border-hairline p-inset-xs">
          <NavItem
            icon="settings"
            label={t('nav.settings')}
            active={activeView === 'settings'}
            onClick={() => onNavigate('settings')}
          />
        </div>

        {threadMenu && (
          <ThreadContextMenu
            anchor={threadMenu}
            isPinnedThread={pinnedThreadSet.has(threadMenu.thread.thread_id)}
            isPinnedProject={pinnedProjectSet.has(normKey(threadMenu.thread.workspace_root))}
            isUnread={unreadSet.has(threadMenu.thread.thread_id)}
            onClose={() => setThreadMenu(null)}
            onStartRename={() => {
              setEditingThreadId(threadMenu.thread.thread_id);
              setThreadMenu(null);
            }}
            onTogglePinThread={() => {
              onTogglePinThread?.(threadMenu.thread.thread_id);
              setThreadMenu(null);
            }}
            onTogglePinProject={() => {
              onTogglePinProject?.(threadMenu.thread.workspace_root);
              setThreadMenu(null);
            }}
            onToggleUnread={() => {
              onToggleUnreadThread?.(threadMenu.thread.thread_id);
              setThreadMenu(null);
            }}
            onOpenInSplit={
              onOpenThreadInSplit
                ? (dir) => {
                    onOpenThreadInSplit(threadMenu.thread.thread_id, dir);
                    setThreadMenu(null);
                  }
                : undefined
            }
            onFork={(mode) => {
              onForkThread?.(threadMenu.thread.thread_id, mode);
              setThreadMenu(null);
            }}
            onArchive={() => {
              onArchiveThread?.(threadMenu.thread.thread_id);
              setThreadMenu(null);
            }}
            onDelete={() => {
              const target = threadMenu.thread;
              setThreadMenu(null);
              setPendingDeleteThread(target);
            }}
          />
        )}

        <ConfirmDialog
          open={pendingDeleteThread !== null}
          title={t('threadMenu.deleteTitle')}
          description={t('threadMenu.deleteConfirm', {
            title: pendingDeleteThread?.title || t('nav.untitledSession'),
          })}
          confirmLabel={t('threadMenu.delete')}
          cancelLabel={t('common.cancel')}
          onCancel={() => setPendingDeleteThread(null)}
          onConfirm={() => {
            if (pendingDeleteThread) onDeleteThread?.(pendingDeleteThread.thread_id);
            setPendingDeleteThread(null);
          }}
        />
      </aside>
    </div>
  );
});
