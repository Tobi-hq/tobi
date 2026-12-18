/**
 * ArchivedThreadsSection — dedicated Settings management view for archived
 * conversations: search, project filter, open, restore, permanent delete,
 * and batch restore/delete with confirmation dialogs.
 */
import { useMemo, useState } from 'react';
import type { ThreadSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { folderName, relativeTime } from '../rail/railHelpers';
import {
  Button,
  ConfirmDialog,
  EmptyState,
  Icon,
  OverflowTooltip,
  SearchField,
  SearchNoResultsWireframe,
  Select,
  Tooltip,
  cx,
  staggerStyle,
  useFeedback,
} from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface ArchivedThreadsSectionProps {
  archivedThreads: ThreadSummary[];
  onOpenThread: (threadId: string) => void;
  onUnarchiveThread: (threadId: string) => void;
  onDeleteThread: (threadId: string) => void;
  onRestoreAll: () => void;
  onDeleteAll: (threadIds: string[]) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Dedicated Settings management view for searching, restoring, and deleting archived threads. */
export function ArchivedThreadsSection({
  archivedThreads,
  onOpenThread,
  onUnarchiveThread,
  onDeleteThread,
  onRestoreAll,
  onDeleteAll,
}: ArchivedThreadsSectionProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [query, setQuery] = useState('');
  const [projectFilter, setProjectFilter] = useState<string>('all');
  const [pendingDelete, setPendingDelete] = useState<ThreadSummary | null>(null);
  const [confirmDeleteAll, setConfirmDeleteAll] = useState(false);

  const projectOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const th of archivedThreads) {
      if (!th.workspace_root) continue;
      if (!map.has(th.workspace_root)) {
        map.set(th.workspace_root, folderName(th.workspace_root) || th.workspace_root);
      }
    }
    return Array.from(map.entries()).map(([root, label]) => ({ root, label }));
  }, [archivedThreads]);

  const effectiveProject =
    projectFilter === 'all' || projectOptions.some((p) => p.root === projectFilter)
      ? projectFilter
      : 'all';

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return archivedThreads.filter((th) => {
      if (effectiveProject !== 'all' && th.workspace_root !== effectiveProject) {
        return false;
      }
      if (!q) return true;
      return (
        (th.title || t('nav.untitledSession')).toLowerCase().includes(q) ||
        th.workspace_root.toLowerCase().includes(q) ||
        th.thread_id.toLowerCase().includes(q)
      );
    });
  }, [archivedThreads, effectiveProject, query, t]);

  if (archivedThreads.length === 0) {
    return (
      <EmptyState
        icon="archive"
        title={t('archived.emptyTitle')}
        description={t('archived.emptyDesc')}
      />
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {/* Search, project filter, and batch actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          <div className="min-w-[200px] flex-1 max-w-sm">
            <SearchField
              size="sm"
              label={t('archived.searchPlaceholder')}
              placeholder={t('archived.searchPlaceholder')}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          {projectOptions.length > 1 && (
            <Select<string>
              label={t('archived.allProjects')}
              value={effectiveProject}
              onChange={setProjectFilter}
              align="left"
              buttonClassName="h-8 bg-surface-container-lowest text-label-sm"
              options={[
                { value: 'all', label: t('archived.allProjects') },
                ...projectOptions.map((opt) => ({ value: opt.root, label: opt.label })),
              ]}
            />
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            icon="unarchive"
            onClick={() => {
              const count = archivedThreads.length;
              onRestoreAll();
              toast(t('archived.restoredAllToast', { count }));
            }}
          >
            {t('archived.restoreAll')}
          </Button>
          <Button
            variant="danger"
            size="sm"
            icon="delete"
            onClick={() => setConfirmDeleteAll(true)}
          >
            {t('archived.deleteAll')}
          </Button>
        </div>
      </div>

      <div className="font-label text-label-sm text-on-surface-variant tabular-nums">
        {t('archived.countSummary', { count: filtered.length })}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          live
          illustration={<SearchNoResultsWireframe />}
          title={t('archived.noMatch')}
          action={
            query.trim() ? (
              <Button variant="secondary" size="sm" onClick={() => setQuery('')}>
                {t('common.clearFilters')}
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div className="divide-y divide-hairline overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest">
          {filtered.map((th, idx) => {
            const title = th.title || t('nav.untitledSession');
            return (
              <div
                key={th.thread_id}
                style={staggerStyle(idx)}
                className="tobi-stagger-item group flex items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-surface-container-low/60"
              >
                <button
                  type="button"
                  onClick={() => onOpenThread(th.thread_id)}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left"
                >
                  <Icon
                    name="archive"
                    size={16}
                    className="shrink-0 text-on-surface-variant"
                  />
                  <OverflowTooltip
                    text={title}
                    className="min-w-0 flex-1 font-body text-body-md text-on-surface"
                  />
                  {th.workspace_root && (
                    <span className="hidden shrink-0 rounded-sm bg-surface-container px-2 py-0 font-code text-code-sm text-on-surface-variant sm:inline-block">
                      {folderName(th.workspace_root)}
                    </span>
                  )}
                  <span className="shrink-0 font-label text-label-sm tabular-nums text-on-surface-variant">
                    {relativeTime(th.updated_at)}
                  </span>
                </button>

                <div className="flex shrink-0 items-center gap-1">
                  <Tooltip label={t('archived.openThread')}>
                    <button
                      type="button"
                      aria-label={`${t('archived.openThread')}: ${title}`}
                      onClick={() => onOpenThread(th.thread_id)}
                      className="inline-flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                    >
                      <Icon name="open_in_new" size={15} />
                    </button>
                  </Tooltip>
                  <Tooltip label={t('threadMenu.unarchive')}>
                    <button
                      type="button"
                      aria-label={`${t('threadMenu.unarchive')}: ${title}`}
                      onClick={() => {
                        onUnarchiveThread(th.thread_id);
                      }}
                      className="inline-flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                    >
                      <Icon name="unarchive" size={15} />
                    </button>
                  </Tooltip>
                  <Tooltip label={t('threadMenu.delete')}>
                    <button
                      type="button"
                      aria-label={`${t('threadMenu.delete')}: ${title}`}
                      onClick={() => setPendingDelete(th)}
                      className={cx(
                        'inline-flex h-7 w-7 items-center justify-center rounded-md text-error transition-colors hover:bg-error-container/40',
                      )}
                    >
                      <Icon name="delete" size={15} />
                    </button>
                  </Tooltip>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title={t('threadMenu.deleteTitle')}
        description={
          pendingDelete
            ? t('threadMenu.deleteConfirm', {
                title: pendingDelete.title || t('nav.untitledSession'),
              })
            : ''
        }
        confirmLabel={t('threadMenu.delete')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => {
          if (pendingDelete) {
            onDeleteThread(pendingDelete.thread_id);
            toast(t('archived.deletedToast'));
          }
          setPendingDelete(null);
        }}
      />

      <ConfirmDialog
        open={confirmDeleteAll}
        title={t('archived.deleteAllTitle')}
        description={t('archived.deleteAllConfirm', { count: archivedThreads.length })}
        confirmLabel={t('archived.deleteAll')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        onCancel={() => setConfirmDeleteAll(false)}
        onConfirm={() => {
          const ids = archivedThreads.map((x) => x.thread_id);
          onDeleteAll(ids);
          toast(t('archived.deletedAllToast', { count: ids.length }));
          setConfirmDeleteAll(false);
        }}
      />
    </div>
  );
}
