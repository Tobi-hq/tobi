/**
 * ThreadRow — memoized sidebar thread item with inline rename, running/delta
 * status indicator, and hover Archive + More action buttons.
 */
import { memo, useEffect, useState } from 'react';
import type { ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Delta, Icon, OverflowTooltip, Tooltip, cx } from '../ui';
import { TOBI_THREAD_DRAG_MIME } from '../app/useSplitPanes';
import type { ThreadMeta } from '../LeftRail';
import { relativeTime } from './railHelpers';

export interface ThreadRowProps {
  thread: ThreadSummary;
  active: boolean;
  openInSplit?: boolean;
  pinned: boolean;
  unread: boolean;
  menuOpen: boolean;
  editing: boolean;
  meta: ThreadMeta;
  onSelect: () => void;
  onArchive?: () => void;
  onOpenMenu: (x: number, y: number) => void;
  onCommitRename: (nextTitle: string) => void;
  onCancelRename: () => void;
}

/** Render a single thread row inside a LeftRail project group. */
export const ThreadRow = memo(function ThreadRow({
  thread,
  active,
  openInSplit = false,
  pinned,
  unread,
  menuOpen,
  editing,
  meta,
  onSelect,
  onArchive,
  onOpenMenu,
  onCommitRename,
  onCancelRename,
}: ThreadRowProps) {
  const { t } = useI18n();
  const [draft, setDraft] = useState(thread.title || '');
  useEffect(() => {
    if (editing) setDraft(thread.title || '');
  }, [editing, thread.title]);

  const isRunning = Boolean(meta.running || thread.active_turn_id);

  if (editing) {
    return (
      <div className="flex items-center rounded-md border border-primary bg-surface-container-lowest px-2 py-1">
        <input
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={() => onCommitRename(draft.trim())}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              onCommitRename(draft.trim());
            } else if (e.key === 'Escape') {
              e.preventDefault();
              onCancelRename();
            }
          }}
          aria-label={t('threadMenu.rename')}
          className="w-full bg-transparent font-label text-label-md text-on-surface focus:outline-none"
        />
      </div>
    );
  }

  return (
    <div
      draggable={!editing}
      onDragStart={(e) => {
        if (editing) return;
        e.dataTransfer.setData(
          TOBI_THREAD_DRAG_MIME,
          JSON.stringify({ threadId: thread.thread_id, title: thread.title || '' }),
        );
        e.dataTransfer.effectAllowed = 'copyMove';
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onOpenMenu(e.clientX, e.clientY);
      }}
      className={cx(
        'group relative flex h-8 items-center justify-between gap-1 rounded-md px-2 transition-colors duration-state-change ease-state-change',
        active
          ? 'bg-surface-container text-on-surface'
          : openInSplit
            ? 'bg-surface-container/60 text-on-surface'
            : menuOpen
              ? 'bg-surface-container text-on-surface'
              : 'text-on-surface hover:bg-surface-container',
      )}
    >
      {openInSplit && !active && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-1 left-0 w-0.5 rounded-full bg-primary/60"
        />
      )}
      <button
        type="button"
        onClick={onSelect}
        className="flex min-w-0 flex-1 items-center gap-1 text-left"
      >
        {unread && !active && (
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-status-running" aria-label="Unread" />
        )}
        {pinned && (
          <Icon name="push_pin" size={12} className="shrink-0 text-on-surface-variant" />
        )}
        {thread.sandbox_backend && thread.sandbox_backend !== 'local-os' && (
          <span
            title={thread.sandbox_backend}
            className="inline-flex shrink-0 items-center text-on-surface-variant"
          >
            <Icon
              name={thread.sandbox_backend === 'docker' ? 'deployed_code' : 'cloud'}
              size={13}
            />
          </span>
        )}
        <OverflowTooltip
          text={thread.title || t('nav.untitledSession')}
          className={cx(
            'flex-1 font-body text-body-sm text-on-surface',
            (active || unread) && 'font-medium',
          )}
        />
      </button>

      {/* Default trailing status / time — hides on hover/focus/touch to reveal action icons */}
      <div
        className={cx(
          'flex shrink-0 items-center gap-1 tobi-touch-hide',
          menuOpen ? 'hidden' : 'group-hover:hidden group-focus-within:hidden',
        )}
      >
        {isRunning ? (
          <>
            <Icon name="progress_activity" size={14} spin className="text-status-running" />
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('nav.running')}
            </span>
          </>
        ) : (
          <>
            <Delta add={meta.add} del={meta.del} />
            <span className="font-label text-label-sm text-on-surface-variant tabular-nums">
              {relativeTime(thread.updated_at)}
            </span>
          </>
        )}
      </div>

      {/* Hover / focus / touch / menu-open action buttons: Archive + More */}
      <div
        className={cx(
          'shrink-0 items-center gap-1 tobi-touch-flex',
          menuOpen ? 'flex' : 'hidden group-hover:flex group-focus-within:flex',
        )}
      >
        {onArchive && (
          <Tooltip label={t('threadMenu.archive')}>
            <button
              type="button"
              aria-label={t('threadMenu.archive')}
              onClick={(e) => {
                e.stopPropagation();
                onArchive();
              }}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface"
            >
              <Icon name="archive" size={15} />
            </button>
          </Tooltip>
        )}
        <Tooltip label={t('threadMenu.moreActions')} disabled={menuOpen}>
          <button
            type="button"
            aria-label={t('threadMenu.moreActions')}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={(e) => {
              e.stopPropagation();
              const r = e.currentTarget.getBoundingClientRect();
              onOpenMenu(r.right + 4, r.top);
            }}
            className={cx(
              'inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface',
              menuOpen && 'bg-surface-container-high text-on-surface',
            )}
          >
            <Icon name="more_vert" size={16} />
          </button>
        </Tooltip>
      </div>
    </div>
  );
});
