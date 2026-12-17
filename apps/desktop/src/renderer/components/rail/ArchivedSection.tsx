/**
 * ArchivedSection — collapsible sidebar section for archived threads with
 * quick unarchive and delete triggers.
 */
import { memo, useState } from 'react';
import type { ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { ExpandChevron, Expandable, Icon, Tooltip, cx } from '../ui';

export interface ArchivedSectionProps {
  archivedThreads: ThreadSummary[];
  highlightedThreadId: string | null;
  onSelectThread: (threadId: string) => void;
  onUnarchiveThread?: (threadId: string) => void;
  onRequestDeleteThread?: (thread: ThreadSummary) => void;
  onOpenArchivedSettings?: () => void;
}

/** Render the collapsible Archived Threads list at the bottom of LeftRail. */
export const ArchivedSection = memo(function ArchivedSection({
  archivedThreads,
  highlightedThreadId,
  onSelectThread,
  onUnarchiveThread,
  onRequestDeleteThread,
  onOpenArchivedSettings,
}: ArchivedSectionProps) {
  const { t } = useI18n();
  const [archivedOpen, setArchivedOpen] = useState(false);

  if (archivedThreads.length === 0) return null;

  return (
    <div
      data-scroll-group={t('threadMenu.archivedSection', { count: archivedThreads.length })}
      className="mt-2 border-t border-hairline/70 pt-2"
    >
      <div className="flex items-center justify-between gap-1">
        <button
          type="button"
          aria-expanded={archivedOpen}
          onClick={() => setArchivedOpen((v) => !v)}
          className="flex min-w-0 flex-1 items-center gap-1 rounded-md px-2 py-1 text-left text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
        >
          <ExpandChevron open={archivedOpen} size={15} />
          <span className="truncate font-label text-label-sm">
            {t('threadMenu.archivedSection', { count: archivedThreads.length })}
          </span>
        </button>
        {onOpenArchivedSettings && (
          <Tooltip label={t('archived.manageInSettings')}>
            <button
              type="button"
              aria-label={t('archived.manageInSettings')}
              onClick={onOpenArchivedSettings}
              className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="tune" size={14} />
            </button>
          </Tooltip>
        )}
      </div>
      <Expandable open={archivedOpen}>
        <div className="mt-1 flex flex-col gap-1 pl-2">
          {archivedThreads.map((th) => {
            const active = th.thread_id === highlightedThreadId;
            return (
              <div
                key={th.thread_id}
                className={cx(
                  'group flex h-8 items-center justify-between gap-1 rounded-md px-2',
                  active ? 'bg-surface-container' : 'hover:bg-surface-container',
                )}
              >
                <button
                  type="button"
                  onClick={() => onSelectThread(th.thread_id)}
                  className="min-w-0 flex-1 truncate text-left font-body text-body-sm text-on-surface-variant hover:text-on-surface"
                >
                  {th.title || t('nav.untitledSession')}
                </button>
                {(onUnarchiveThread || onRequestDeleteThread) && (
                  <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 tobi-touch-visible">
                    {onUnarchiveThread && (
                      <Tooltip label={t('threadMenu.unarchive')}>
                        <button
                          type="button"
                          aria-label={t('threadMenu.unarchive')}
                          onClick={() => onUnarchiveThread(th.thread_id)}
                          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface"
                        >
                          <Icon name="unarchive" size={14} />
                        </button>
                      </Tooltip>
                    )}
                    {onRequestDeleteThread && (
                      <Tooltip label={t('threadMenu.delete')}>
                        <button
                          type="button"
                          aria-label={t('threadMenu.delete')}
                          onClick={() => onRequestDeleteThread(th)}
                          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-error hover:bg-error-container/40"
                        >
                          <Icon name="delete" size={14} />
                        </button>
                      </Tooltip>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </Expandable>
    </div>
  );
});
