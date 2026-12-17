/**
 * ReviewDiffPane — Inspector diff viewer tab with windowed file selector strip
 * and virtualized unified diff body.
 */
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { GitDiffResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  DelayedSkeleton,
  Delta,
  EmptyState,
  IconButton,
  InPageFindBar,
  OverflowTooltip,
  ScrollArea,
  cx,
  splitSmartPath,
  staggerStyle,
  useDomInPageSearch,
} from '../ui';
import { ExpandableDiffBody, baseName, type ParsedFile } from './diffParser';

const MAX_VISIBLE_FILE_TABS = 5;

export interface ReviewDiffPaneProps {
  files: ParsedFile[];
  current: ParsedFile | null;
  diff: GitDiffResult | null;
  diffError: string | null;
  loading: boolean;
  setSelectedDiffFile: (path: string) => void;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenFile?: (relPath: string) => void;
}

/** Render the changed-files strip and virtualized unified diff viewer for the active file. */
export const ReviewDiffPane = memo(function ReviewDiffPane({
  files,
  current,
  diff,
  diffError,
  loading,
  setSelectedDiffFile,
  client,
  threadId,
  onOpenFile,
}: ReviewDiffPaneProps) {
  const { t } = useI18n();
  const [expandAll, setExpandAll] = useState(false);
  const [showAllFiles, setShowAllFiles] = useState(false);
  const diffScrollRef = useRef<HTMLDivElement>(null);

  const searchTagLabels = useMemo(
    () => ({
      tableHeader: t('scroll.tagTableHeader'),
      tableCell: t('scroll.tagTableCell'),
      codeBlock: t('scroll.tagCodeBlock'),
      heading: t('scroll.tagHeading'),
      toolOutput: t('scroll.tagToolOutput'),
      diff: t('scroll.tagDiff'),
    }),
    [t],
  );

  const findSearch = useDomInPageSearch({
    scrollerRef: diffScrollRef,
    tagLabels: searchTagLabels,
    refreshDeps: [current?.path, expandAll],
  });

  useEffect(() => {
    setExpandAll(false);
  }, [current?.path]);

  const { visibleFiles, hasOverflow, activeIndex } = useMemo(() => {
    const idx = current ? files.findIndex((f) => f.path === current.path) : 0;
    const safeIdx = idx >= 0 ? idx : 0;
    if (showAllFiles || files.length <= MAX_VISIBLE_FILE_TABS) {
      return { visibleFiles: files, hasOverflow: false, activeIndex: safeIdx };
    }
    const half = Math.floor(MAX_VISIBLE_FILE_TABS / 2);
    const maxStart = Math.max(0, files.length - MAX_VISIBLE_FILE_TABS);
    const start = Math.min(maxStart, Math.max(0, safeIdx - half));
    return {
      visibleFiles: files.slice(start, start + MAX_VISIBLE_FILE_TABS),
      hasOverflow: true,
      activeIndex: safeIdx,
    };
  }, [current, files, showAllFiles]);

  const pathParts = current ? splitSmartPath(current.path) : null;

  return (
    <div role="tabpanel" aria-label="Review" className="flex min-h-0 flex-1 flex-col">
      {files.length > 0 && (
        <ScrollArea
          axis="x"
          variant="compact"
          noEndClearance
          className="border-b border-hairline"
          viewportClassName="flex items-center gap-1 px-gutter-sm py-2"
        >
          {visibleFiles.map((f, idx) => (
            <button
              key={f.path}
              type="button"
              onClick={() => setSelectedDiffFile(f.path)}
              style={staggerStyle(Math.min(idx, 12))}
              className={cx(
                'tobi-stagger-item inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1',
                'transition-colors duration-state-change ease-state-change',
                current?.path === f.path
                  ? 'border border-hairline bg-surface-container-lowest text-on-surface'
                  : 'text-on-surface-variant hover:bg-surface-container',
              )}
            >
              <span className="font-label text-label-md">{baseName(f.path)}</span>
              <Delta add={f.additions} del={f.deletions} />
            </button>
          ))}
          {files.length > MAX_VISIBLE_FILE_TABS && (
            <button
              type="button"
              onClick={() => setShowAllFiles((v) => !v)}
              className="ml-auto inline-flex shrink-0 items-center rounded-md border border-hairline px-2 py-1 font-label text-label-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
            >
              {hasOverflow
                ? `${activeIndex + 1}/${files.length} (+${files.length - visibleFiles.length})`
                : `${files.length} files`}
            </button>
          )}
        </ScrollArea>
      )}

      <div className="flex min-h-0 flex-1 flex-col bg-surface-container-lowest">
        <DelayedSkeleton loading={loading && !current} rows={10} variant="code" />
        {diffError && (
          <p className="p-gutter-md font-body text-body-sm text-error">git.diff: {diffError}</p>
        )}
        {!loading && !diffError && !current && (
          <EmptyState
            icon="difference"
            title={t('workbench.noChanges')}
            description={t('workbench.noChangesDesc')}
          />
        )}
        {current && pathParts && (
          <>
            <div className="flex items-center justify-between gap-rel-related border-b border-hairline bg-surface-container-low px-inset-md py-inset-xs">
              <OverflowTooltip
                text={current.path}
                display={
                  pathParts.dirPrefix ? (
                    <span className="flex min-w-0 items-baseline">
                      <span className="min-w-0 truncate text-on-surface-variant">
                        {pathParts.dirPrefix}
                      </span>
                      <span className="shrink-0 text-on-surface">{pathParts.fileName}</span>
                    </span>
                  ) : (
                    pathParts.fileName
                  )
                }
                className="min-w-0 flex-1 font-code text-code-sm text-on-surface-variant"
              />
              <div className="flex shrink-0 items-center gap-rel-tight">
                {diff?.truncated && (
                  <span className="mr-1 font-label text-label-sm text-on-surface-variant shrink-0">
                    truncated
                  </span>
                )}
                <IconButton
                  icon={expandAll ? 'unfold_less' : 'unfold_more'}
                  size={15}
                  active={expandAll}
                  label={expandAll ? t('diff.collapseContext') : t('diff.expandAll')}
                  tooltipSide="bottom"
                  className="h-7 w-7"
                  onClick={() => setExpandAll((v) => !v)}
                />
                {onOpenFile && (
                  <IconButton
                    icon="open_in_new"
                    size={15}
                    label={t('diff.openInFiles')}
                    tooltipSide="bottom"
                    className="h-7 w-7"
                    onClick={() => onOpenFile(current.path)}
                  />
                )}
              </div>
            </div>
            <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
              <InPageFindBar
                open={findSearch.isOpen}
                query={findSearch.query}
                onChangeQuery={findSearch.setQuery}
                matchCount={findSearch.matches.length}
                activeIndex={findSearch.activeIndex}
                onNext={findSearch.nextMatch}
                onPrev={findSearch.prevMatch}
                onClose={findSearch.close}
                placeholder={t('scroll.findPlaceholder')}
                noMatchesLabel={t('scroll.findNoMatches')}
                prevLabel={t('scroll.findPrev')}
                nextLabel={t('scroll.findNext')}
                closeLabel={t('common.dismiss')}
              />
              <ScrollArea
                axis="both"
                noEndClearance
                viewportRef={diffScrollRef}
                searchMatches={findSearch.matches}
                activeMatchIndex={findSearch.activeIndex}
                onSelectMatch={(idx) => findSearch.setActiveIndex(idx)}
                className="flex min-h-0 flex-1 flex-col"
                viewportClassName="min-h-0 flex-1 py-gutter-xs font-code text-code-sm"
              >
                <ExpandableDiffBody
                  rows={current.rows}
                  filePath={current.path}
                  client={client}
                  threadId={threadId}
                  expandAll={expandAll}
                  scrollContainerRef={diffScrollRef}
                />
              </ScrollArea>
            </div>
          </>
        )}
      </div>
    </div>
  );
});
