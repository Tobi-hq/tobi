/**
 * Memoized breadcrumb header for `ThreadView`, including inline session
 * rename, plugin header slots, running-agents popover, and thread menu.
 */
import { Suspense, lazy, memo, useEffect, useState, type CSSProperties, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  PluginUiViewDescriptor,
  SlotConflict,
  SubagentRunRecord,
  SubagentThreadMeta,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { PluginSlotHost } from '../plugins/PluginSlotHost';
import type { RunningAgentThread } from '../RunningAgentsPopover';
import { Icon, IconButton, OverflowTooltip, WindowControls, cx, useDismiss, useSafeSubmenu } from '../ui';

const LazyRunningAgentsPopover = lazy(() =>
  import('../RunningAgentsPopover').then((m) => ({ default: m.RunningAgentsPopover })),
);

export interface ThreadHeaderProps {
  project: string;
  title: string;
  client: TobiRpcClient;
  threadId: string;
  sandboxBackend?: string | null;
  parentThreadId?: string | null;
  parentThreadTitle?: string;
  subagentMeta?: SubagentThreadMeta | null;
  onBackToParent?: (parentThreadId: string) => void;
  railControls?: ReactNode;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  statusHudViews: PluginUiViewDescriptor[];
  runningBackgroundCount: number;
  runningThreads: RunningAgentThread[];
  runningSubagents: SubagentRunRecord[];
  threadTitlesById: Record<string, string>;
  inspectorOpen?: boolean;
  showWindowControls: boolean;
  isSplitPane?: boolean;
  isFocusedPane?: boolean;
  onSplitRight?: () => void;
  onSplitDown?: () => void;
  onReplaceWithNew?: () => void;
  onClosePane?: () => void;
  onSelectRunningThread?: (threadId: string) => void;
  onStopRunningThread?: (threadId: string, turnId?: string | null) => Promise<void> | void;
  onOpenSubagent?: (threadId: string) => void;
  onStopSubagent?: (runId: string) => Promise<void> | void;
  onRefreshRunningAgents?: () => void;
  onOpenTasks?: () => void;
  onToggleInspector?: () => void;
  onRenameTitle?: (nextTitle: string) => void;
  onFork: (mode: 'current' | 'worktree', fromTurnId?: string) => void;
  onCompact?: () => void;
  onOpenTelemetry: () => void;
  onPluginNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
}

function MenuAction({
  icon,
  label,
  shortcut,
  hasSubmenu = false,
  active = false,
  onMouseEnter,
  onMouseMove,
  onClick,
}: {
  icon: string;
  label: string;
  shortcut?: string;
  hasSubmenu?: boolean;
  active?: boolean;
  onMouseEnter?: (e: React.MouseEvent<HTMLButtonElement>) => void;
  onMouseMove?: (e: React.MouseEvent<HTMLButtonElement>) => void;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onMouseEnter={onMouseEnter}
      onMouseMove={onMouseMove}
      onClick={onClick}
      className={cx(
        'flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors duration-state-change ease-state-change',
        active ? 'bg-surface-container' : 'hover:bg-surface-container',
      )}
    >
      <Icon name={icon} size={15} className="shrink-0 text-on-surface-variant" />
      <span className="flex-1 truncate font-label text-label-md text-on-surface">{label}</span>
      {shortcut && (
        <span className="shrink-0 font-code text-code-sm text-on-surface-variant">{shortcut}</span>
      )}
      {hasSubmenu && (
        <Icon name="chevron_right" size={14} className="shrink-0 text-on-surface-variant" />
      )}
    </button>
  );
}

/** Memoized top chrome header for an active thread view. */
export const ThreadHeader = memo(function ThreadHeader({
  project,
  title,
  client,
  threadId,
  sandboxBackend,
  parentThreadId,
  parentThreadTitle,
  subagentMeta,
  onBackToParent,
  railControls,
  slotEntries,
  slotConflicts,
  statusHudViews,
  runningBackgroundCount,
  runningThreads,
  runningSubagents,
  threadTitlesById,
  inspectorOpen,
  showWindowControls,
  isSplitPane = false,
  isFocusedPane = true,
  onSplitRight,
  onSplitDown,
  onReplaceWithNew,
  onClosePane,
  onSelectRunningThread,
  onStopRunningThread,
  onOpenSubagent,
  onStopSubagent,
  onRefreshRunningAgents,
  onOpenTasks,
  onToggleInspector,
  onRenameTitle,
  onFork,
  onCompact,
  onOpenTelemetry,
  onPluginNotify,
}: ThreadHeaderProps) {
  const { t } = useI18n();
  const [editingTitle, setEditingTitle] = useState(false);
  const [draftTitle, setDraftTitle] = useState(title);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useDismiss(menuOpen, () => setMenuOpen(false));
  const splitSubmenu = useSafeSubmenu();

  useEffect(() => {
    if (!menuOpen) splitSubmenu.cancelAll();
  }, [menuOpen, splitSubmenu]);

  useEffect(() => {
    setDraftTitle(title);
  }, [title]);

  const commitRename = () => {
    setEditingTitle(false);
    const next = draftTitle.trim();
    if (next && next !== title) {
      onRenameTitle?.(next);
    } else {
      setDraftTitle(title);
    }
  };

  return (
    <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-gutter-md border-b border-hairline px-4">
      <div className="flex min-w-0 flex-1 items-center gap-gutter-xs">
        {railControls}
        {subagentMeta && parentThreadId && onBackToParent ? (
          <>
            <button
              type="button"
              onClick={() => onBackToParent(parentThreadId)}
              className="app-no-drag inline-flex min-w-0 max-w-[240px] items-center gap-rel-tight rounded-full border border-hairline bg-surface-container px-inset-sm py-0 leading-5 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container-high"
            >
              <Icon name="arrow_back" size={14} className="shrink-0 text-on-surface-variant" />
              <span className="truncate">{parentThreadTitle || t('thread.backToParent')}</span>
            </button>
            <span className="font-body text-body-md text-on-surface-variant" aria-hidden="true">
              /
            </span>
            <span className="app-no-drag inline-flex min-w-0 items-center gap-rel-tight rounded-full border border-hairline bg-surface-container-low px-inset-sm py-0 leading-5">
              <Icon name="smart_toy" size={14} className="shrink-0 text-primary" />
              <span className="truncate font-code text-code-sm font-medium text-on-surface">
                {subagentMeta?.name ? `@${subagentMeta.name}` : title}
              </span>
              {subagentMeta?.profile && (
                <span className="rounded bg-surface-container px-inset-xs py-0 font-label text-label-sm text-on-surface-variant">
                  {subagentMeta.profile}
                </span>
              )}
              {subagentMeta?.workspace_mode === 'worktree' && (
                <span className="rounded bg-surface-container px-inset-xs py-0 font-label text-label-sm text-on-surface-variant">
                  worktree
                </span>
              )}
            </span>
          </>
        ) : (
          <>
            <span className="shrink-0 max-w-[180px] truncate font-body text-body-md text-on-surface-variant">{project}</span>
            <span className="font-body text-body-md text-on-surface-variant" aria-hidden="true">
              /
            </span>
            {editingTitle ? (
              <span className="app-no-drag inline-grid min-w-[160px] max-w-full items-center">
                <span
                  aria-hidden="true"
                  className="invisible col-start-1 row-start-1 whitespace-pre px-gutter-xs font-title text-title-sm"
                >
                  {`${draftTitle || ' '} `}
                </span>
                <input
                  autoFocus
                  value={draftTitle}
                  onChange={(e) => setDraftTitle(e.target.value)}
                  onBlur={commitRename}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') commitRename();
                    if (e.key === 'Escape') {
                      setDraftTitle(title);
                      setEditingTitle(false);
                    }
                  }}
                  aria-label="Session title"
                  className="col-start-1 row-start-1 w-full min-w-0 rounded border border-primary bg-surface-container-low px-gutter-xs py-0 font-title text-title-sm text-on-surface focus:outline-none"
                />
              </span>
            ) : (
              <button
                type="button"
                onClick={() => onRenameTitle && setEditingTitle(true)}
                aria-label={onRenameTitle ? `${title} — Click to rename session` : title}
                className={cx(
                  'app-no-drag min-w-0 max-w-full rounded px-1 py-0 text-left font-title text-title-sm transition-colors hover:bg-surface-container',
                  isSplitPane && !isFocusedPane ? 'text-on-surface-variant' : 'text-on-surface',
                )}
              >
                <OverflowTooltip text={title} side="bottom" className="max-w-full" />
              </button>
            )}
            {sandboxBackend && sandboxBackend !== 'local-os' && (
              <span
                title={sandboxBackend}
                className="app-no-drag inline-flex shrink-0 items-center gap-1 rounded-full border border-hairline bg-surface-container-low px-2 py-0 leading-5 font-label text-label-sm text-on-surface-variant"
              >
                <Icon
                  name={sandboxBackend === 'docker' ? 'deployed_code' : 'cloud'}
                  size={12}
                />
                <span className="max-w-[96px] truncate">{sandboxBackend}</span>
              </span>
            )}
          </>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-gutter-xs self-stretch">
        <div className="app-no-drag hidden items-center gap-1 md:flex">
          <PluginSlotHost
            client={client}
            entries={slotEntries}
            conflicts={slotConflicts}
            slot="conversation.header"
            mode="list"
            threadId={threadId}
            compact
            onNotify={onPluginNotify}
            className="flex-row items-center gap-1"
          />
          <PluginSlotHost
            client={client}
            entries={slotEntries}
            conflicts={slotConflicts}
            slot="workbench.header.actions"
            mode="list"
            threadId={threadId}
            compact
            onNotify={onPluginNotify}
            className="flex-row items-center gap-1"
          />
          <PluginSlotHost
            client={client}
            entries={statusHudViews}
            conflicts={slotConflicts}
            slot="status_bar.right"
            mode="list"
            threadId={threadId}
            compact
            onNotify={onPluginNotify}
            className="flex-row items-center gap-1"
            itemClassName="rounded-md border border-hairline bg-surface-container-low px-2 py-0"
          />
        </div>

        {runningBackgroundCount > 0 && onOpenTasks && (
          <button
            type="button"
            onClick={onOpenTasks}
            className="app-no-drag flex items-center gap-1 rounded-full border border-hairline bg-surface-container px-2 py-1 transition-colors hover:bg-surface-container-high"
          >
            <Icon name="playlist_play" size={14} className="text-on-surface-variant" />
            <span className="font-label text-label-sm tabular-nums text-on-surface">
              {t('thread.backgroundTasksCount', { count: runningBackgroundCount })}
            </span>
          </button>
        )}

        {(runningThreads.length > 0 || runningSubagents.length > 0) && (
          <Suspense fallback={null}>
            <LazyRunningAgentsPopover
              runningThreads={runningThreads}
              runningSubagents={runningSubagents}
              threadTitles={threadTitlesById}
              onSelectThread={(tid) => onSelectRunningThread?.(tid)}
              onStopThread={(tid, turnId) => onStopRunningThread?.(tid, turnId)}
              onOpenSubagent={onOpenSubagent}
              onStopSubagent={(runId) => onStopSubagent?.(runId)}
              onOpenTasks={onOpenTasks}
              onRefresh={onRefreshRunningAgents}
            />
          </Suspense>
        )}

        {onToggleInspector && !inspectorOpen && (
          <IconButton icon="dock_to_left" label={t('thread.showWorkbench')} onClick={onToggleInspector} />
        )}

        <div ref={menuRef} className="app-no-drag relative">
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
              className="tobi-popover-in absolute right-0 top-9 z-30 w-56 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
            >
              {onRenameTitle && (
                <MenuAction
                  icon="edit"
                  label={t('thread.renameSession')}
                  onMouseEnter={splitSubmenu.onSiblingEnter}
                  onMouseMove={splitSubmenu.onSiblingMove}
                  onClick={() => {
                    setMenuOpen(false);
                    setEditingTitle(true);
                  }}
                />
              )}
              {(onSplitRight || onSplitDown || onReplaceWithNew) && (
                <div
                  ref={splitSubmenu.triggerProps.ref}
                  className="relative"
                  onMouseEnter={splitSubmenu.triggerProps.onMouseEnter}
                  onMouseMove={splitSubmenu.triggerProps.onMouseMove}
                  onMouseLeave={splitSubmenu.triggerProps.onMouseLeave}
                >
                  <MenuAction
                    icon="split_view"
                    label={t('thread.split')}
                    hasSubmenu
                    active={splitSubmenu.open}
                    onClick={() => splitSubmenu.setOpen((cur) => !cur)}
                  />
                  {splitSubmenu.rendered && (
                    <div className="app-no-drag absolute right-full -top-1 z-40 pr-2">
                      <div
                        {...splitSubmenu.submenuProps}
                        role="menu"
                        onKeyDown={(e) => splitSubmenu.onSubmenuKeyDown(e, true)}
                        style={{ '--tobi-origin': 'right top', '--tobi-enter-x': '8px' } as CSSProperties}
                        className={cx(
                          'w-56 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                          splitSubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
                        )}
                      >
                        {onSplitRight && (
                          <MenuAction
                            icon="split_right"
                            label={t('thread.splitRight')}
                            shortcut="Ctrl+D"
                            onClick={() => {
                              setMenuOpen(false);
                              onSplitRight();
                            }}
                          />
                        )}
                        {onSplitDown && (
                          <MenuAction
                            icon="split_down"
                            label={t('thread.splitDown')}
                            shortcut="Ctrl+Shift+D"
                            onClick={() => {
                              setMenuOpen(false);
                              onSplitDown();
                            }}
                          />
                        )}
                        {onReplaceWithNew && (
                          <>
                            <div className="my-1 border-t border-hairline" />
                            <MenuAction
                              icon="edit_square"
                              label={t('thread.replaceWithNew')}
                              onClick={() => {
                                setMenuOpen(false);
                                onReplaceWithNew();
                              }}
                            />
                          </>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
              <MenuAction
                icon="call_split"
                label={t('thread.forkCurrent')}
                onMouseEnter={splitSubmenu.onSiblingEnter}
                onMouseMove={splitSubmenu.onSiblingMove}
                onClick={() => {
                  setMenuOpen(false);
                  onFork('current');
                }}
              />
              <MenuAction
                icon="account_tree"
                label={t('thread.forkWorktree')}
                onMouseEnter={splitSubmenu.onSiblingEnter}
                onMouseMove={splitSubmenu.onSiblingMove}
                onClick={() => {
                  setMenuOpen(false);
                  onFork('worktree');
                }}
              />
              {onCompact && (
                <MenuAction
                  icon="compress"
                  label={t('thread.compactContext')}
                  onMouseEnter={splitSubmenu.onSiblingEnter}
                  onMouseMove={splitSubmenu.onSiblingMove}
                  onClick={() => {
                    setMenuOpen(false);
                    onCompact();
                  }}
                />
              )}
              <MenuAction
                icon="data_usage"
                label={t('thread.contextTelemetry')}
                onMouseEnter={splitSubmenu.onSiblingEnter}
                onMouseMove={splitSubmenu.onSiblingMove}
                onClick={() => {
                  setMenuOpen(false);
                  onOpenTelemetry();
                }}
              />
              <MenuAction
                icon="content_copy"
                label={t('thread.copyThreadId')}
                onMouseEnter={splitSubmenu.onSiblingEnter}
                onMouseMove={splitSubmenu.onSiblingMove}
                onClick={() => {
                  setMenuOpen(false);
                  void navigator.clipboard?.writeText(threadId);
                }}
              />
            </div>
          )}
        </div>

        {onClosePane && (
          <div className="app-no-drag">
            <IconButton icon="close" label={t('thread.closePane')} onClick={onClosePane} />
          </div>
        )}

        {showWindowControls && <WindowControls />}
      </div>
    </header>
  );
});
