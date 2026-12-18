/**
 * ProjectGroupRow, NavItem & AppMenuAction — memoized navigation primitives for
 * LeftRail.
 */
import { memo, useEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import type { ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Expandable, Icon, OverflowTooltip, Tooltip, cx } from '../ui';
import type { ThreadMeta } from '../LeftRail';
import { ContextMenuItem, ThreadRow } from './ThreadMenu';
import type { ProjectGroup } from './railHelpers';

const EMPTY_THREAD_META: ThreadMeta = {};

/** Render a menu item inside the LeftRail top-left application menu. */
export const AppMenuAction = memo(function AppMenuAction({
  label,
  shortcut,
  onClick,
}: {
  label: string;
  shortcut?: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      className="flex w-full items-center justify-between gap-3 rounded-md px-2 py-2 text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container"
    >
      <span className="font-label text-label-md text-on-surface">{label}</span>
      {shortcut && (
        <span className="shrink-0 font-code text-code-sm text-on-surface-variant">{shortcut}</span>
      )}
    </button>
  );
});

/** Render a primary sidebar navigation item. */
export const NavItem = memo(function NavItem({
  icon,
  label,
  active,
  onClick,
}: {
  icon: string;
  label: string;
  active?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      aria-current={active ? 'page' : undefined}
      onClick={onClick}
      className={cx(
        'flex w-full items-center gap-2 rounded-md px-2 py-2 text-left',
        'transition-colors duration-state-change ease-state-change',
        active ? 'bg-surface-container' : 'hover:bg-surface-container',
      )}
    >
      <Icon
        name={icon}
        size={16}
        className={cx('shrink-0', active ? 'text-on-surface' : 'text-on-surface-variant')}
      />
      <OverflowTooltip text={label} className="min-w-0 flex-1 font-label text-label-md text-on-surface" />
    </button>
  );
});

/** Render a collapsible workspace/project folder group and its thread rows. */
export const ProjectGroupRow = memo(function ProjectGroupRow({
  group,
  isPinned,
  isCollapsed,
  onToggle,
  activeThreadId,
  openThreadSet,
  pinnedThreadSet,
  unreadSet,
  menuOpenThreadId,
  editingThreadId,
  onFinishEditing,
  onRenameThread,
  threadMeta,
  onSelectThread,
  onNewConversationInProject,
  onOpenProjectSettings,
  onRemoveProject,
  onTogglePinProject,
  onArchiveThread,
  onOpenThreadMenu,
}: {
  group: ProjectGroup;
  isPinned: boolean;
  isCollapsed: boolean;
  onToggle: () => void;
  activeThreadId: string | null;
  openThreadSet?: Set<string>;
  pinnedThreadSet: Set<string>;
  unreadSet: Set<string>;
  menuOpenThreadId: string | null;
  editingThreadId: string | null;
  onFinishEditing: () => void;
  onRenameThread?: (threadId: string, nextTitle: string) => void;
  threadMeta: Record<string, ThreadMeta>;
  onSelectThread: (threadId: string) => void;
  onNewConversationInProject: (workspaceRoot: string, projectId?: string) => void;
  onOpenProjectSettings?: (workspaceRoot: string, projectId?: string) => void;
  onRemoveProject?: (workspaceRoot: string, projectId?: string) => void;
  onTogglePinProject?: (workspaceRoot: string) => void;
  onArchiveThread?: (threadId: string) => void;
  onOpenThreadMenu: (thread: ThreadSummary, x: number, y: number) => void;
}) {
  const { t } = useI18n();
  const [menuAnchor, setMenuAnchor] = useState<{ x: number; y: number } | null>(null);
  const menuOpen = menuAnchor !== null;
  const menuRootRef = useRef<HTMLDivElement>(null);
  const moreBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (menuRootRef.current?.contains(target) || moreBtnRef.current?.contains(target)) {
        return;
      }
      setMenuAnchor(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuAnchor(null);
    };
    const onScrollOrResize = () => setMenuAnchor(null);
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScrollOrResize, true);
    window.addEventListener('resize', onScrollOrResize);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScrollOrResize, true);
      window.removeEventListener('resize', onScrollOrResize);
    };
  }, [menuOpen]);

  const menuW = 224;
  const menuH = 220;
  const menuLeft = menuAnchor
    ? Math.min(Math.max(8, menuAnchor.x), window.innerWidth - menuW - 8)
    : 0;
  const menuTop = menuAnchor
    ? Math.min(Math.max(8, menuAnchor.y), window.innerHeight - menuH - 8)
    : 0;

  return (
    <div data-scroll-group={group.name} className="flex flex-col gap-1">
      <div
        onContextMenu={(e) => {
          e.preventDefault();
          setMenuAnchor({ x: e.clientX, y: e.clientY });
        }}
        className={cx(
          'group flex items-center justify-between rounded-md px-2 py-1',
          menuOpen ? 'bg-surface-container' : 'hover:bg-surface-container',
        )}
      >
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={!isCollapsed}
          title={group.root}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          <Icon
            name={isCollapsed ? 'folder' : 'folder_open'}
            size={16}
            className="text-on-surface-variant shrink-0"
          />
          <span className="truncate font-label text-label-md text-on-surface">
            {group.name}
          </span>
          {(group.folderCount ?? 0) > 1 && (
            <span className="shrink-0 rounded bg-surface-container px-1 font-code text-[10px] text-on-surface-variant tabular-nums">
              +{group.folderCount! - 1}
            </span>
          )}
          {group.subtitle && (
            <span className="truncate font-body text-body-sm text-on-surface-variant/75">
              {group.subtitle}
            </span>
          )}
          {isPinned && (
            <Icon name="push_pin" size={12} className="text-on-surface-variant shrink-0" />
          )}
        </button>

        <div className="flex shrink-0 items-center gap-1">
          <Tooltip label={t('nav.newConversation')}>
            <button
              type="button"
              aria-label={`${t('nav.newConversation')} (${group.name})`}
              onClick={() => onNewConversationInProject(group.root, group.projectId)}
              className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant opacity-60 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 tobi-touch-visible hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="add" size={15} />
            </button>
          </Tooltip>
          <Tooltip label={t('nav.projectOptions')} disabled={menuOpen}>
            <button
              ref={moreBtnRef}
              type="button"
              aria-label={`${t('nav.projectOptions')} (${group.name})`}
              aria-expanded={menuOpen}
              aria-haspopup="menu"
              onClick={(e) => {
                e.stopPropagation();
                if (menuOpen) {
                  setMenuAnchor(null);
                  return;
                }
                const r = e.currentTarget.getBoundingClientRect();
                setMenuAnchor({ x: r.right + 4, y: r.top });
              }}
              className={cx(
                'inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant transition-opacity hover:bg-surface-container hover:text-on-surface',
                menuOpen
                  ? 'opacity-100 bg-surface-container text-on-surface'
                  : 'opacity-60 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 tobi-touch-visible',
              )}
            >
              <Icon name="more_horiz" size={15} />
            </button>
          </Tooltip>
        </div>

        {menuOpen &&
          createPortal(
            <div
              ref={menuRootRef}
              role="menu"
              style={{
                position: 'fixed',
                left: menuLeft,
                top: menuTop,
                width: menuW,
                '--tobi-origin': 'top left',
                '--tobi-enter-y': '-6px',
              } as CSSProperties}
              className="tobi-popover-in app-no-drag z-[90] rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
            >
              <ContextMenuItem
                icon="edit_square"
                label={t('nav.newConversation')}
                onClick={() => {
                  setMenuAnchor(null);
                  onNewConversationInProject(group.root, group.projectId);
                }}
              />
              {onTogglePinProject && (
                <ContextMenuItem
                  icon="push_pin"
                  label={isPinned ? t('threadMenu.unpinProject') : t('threadMenu.pinProject')}
                  onClick={() => {
                    setMenuAnchor(null);
                    onTogglePinProject(group.root);
                  }}
                />
              )}
              {onOpenProjectSettings && (
                <ContextMenuItem
                  icon="tune"
                  label={t('nav.projectSettings')}
                  onClick={() => {
                    setMenuAnchor(null);
                    onOpenProjectSettings(group.root, group.projectId);
                  }}
                />
              )}
              <ContextMenuItem
                icon="content_copy"
                label={t('nav.copyPath')}
                onClick={() => {
                  setMenuAnchor(null);
                  void navigator.clipboard?.writeText(group.root);
                }}
              />
              {onRemoveProject && (
                <>
                  <div className="my-1 border-t border-hairline" />
                  <ContextMenuItem
                    icon="visibility_off"
                    label={t('nav.removeFromSidebar')}
                    danger
                    onClick={() => {
                      setMenuAnchor(null);
                      onRemoveProject(group.root, group.projectId);
                    }}
                  />
                </>
              )}
            </div>,
            document.body,
          )}
      </div>

      <Expandable open={!isCollapsed}>
        <div className="flex flex-col gap-1 pl-2">
          {group.threads.length === 0 ? (
            <button
              type="button"
              onClick={() => onNewConversationInProject(group.root)}
              className="px-gutter-xs py-1 text-left font-body text-body-sm text-on-surface-variant/75 hover:text-on-surface rounded hover:bg-surface-container"
            >
              {t('nav.startConversation')}
            </button>
          ) : (
            group.threads.map((th) => (
              <ThreadRow
                key={th.thread_id}
                thread={th}
                active={th.thread_id === activeThreadId}
                openInSplit={Boolean(
                  openThreadSet?.has(th.thread_id) && th.thread_id !== activeThreadId,
                )}
                pinned={pinnedThreadSet.has(th.thread_id)}
                unread={unreadSet.has(th.thread_id)}
                menuOpen={menuOpenThreadId === th.thread_id}
                editing={editingThreadId === th.thread_id}
                meta={threadMeta[th.thread_id] ?? EMPTY_THREAD_META}
                onSelect={() => onSelectThread(th.thread_id)}
                onArchive={onArchiveThread ? () => onArchiveThread(th.thread_id) : undefined}
                onOpenMenu={(x, y) => onOpenThreadMenu(th, x, y)}
                onCommitRename={(nextTitle) => {
                  onFinishEditing();
                  if (nextTitle && nextTitle !== (th.title || '')) {
                    onRenameThread?.(th.thread_id, nextTitle);
                  }
                }}
                onCancelRename={onFinishEditing}
              />
            ))
          )}
        </div>
      </Expandable>
    </div>
  );
});
