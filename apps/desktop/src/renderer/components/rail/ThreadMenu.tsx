/**
 * ThreadContextMenu & ContextMenuItem — floating portal context menu for
 * sidebar thread actions (rename, pin, unread, copy, fork, archive, delete).
 */
import {
  memo,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import { createPortal } from 'react-dom';
import type { ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, cx, useSafeSubmenu } from '../ui';

export { ThreadRow, type ThreadRowProps } from './ThreadRow';

export interface ThreadMenuAnchor {
  thread: ThreadSummary;
  x: number;
  y: number;
}

/** Render a single clickable row inside a portal context menu. */
export const ContextMenuItem = memo(function ContextMenuItem({
  icon,
  label,
  hasSubmenu = false,
  active = false,
  danger = false,
  onMouseEnter,
  onMouseMove,
  onKeyDown,
  onClick,
}: {
  icon: string;
  label: string;
  hasSubmenu?: boolean;
  active?: boolean;
  danger?: boolean;
  onMouseEnter?: (e: ReactMouseEvent<HTMLButtonElement>) => void;
  onMouseMove?: (e: ReactMouseEvent<HTMLButtonElement>) => void;
  onKeyDown?: (e: ReactKeyboardEvent<HTMLButtonElement>) => void;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onMouseEnter={onMouseEnter}
      onMouseMove={onMouseMove}
      onKeyDown={onKeyDown}
      onClick={onClick}
      className={cx(
        'flex w-full items-center gap-2 rounded-md px-2 py-2 text-left transition-colors duration-state-change ease-state-change',
        danger
          ? 'text-error hover:bg-error-container/35'
          : active
            ? 'bg-surface-container text-on-surface'
            : 'text-on-surface hover:bg-surface-container',
      )}
    >
      <Icon
        name={icon}
        size={16}
        className={danger ? 'text-error' : 'text-on-surface-variant'}
      />
      <span className="flex-1 truncate font-label text-label-md">{label}</span>
      {hasSubmenu && (
        <Icon name="chevron_right" size={14} className="text-on-surface-variant shrink-0" />
      )}
    </button>
  );
});

/** Render the floating portal context menu for a sidebar thread row. */
export const ThreadContextMenu = memo(function ThreadContextMenu({
  anchor,
  isPinnedThread,
  isPinnedProject,
  isUnread,
  onClose,
  onStartRename,
  onTogglePinThread,
  onTogglePinProject,
  onToggleUnread,
  onOpenInSplit,
  onFork,
  onArchive,
  onDelete,
}: {
  anchor: ThreadMenuAnchor;
  isPinnedThread: boolean;
  isPinnedProject: boolean;
  isUnread: boolean;
  onClose: () => void;
  onStartRename: () => void;
  onTogglePinThread: () => void;
  onTogglePinProject: () => void;
  onToggleUnread: () => void;
  onOpenInSplit?: (direction: 'horizontal' | 'vertical') => void;
  onFork: (mode: 'current' | 'worktree') => void;
  onArchive: () => void;
  onDelete: () => void;
}) {
  const { t } = useI18n();
  const rootRef = useRef<HTMLDivElement>(null);
  const splitSubmenu = useSafeSubmenu();
  const copySubmenu = useSafeSubmenu();
  const forkSubmenu = useSafeSubmenu();

  const onSiblingEnter = (e: ReactMouseEvent<HTMLButtonElement>) => {
    splitSubmenu.onSiblingEnter(e);
    copySubmenu.onSiblingEnter(e);
    forkSubmenu.onSiblingEnter(e);
  };
  const onSiblingMove = (e: ReactMouseEvent<HTMLButtonElement>) => {
    splitSubmenu.onSiblingMove(e);
    copySubmenu.onSiblingMove(e);
    forkSubmenu.onSiblingMove(e);
  };

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && rootRef.current?.contains(e.target)) return;
      onClose();
    };
    const onResize = () => onClose();
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onResize);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onResize);
    };
  }, [onClose]);

  const [measuredH, setMeasuredH] = useState(340);
  useLayoutEffect(() => {
    const h = rootRef.current?.offsetHeight;
    if (h && h > 0) setMeasuredH(h);
  }, [anchor.x, anchor.y]);

  const menuW = 224;
  const menuH = Math.min(measuredH, Math.max(160, window.innerHeight - 32));
  const left = Math.min(Math.max(16, anchor.x), Math.max(16, window.innerWidth - menuW - 16));
  const top = Math.min(Math.max(16, anchor.y), Math.max(16, window.innerHeight - menuH - 16));
  const subOnLeft = left + menuW + 216 > window.innerWidth;
  const subBridgeClass = subOnLeft ? 'right-full pr-2' : 'left-full pl-2';
  const subAnimStyle = {
    '--tobi-origin': subOnLeft ? 'right center' : 'left center',
    '--tobi-enter-x': subOnLeft ? '8px' : '-8px',
  } as CSSProperties;

  const copyText = (txt: string) => {
    void navigator.clipboard?.writeText(txt);
    onClose();
  };

  return createPortal(
    <div
      ref={rootRef}
      role="menu"
      style={{
        position: 'fixed',
        left,
        top,
        width: menuW,
        '--tobi-origin': 'top left',
        '--tobi-enter-y': '-6px',
      } as CSSProperties}
      className="tobi-popover-in app-no-drag z-[90] rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
    >
      <ContextMenuItem
        icon="edit"
        label={t('threadMenu.rename')}
        onMouseEnter={onSiblingEnter}
        onMouseMove={onSiblingMove}
        onClick={onStartRename}
      />
      <ContextMenuItem
        icon="push_pin"
        label={isPinnedThread ? t('threadMenu.unpinThread') : t('threadMenu.pinThread')}
        onMouseEnter={onSiblingEnter}
        onMouseMove={onSiblingMove}
        onClick={onTogglePinThread}
      />
      <ContextMenuItem
        icon="push_pin"
        label={isPinnedProject ? t('threadMenu.unpinProject') : t('threadMenu.pinProject')}
        onMouseEnter={onSiblingEnter}
        onMouseMove={onSiblingMove}
        onClick={onTogglePinProject}
      />
      <ContextMenuItem
        icon={isUnread ? 'mark_chat_read' : 'mark_chat_unread'}
        label={isUnread ? t('threadMenu.markRead') : t('threadMenu.markUnread')}
        onMouseEnter={onSiblingEnter}
        onMouseMove={onSiblingMove}
        onClick={onToggleUnread}
      />

      <div className="my-1 border-t border-hairline" />

      {onOpenInSplit && (
        <div
          ref={splitSubmenu.triggerProps.ref}
          className="relative"
          onMouseEnter={(e) => {
            copySubmenu.onSiblingEnter(e);
            forkSubmenu.onSiblingEnter(e);
            splitSubmenu.triggerProps.onMouseEnter(e);
          }}
          onMouseMove={(e) => {
            copySubmenu.onSiblingMove(e);
            forkSubmenu.onSiblingMove(e);
            splitSubmenu.triggerProps.onMouseMove(e);
          }}
          onMouseLeave={splitSubmenu.triggerProps.onMouseLeave}
        >
          <ContextMenuItem
            icon="split_view"
            label={t('threadMenu.openInSplit')}
            hasSubmenu
            active={splitSubmenu.open}
            onKeyDown={(e) => splitSubmenu.onTriggerKeyDown(e, subOnLeft)}
            onClick={() => {
              copySubmenu.cancelAll();
              forkSubmenu.cancelAll();
              splitSubmenu.setOpen((cur) => !cur);
            }}
          />
          {splitSubmenu.rendered && (
            <div className={cx('app-no-drag absolute -top-1 z-[95]', subBridgeClass)}>
              <div
                {...splitSubmenu.submenuProps}
                role="menu"
                onKeyDown={(e) => splitSubmenu.onSubmenuKeyDown(e, subOnLeft)}
                style={subAnimStyle}
                className={cx(
                  'w-52 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                  splitSubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
                )}
              >
                <ContextMenuItem
                  icon="split_right"
                  label={t('threadMenu.splitRight')}
                  onClick={() => onOpenInSplit('horizontal')}
                />
                <ContextMenuItem
                  icon="split_down"
                  label={t('threadMenu.splitDown')}
                  onClick={() => onOpenInSplit('vertical')}
                />
              </div>
            </div>
          )}
        </div>
      )}

      {/* Copy submenu */}
      <div
        ref={copySubmenu.triggerProps.ref}
        className="relative"
        onMouseEnter={(e) => {
          splitSubmenu.onSiblingEnter(e);
          forkSubmenu.onSiblingEnter(e);
          copySubmenu.triggerProps.onMouseEnter(e);
        }}
        onMouseMove={(e) => {
          splitSubmenu.onSiblingMove(e);
          forkSubmenu.onSiblingMove(e);
          copySubmenu.triggerProps.onMouseMove(e);
        }}
        onMouseLeave={copySubmenu.triggerProps.onMouseLeave}
      >
        <ContextMenuItem
          icon="content_copy"
          label={t('threadMenu.copy')}
          hasSubmenu
          active={copySubmenu.open}
          onKeyDown={(e) => copySubmenu.onTriggerKeyDown(e, subOnLeft)}
          onClick={() => {
            splitSubmenu.cancelAll();
            forkSubmenu.cancelAll();
            copySubmenu.setOpen((cur) => !cur);
          }}
        />
        {copySubmenu.rendered && (
          <div className={cx('app-no-drag absolute -top-1 z-[95]', subBridgeClass)}>
            <div
              {...copySubmenu.submenuProps}
              role="menu"
              onKeyDown={(e) => copySubmenu.onSubmenuKeyDown(e, subOnLeft)}
              style={subAnimStyle}
              className={cx(
                'w-52 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                copySubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
              )}
            >
              <ContextMenuItem
                icon="title"
                label={t('threadMenu.copyTitle')}
                onClick={() => copyText(anchor.thread.title || t('nav.untitledSession'))}
              />
              <ContextMenuItem
                icon="tag"
                label={t('threadMenu.copyThreadId')}
                onClick={() => copyText(anchor.thread.thread_id)}
              />
              <ContextMenuItem
                icon="folder"
                label={t('threadMenu.copyPath')}
                onClick={() => copyText(anchor.thread.workspace_root)}
              />
            </div>
          </div>
        )}
      </div>

      {/* Fork submenu */}
      <div
        ref={forkSubmenu.triggerProps.ref}
        className="relative"
        onMouseEnter={(e) => {
          splitSubmenu.onSiblingEnter(e);
          copySubmenu.onSiblingEnter(e);
          forkSubmenu.triggerProps.onMouseEnter(e);
        }}
        onMouseMove={(e) => {
          splitSubmenu.onSiblingMove(e);
          copySubmenu.onSiblingMove(e);
          forkSubmenu.triggerProps.onMouseMove(e);
        }}
        onMouseLeave={forkSubmenu.triggerProps.onMouseLeave}
      >
        <ContextMenuItem
          icon="call_split"
          label={t('threadMenu.fork')}
          hasSubmenu
          active={forkSubmenu.open}
          onKeyDown={(e) => forkSubmenu.onTriggerKeyDown(e, subOnLeft)}
          onClick={() => {
            splitSubmenu.cancelAll();
            copySubmenu.cancelAll();
            forkSubmenu.setOpen((cur) => !cur);
          }}
        />
        {forkSubmenu.rendered && (
          <div className={cx('app-no-drag absolute -top-1 z-[95]', subBridgeClass)}>
            <div
              {...forkSubmenu.submenuProps}
              role="menu"
              onKeyDown={(e) => forkSubmenu.onSubmenuKeyDown(e, subOnLeft)}
              style={subAnimStyle}
              className={cx(
                'w-56 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                forkSubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
              )}
            >
              <ContextMenuItem
                icon="folder_open"
                label={t('threadMenu.forkCurrent')}
                onClick={() => onFork('current')}
              />
              <ContextMenuItem
                icon="account_tree"
                label={t('threadMenu.forkWorktree')}
                onClick={() => onFork('worktree')}
              />
            </div>
          </div>
        )}
      </div>

      <div className="my-1 border-t border-hairline" />

      <ContextMenuItem
        icon="archive"
        label={t('threadMenu.archive')}
        onMouseEnter={onSiblingEnter}
        onMouseMove={onSiblingMove}
        onClick={onArchive}
      />
      <ContextMenuItem
        icon="delete"
        label={t('threadMenu.delete')}
        danger
        onMouseEnter={onSiblingEnter}
        onMouseMove={onSiblingMove}
        onClick={onDelete}
      />
    </div>,
    document.body,
  );
});
