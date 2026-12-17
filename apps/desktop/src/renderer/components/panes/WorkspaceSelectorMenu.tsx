/**
 * WorkspaceSelectorMenu — searchable workspace/project picker dropdown
 * rendered on the `NewConversationView` empty state.
 */
import { useMemo, useState, type CSSProperties } from 'react';
import { useI18n } from '../../i18n';
import type { WorkspaceOption } from '../NewConversationView';
import { Icon, ScrollArea, cx, useDismiss } from '../ui';

/** Searchable workspace selector pill and popover menu. */
export function WorkspaceSelectorMenu({
  activeWorkspaceRoot,
  workspaces,
  open,
  onToggle,
  onClose,
  onWorkspaceChange,
  onOpenFolder,
}: {
  activeWorkspaceRoot: string;
  workspaces: WorkspaceOption[];
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  onWorkspaceChange: (root: string, projectId?: string) => void;
  onOpenFolder?: () => void;
}) {
  const { t } = useI18n();
  const [wsQuery, setWsQuery] = useState('');
  const projectRef = useDismiss(open, () => {
    onClose();
    setWsQuery('');
  });

  const filteredWorkspaces = useMemo(() => {
    const q = wsQuery.trim().toLowerCase();
    if (!q) return workspaces;
    return workspaces.filter(
      (w) =>
        w.name.toLowerCase().includes(q) ||
        w.root.toLowerCase().includes(q) ||
        (w.subtitle && w.subtitle.toLowerCase().includes(q)),
    );
  }, [workspaces, wsQuery]);

  const activeWs = workspaces.find((w) => w.root === activeWorkspaceRoot);
  const activeWsLabel = activeWs
    ? activeWs.subtitle
      ? `${activeWs.name} · ${activeWs.subtitle}`
      : activeWs.name
    : activeWorkspaceRoot || t('newConv.selectWorkspace');

  return (
    <div ref={projectRef} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        title={activeWorkspaceRoot || 'Select workspace folder'}
        onClick={() => {
          if (open) setWsQuery('');
          onToggle();
        }}
        className={cx(
          'inline-flex h-8 max-w-[320px] items-center gap-2 rounded-md px-2 text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container',
          open && 'bg-surface-container',
        )}
      >
        <Icon name="folder" size={16} className="text-on-surface-variant shrink-0" />
        <span className="truncate font-label text-label-md">{activeWsLabel}</span>
        <Icon name="keyboard_arrow_down" size={14} className="text-on-surface-variant/70 shrink-0" />
      </button>

      {open && (
        <div
          role="listbox"
          aria-label={t('newConv.selectWorkspace')}
          style={{ '--tobi-origin': 'top left', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute left-0 top-9 z-20 flex w-72 flex-col gap-1 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
        >
          {workspaces.length > 8 && (
            <input
              type="search"
              value={wsQuery}
              onChange={(e) => setWsQuery(e.target.value)}
              placeholder={t('common.searchOptions')}
              aria-label={t('common.searchOptions')}
              className="w-full rounded border border-hairline bg-surface-container-low px-gutter-xs py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
            />
          )}
          <ScrollArea axis="y" variant="menu" viewportClassName="max-h-64">
            {workspaces.length === 0 ? (
              <span className="block px-gutter-xs py-gutter-xs font-body text-body-sm text-on-surface-variant">
                {t('newConv.noRecentProjects')}
              </span>
            ) : filteredWorkspaces.length === 0 ? (
              <span className="block px-gutter-xs py-gutter-xs text-center font-body text-body-sm text-on-surface-variant">
                {t('common.noOptionsMatch', { query: wsQuery })}
              </span>
            ) : (
              filteredWorkspaces.map((w) => {
                const selected = w.root === activeWorkspaceRoot;
                return (
                  <button
                    key={w.projectId ? `proj:${w.projectId}` : w.root}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    onClick={() => {
                      onWorkspaceChange(w.root, w.projectId);
                      onClose();
                      setWsQuery('');
                    }}
                    className={cx(
                      'flex w-full items-center justify-between gap-gutter-xs rounded-md px-gutter-xs py-1 text-left',
                      'transition-colors duration-state-change ease-state-change hover:bg-surface-container',
                    )}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1 truncate font-label text-label-md text-on-surface">
                        <span className="truncate">
                          {w.name}
                          {w.subtitle ? ` · ${w.subtitle}` : ''}
                        </span>
                        {(w.folderCount ?? 0) > 1 && (
                          <span className="shrink-0 rounded-sm bg-surface-container px-1 font-code text-[10px] text-on-surface-variant tabular-nums">
                            +{w.folderCount! - 1}
                          </span>
                        )}
                      </div>
                      <div className="truncate font-code text-code-sm text-on-surface-variant">
                        {w.root}
                      </div>
                    </div>
                    {selected && <Icon name="check" size={15} className="text-on-surface shrink-0" />}
                  </button>
                );
              })
            )}
          </ScrollArea>
          {onOpenFolder && (
            <div className="border-t border-hairline pt-1">
              <button
                type="button"
                role="option"
                aria-selected={false}
                onClick={() => {
                  onClose();
                  setWsQuery('');
                  onOpenFolder();
                }}
                className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-1 text-left text-on-surface hover:bg-surface-container"
              >
                <Icon name="create_new_folder" size={15} className="text-on-surface-variant" />
                <span className="font-label text-label-md">{t('nav.openFolder')}</span>
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
