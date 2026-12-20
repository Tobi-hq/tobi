/**
 * ReviewFileOutline — toggleable right-side file outline sidebar inside
 * `ReviewDiffPane`, displaying staged/unstaged changes (Uncommitted scope)
 * or agent-edited files with quick jump-to-file navigation.
 */
import { memo } from 'react';
import type { GitDiffScope, GitStatusResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { fileExtMeta } from '../stream/TurnFilesModifiedCard';
import { Delta, Icon, ScrollArea, cx, splitSmartPath } from '../ui';
import { baseName, type ParsedFile } from './diffParser';

export interface ReviewFileOutlineProps {
  scope: GitDiffScope;
  files: ParsedFile[];
  gitStatus: GitStatusResult | null;
  activeFilePath: string | null;
  onSelectFile: (path: string) => void;
}

function OutlineRow({
  path,
  active,
  badge,
  badgeClass,
  additions,
  deletions,
  onSelect,
}: {
  path: string;
  active: boolean;
  badge?: string;
  badgeClass?: string;
  additions?: number;
  deletions?: number;
  onSelect: () => void;
}) {
  const parts = splitSmartPath(path);
  const meta = fileExtMeta(path);

  return (
    <button
      type="button"
      onClick={onSelect}
      title={path}
      className={cx(
        'flex w-full items-center gap-2 rounded-md px-2 py-1 text-left transition-colors',
        active
          ? 'bg-surface-container text-on-surface'
          : 'text-on-surface-variant hover:bg-surface-container/60 hover:text-on-surface',
      )}
    >
      <Icon name={meta.icon} size={14} className={cx('shrink-0', meta.colorClass)} />
      <div className="flex min-w-0 flex-1 items-baseline gap-1">
        <span className="shrink-0 font-label text-label-sm text-on-surface">{baseName(path)}</span>
        {parts.dirPrefix && (
          <span className="min-w-0 truncate font-code text-[11px] text-on-surface-variant/70">
            {parts.dirPrefix.replace(/\/$/, '')}
          </span>
        )}
      </div>
      {badge ? (
        <span className={cx('shrink-0 font-code text-[11px] font-semibold', badgeClass)}>
          {badge}
        </span>
      ) : additions !== undefined || deletions !== undefined ? (
        <Delta add={additions ?? 0} del={deletions ?? 0} />
      ) : null}
    </button>
  );
}

/** Right-hand file outline sidebar for the Inspector Review pane. */
export const ReviewFileOutline = memo(function ReviewFileOutline({
  scope,
  files,
  gitStatus,
  activeFilePath,
  onSelectFile,
}: ReviewFileOutlineProps) {
  const { t } = useI18n();
  const isUncommitted = scope === 'uncommitted' && gitStatus !== null;

  const staged = isUncommitted ? gitStatus.staged ?? [] : [];
  const unstaged = isUncommitted ? gitStatus.unstaged ?? [] : [];
  const untracked = isUncommitted ? gitStatus.untracked ?? [] : [];
  const hasUnstagedOrUntracked = unstaged.length > 0 || untracked.length > 0;

  return (
    <aside className="flex w-52 shrink-0 flex-col border-l border-hairline bg-surface-container-low/60">
      <ScrollArea
        axis="y"
        variant="compact"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex flex-col gap-3 p-2"
      >
        {isUncommitted ? (
          <>
            <div className="flex flex-col gap-1">
              <div className="px-2 font-label text-label-sm font-medium text-on-surface-variant">
                {t('review.stagedChanges')}
              </div>
              {staged.length === 0 ? (
                <div className="px-2 py-1 font-body text-body-sm text-on-surface-variant/70">
                  {t('review.noFileChanges')}
                </div>
              ) : (
                staged.map((p) => (
                  <OutlineRow
                    key={`staged-${p}`}
                    path={p}
                    active={activeFilePath === p}
                    badge="S"
                    badgeClass="text-diff-add"
                    onSelect={() => onSelectFile(p)}
                  />
                ))
              )}
            </div>

            <div className="flex flex-col gap-1">
              <div className="px-2 font-label text-label-sm font-medium text-on-surface-variant">
                {t('review.workingChanges')}
              </div>
              {!hasUnstagedOrUntracked && files.length === 0 ? (
                <div className="px-2 py-1 font-body text-body-sm text-on-surface-variant/70">
                  {t('review.noFileChanges')}
                </div>
              ) : (
                <>
                  {unstaged.map((p) => (
                    <OutlineRow
                      key={`unstaged-${p}`}
                      path={p}
                      active={activeFilePath === p}
                      badge="M"
                      badgeClass="text-amber-500"
                      onSelect={() => onSelectFile(p)}
                    />
                  ))}
                  {untracked.map((p) => (
                    <OutlineRow
                      key={`untracked-${p}`}
                      path={p}
                      active={activeFilePath === p}
                      badge="U"
                      badgeClass="text-diff-add"
                      onSelect={() => onSelectFile(p)}
                    />
                  ))}
                </>
              )}
            </div>
          </>
        ) : (
          <div className="flex flex-col gap-1">
            <div className="px-2 font-label text-label-sm font-medium text-on-surface-variant">
              {scope === 'agent_edits' || scope === 'turn'
                ? t('review.agentCodeEdits')
                : t('review.changedFiles')}
            </div>
            {files.length === 0 ? (
              <div className="px-2 py-1 font-body text-body-sm text-on-surface-variant/70">
                {t('review.noFileChanges')}
              </div>
            ) : (
              files.map((f) => (
                <OutlineRow
                  key={f.path}
                  path={f.path}
                  active={activeFilePath === f.path}
                  additions={f.additions}
                  deletions={f.deletions}
                  onSelect={() => onSelectFile(f.path)}
                />
              ))
            )}
          </div>
        )}
      </ScrollArea>
    </aside>
  );
});
