/**
 * ReviewDiffPane — Inspector diff review workbench with scope selector
 * (Uncommitted / Branch / Agent Edits / For Turn), stacked collapsible file
 * cards, unified & side-by-side split diff modes, whitespace toggle, inline
 * Git commit popover, in-page find, and toggleable file outline sidebar.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { GitDiffResult, GitDiffScope, GitStatusResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { fileExtMeta } from '../stream/TurnFilesModifiedCard';
import {
  DelayedSkeleton,
  Delta,
  EmptyState,
  Icon,
  IconButton,
  InPageFindBar,
  OverflowTooltip,
  ScrollArea,
  cx,
  splitSmartPath,
  useDomInPageSearch,
  useFeedback,
} from '../ui';
import { ExpandableDiffBody, baseName, type ParsedFile } from './diffParser';
import type { InspectorReviewTurnRequest } from './inspectorTypes';
import { ReviewFileOutline } from './ReviewFileOutline';
import { SplitDiffBody } from './SplitDiffBody';

export interface ReviewDiffPaneProps {
  files: ParsedFile[];
  current: ParsedFile | null;
  diff: GitDiffResult | null;
  gitStatus?: GitStatusResult | null;
  diffError: string | null;
  loading: boolean;
  selectedDiffFile?: string | null;
  setSelectedDiffFile: (path: string) => void;
  reviewScope: GitDiffScope;
  onChangeScope: (scope: GitDiffScope) => void;
  turnFilter: InspectorReviewTurnRequest | null;
  onClearTurnFilter: () => void;
  ignoreWhitespace: boolean;
  onToggleIgnoreWhitespace: () => void;
  focusDiffFile?: { path: string; nonce: number } | null;
  onRefreshDiff?: () => void;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenFile?: (relPath: string) => void;
}

/** Stacked multi-file diff review pane with scope selector, split view, commit, and outline. */
export const ReviewDiffPane = memo(function ReviewDiffPane({
  files,
  diff,
  gitStatus = null,
  diffError,
  loading,
  selectedDiffFile,
  setSelectedDiffFile,
  reviewScope,
  onChangeScope,
  turnFilter,
  onClearTurnFilter,
  ignoreWhitespace,
  onToggleIgnoreWhitespace,
  focusDiffFile,
  onRefreshDiff,
  client,
  threadId,
  onOpenFile,
}: ReviewDiffPaneProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [splitMode, setSplitMode] = useState(false);
  const [showOutline, setShowOutline] = useState(false);
  const [collapsedMap, setCollapsedMap] = useState<Record<string, boolean>>({});
  const [expandContextMap, setExpandContextMap] = useState<Record<string, boolean>>({});
  const [scopeMenuOpen, setScopeMenuOpen] = useState(false);
  const [optionsMenuOpen, setOptionsMenuOpen] = useState(false);
  const [commitOpen, setCommitOpen] = useState(false);
  const [commitMessage, setCommitMessage] = useState('');
  const [commitStageAll, setCommitStageAll] = useState(true);
  const [committing, setCommitting] = useState(false);
  const [commitError, setCommitError] = useState<string | null>(null);

  const diffScrollRef = useRef<HTMLDivElement>(null);
  const fileCardRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const scopeMenuRef = useRef<HTMLDivElement>(null);
  const optionsMenuRef = useRef<HTMLDivElement>(null);
  const commitPopoverRef = useRef<HTMLDivElement>(null);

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
    refreshDeps: [files.length, splitMode, collapsedMap, expandContextMap],
  });

  // Dismiss popovers on outside click.
  useEffect(() => {
    if (!scopeMenuOpen && !optionsMenuOpen && !commitOpen) return undefined;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (scopeMenuOpen && scopeMenuRef.current && !scopeMenuRef.current.contains(target)) {
        setScopeMenuOpen(false);
      }
      if (optionsMenuOpen && optionsMenuRef.current && !optionsMenuRef.current.contains(target)) {
        setOptionsMenuOpen(false);
      }
      if (commitOpen && commitPopoverRef.current && !commitPopoverRef.current.contains(target)) {
        setCommitOpen(false);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [commitOpen, optionsMenuOpen, scopeMenuOpen]);

  const scrollToFile = useCallback(
    (filePath: string) => {
      setSelectedDiffFile(filePath);
      setCollapsedMap((prev) => (prev[filePath] ? { ...prev, [filePath]: false } : prev));
      window.requestAnimationFrame(() => {
        const el =
          fileCardRefs.current[filePath] ??
          Object.entries(fileCardRefs.current).find(
            ([k]) => k === filePath || k.endsWith(`/${filePath}`) || filePath.endsWith(`/${k}`),
          )?.[1];
        el?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    },
    [setSelectedDiffFile],
  );

  useEffect(() => {
    if (!focusDiffFile?.path || loading) return;
    scrollToFile(focusDiffFile.path);
  }, [focusDiffFile?.nonce, focusDiffFile?.path, loading, files.length, scrollToFile]);

  const totals = useMemo(() => {
    let add = 0;
    let del = 0;
    for (const f of files) {
      add += f.additions;
      del += f.deletions;
    }
    return { add, del };
  }, [files]);

  const allCollapsed = useMemo(
    () => files.length > 0 && files.every((f) => Boolean(collapsedMap[f.path])),
    [collapsedMap, files],
  );

  const toggleAllCollapsed = useCallback(() => {
    if (allCollapsed) {
      setCollapsedMap({});
    } else {
      const next: Record<string, boolean> = {};
      for (const f of files) next[f.path] = true;
      setCollapsedMap(next);
    }
  }, [allCollapsed, files]);

  const handleCommit = useCallback(async () => {
    const msg = commitMessage.trim();
    if (!msg || !client || !threadId || committing) return;
    setCommitting(true);
    setCommitError(null);
    try {
      const res = await client.call('git.commit', {
        thread_id: threadId,
        message: msg,
        stage_all: commitStageAll,
      });
      if (!res.ok) {
        setCommitError(res.error || t('review.commitFailed'));
        return;
      }
      setCommitMessage('');
      setCommitOpen(false);
      toast(
        res.commit_sha
          ? t('review.commitSuccessSha', { sha: res.commit_sha })
          : t('review.commitSuccess'),
      );
      onRefreshDiff?.();
    } catch (e) {
      setCommitError(e instanceof Error ? e.message : String(e));
    } finally {
      setCommitting(false);
    }
  }, [client, commitMessage, commitStageAll, committing, onRefreshDiff, t, threadId, toast]);

  const branchName = diff?.branch || gitStatus?.branch || 'main';
  const baseBranchName = diff?.base_branch || `origin/${branchName}`;
  const scopeLabel =
    reviewScope === 'branch'
      ? t('review.scopeBranch', { branch: branchName })
      : reviewScope === 'agent_edits'
        ? t('review.scopeAgentEdits')
        : t('review.scopeUncommitted');

  const isTurnMode = reviewScope === 'turn' && Boolean(turnFilter);
  const turnSnippet = (turnFilter?.turnPrompt ?? '').trim() || t('review.turnUntitled');

  return (
    <div role="tabpanel" aria-label="Review" className="flex min-h-0 flex-1 flex-col">
      {/* Top Review Toolbar */}
      <div className="relative flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-container-low px-3 py-2">
        {/* Left: Scope Selector or For-Turn Pill + Total Delta */}
        <div className="flex min-w-0 items-center gap-2">
          {isTurnMode ? (
            <div className="flex min-w-0 items-center overflow-hidden rounded-md border border-hairline bg-surface-container-lowest">
              <span className="shrink-0 bg-surface-container px-2 py-1 font-label text-label-sm font-medium text-on-surface">
                {t('review.forTurn')}
              </span>
              <span
                title={turnSnippet}
                className="max-w-44 truncate px-2 py-1 font-body text-body-sm text-on-surface-variant"
              >
                {turnSnippet}
              </span>
              <button
                type="button"
                onClick={onClearTurnFilter}
                aria-label={t('common.dismiss')}
                className="inline-flex h-6 w-6 shrink-0 items-center justify-center text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
              >
                <Icon name="close" size={14} />
              </button>
            </div>
          ) : (
            <div ref={scopeMenuRef} className="relative">
              <button
                type="button"
                onClick={() => setScopeMenuOpen((v) => !v)}
                className="inline-flex items-center gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-label text-label-md text-on-surface transition-colors hover:bg-surface-container"
              >
                <span className="max-w-36 truncate">{scopeLabel}</span>
                <Icon name="expand_more" size={15} className="text-on-surface-variant" />
              </button>

              {scopeMenuOpen && (
                <div className="absolute left-0 top-full z-30 mt-1 w-64 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-lg">
                  {(
                    [
                      {
                        scope: 'uncommitted' as const,
                        title: t('review.scopeUncommitted'),
                        desc: t('review.scopeUncommittedDesc'),
                      },
                      {
                        scope: 'branch' as const,
                        title: t('review.scopeBranch', { branch: branchName }),
                        desc: t('review.scopeBranchDesc', { base: baseBranchName }),
                      },
                      {
                        scope: 'agent_edits' as const,
                        title: t('review.scopeAgentEdits'),
                        desc: t('review.scopeAgentEditsDesc'),
                      },
                    ] as const
                  ).map((item) => {
                    const active = reviewScope === item.scope;
                    return (
                      <button
                        key={item.scope}
                        type="button"
                        onClick={() => {
                          setScopeMenuOpen(false);
                          onChangeScope(item.scope);
                        }}
                        className={cx(
                          'flex w-full items-center justify-between gap-2 rounded-md px-2 py-2 text-left transition-colors',
                          active ? 'bg-surface-container' : 'hover:bg-surface-container/60',
                        )}
                      >
                        <div className="flex min-w-0 flex-col">
                          <span className="font-label text-label-md font-medium text-on-surface">
                            {item.title}
                          </span>
                          <span className="truncate font-body text-[11px] text-on-surface-variant">
                            {item.desc}
                          </span>
                        </div>
                        {active && <Icon name="check" size={15} className="shrink-0 text-primary" />}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {files.length > 0 && <Delta add={totals.add} del={totals.del} />}
        </div>

        {/* Right: Commit, Options Menu, Find, Outline Toggle */}
        <div className="flex shrink-0 items-center gap-1">
          {client && threadId && (
            <div ref={commitPopoverRef} className="relative">
              <button
                type="button"
                onClick={() => {
                  setCommitError(null);
                  setCommitOpen((v) => !v);
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full bg-primary px-3 font-label text-label-sm font-medium text-on-primary transition-opacity hover:opacity-90"
              >
                <span>{t('review.commit')}</span>
              </button>

              {commitOpen && (
                <div className="absolute right-0 top-full z-30 mt-2 w-72 rounded-lg border border-hairline bg-surface-container-lowest p-3 shadow-lg">
                  <div className="mb-2 font-label text-label-md font-medium text-on-surface">
                    {t('review.commitTitle')}
                  </div>
                  <textarea
                    rows={3}
                    value={commitMessage}
                    onChange={(e) => setCommitMessage(e.target.value)}
                    onKeyDown={(e) => {
                      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                        e.preventDefault();
                        void handleCommit();
                      }
                    }}
                    placeholder={t('review.commitPlaceholder')}
                    className="w-full resize-none rounded-md border border-hairline bg-surface-container-low px-2 py-2 font-body text-body-sm text-on-surface outline-none focus:border-primary"
                  />
                  <label className="mt-2 flex cursor-pointer items-center gap-2 font-body text-body-sm text-on-surface-variant">
                    <input
                      type="checkbox"
                      checked={commitStageAll}
                      onChange={(e) => setCommitStageAll(e.target.checked)}
                      className="rounded border-hairline"
                    />
                    <span>{t('review.commitStageAll')}</span>
                  </label>
                  {commitError && (
                    <p className="mt-2 font-body text-[11px] text-error break-words">
                      {commitError}
                    </p>
                  )}
                  <div className="mt-3 flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setCommitOpen(false)}
                      className="rounded-md px-2 py-1 font-label text-label-sm text-on-surface-variant hover:bg-surface-container"
                    >
                      {t('common.cancel')}
                    </button>
                    <button
                      type="button"
                      disabled={committing || !commitMessage.trim()}
                      onClick={() => void handleCommit()}
                      className="rounded-md bg-primary px-3 py-1 font-label text-label-sm font-medium text-on-primary disabled:opacity-50"
                    >
                      {committing ? t('review.committing') : t('review.commit')}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* View Options Menu (⋮) */}
          <div ref={optionsMenuRef} className="relative">
            <IconButton
              icon="more_vert"
              size={16}
              active={optionsMenuOpen}
              label={t('review.viewOptions')}
              tooltipSide="bottom"
              className="h-7 w-7"
              onClick={() => setOptionsMenuOpen((v) => !v)}
            />
            {optionsMenuOpen && (
              <div className="absolute right-0 top-full z-30 mt-1 w-48 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-lg">
                <button
                  type="button"
                  onClick={() => {
                    setSplitMode((v) => !v);
                    setOptionsMenuOpen(false);
                  }}
                  className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
                >
                  <span className="inline-flex items-center gap-2">
                    <Icon name="vertical_split" size={15} className="text-on-surface-variant" />
                    <span>{t('review.splitView')}</span>
                  </span>
                  {splitMode && <Icon name="check" size={14} className="text-primary" />}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onToggleIgnoreWhitespace();
                    setOptionsMenuOpen(false);
                  }}
                  className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
                >
                  <span className="inline-flex items-center gap-2">
                    <Icon name="space_bar" size={15} className="text-on-surface-variant" />
                    <span>{t('review.hideWhitespace')}</span>
                  </span>
                  {ignoreWhitespace && <Icon name="check" size={14} className="text-primary" />}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    toggleAllCollapsed();
                    setOptionsMenuOpen(false);
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
                >
                  <Icon
                    name={allCollapsed ? 'unfold_more' : 'unfold_less'}
                    size={15}
                    className="text-on-surface-variant"
                  />
                  <span>{allCollapsed ? t('review.expandAllFiles') : t('review.collapseAllFiles')}</span>
                </button>
              </div>
            )}
          </div>

          <IconButton
            icon="search"
            size={16}
            active={findSearch.isOpen}
            label={t('scroll.findPlaceholder')}
            tooltipSide="bottom"
            className="h-7 w-7"
            onClick={() => (findSearch.isOpen ? findSearch.close() : findSearch.open())}
          />

          <IconButton
            icon="toc"
            size={16}
            active={showOutline}
            label={t('review.toggleOutline')}
            tooltipSide="bottom"
            className="h-7 w-7"
            onClick={() => setShowOutline((v) => !v)}
          />
        </div>
      </div>

      {/* Main Content + Optional Right File Outline */}
      <div className="flex min-h-0 flex-1 overflow-hidden bg-surface-container-lowest">
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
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

          <DelayedSkeleton loading={loading && files.length === 0} rows={10} variant="code" />
          {diffError && (
            <p className="p-gutter-md font-body text-body-sm text-error">git.diff: {diffError}</p>
          )}
          {!loading && !diffError && files.length === 0 && (
            <EmptyState
              icon="difference"
              title={t('workbench.noChanges')}
              description={t('workbench.noChangesDesc')}
            />
          )}

          {files.length > 0 && (
            <ScrollArea
              axis="both"
              noEndClearance
              viewportRef={diffScrollRef}
              searchMatches={findSearch.matches}
              activeMatchIndex={findSearch.activeIndex}
              onSelectMatch={(idx) => findSearch.setActiveIndex(idx)}
              className="flex min-h-0 flex-1 flex-col"
              viewportClassName="min-h-0 flex-1"
            >
              <div className="flex flex-col divide-y divide-hairline">
                {files.map((file) => {
                  const isCollapsed = Boolean(collapsedMap[file.path]);
                  const isExpandedCtx = Boolean(expandContextMap[file.path]);
                  const parts = splitSmartPath(file.path);
                  const meta = fileExtMeta(file.path);
                  return (
                    <div
                      key={file.path}
                      ref={(el) => {
                        fileCardRefs.current[file.path] = el;
                      }}
                      className="flex flex-col"
                    >
                      <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-hairline/70 bg-surface-container-low px-3 py-2">
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedDiffFile(file.path);
                            setCollapsedMap((prev) => ({
                              ...prev,
                              [file.path]: !prev[file.path],
                            }));
                          }}
                          className="flex min-w-0 flex-1 items-center gap-2 text-left"
                        >
                          <Icon
                            name={meta.icon}
                            size={15}
                            className={cx('shrink-0', meta.colorClass)}
                          />
                          <OverflowTooltip
                            text={file.path}
                            display={
                              <span className="flex min-w-0 items-baseline gap-2">
                                <span className="shrink-0 font-label text-label-md font-medium text-on-surface">
                                  {baseName(file.path)}
                                </span>
                                {parts.dirPrefix && (
                                  <span className="min-w-0 truncate font-code text-code-sm text-on-surface-variant/75">
                                    {parts.dirPrefix.replace(/\/$/, '')}
                                  </span>
                                )}
                              </span>
                            }
                            className="min-w-0 flex-1"
                          />
                        </button>

                        <div className="flex shrink-0 items-center gap-1">
                          <Delta add={file.additions} del={file.deletions} />
                          {!splitMode && !isCollapsed && (
                            <IconButton
                              icon={isExpandedCtx ? 'unfold_less' : 'unfold_more'}
                              size={15}
                              active={isExpandedCtx}
                              label={
                                isExpandedCtx ? t('diff.collapseContext') : t('diff.expandAll')
                              }
                              tooltipSide="bottom"
                              className="h-6 w-6"
                              onClick={() =>
                                setExpandContextMap((prev) => ({
                                  ...prev,
                                  [file.path]: !prev[file.path],
                                }))
                              }
                            />
                          )}
                          {onOpenFile && (
                            <IconButton
                              icon="open_in_new"
                              size={14}
                              label={t('diff.openInFiles')}
                              tooltipSide="bottom"
                              className="h-6 w-6"
                              onClick={() => onOpenFile(file.path)}
                            />
                          )}
                          <IconButton
                            icon={isCollapsed ? 'chevron_right' : 'expand_more'}
                            size={16}
                            label={isCollapsed ? t('review.expandAllFiles') : t('review.collapseAllFiles')}
                            tooltipSide="bottom"
                            className="h-6 w-6"
                            onClick={() =>
                              setCollapsedMap((prev) => ({
                                ...prev,
                                [file.path]: !prev[file.path],
                              }))
                            }
                          />
                        </div>
                      </div>

                      {!isCollapsed && (
                        <div className="py-1 font-code text-code-sm">
                          {splitMode ? (
                            <SplitDiffBody rows={file.rows} />
                          ) : (
                            <ExpandableDiffBody
                              rows={file.rows}
                              filePath={file.path}
                              client={client}
                              threadId={threadId}
                              expandAll={isExpandedCtx}
                              scrollContainerRef={diffScrollRef}
                            />
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
              {diff?.truncated && (
                <div className="border-t border-hairline px-3 py-2 font-label text-label-sm text-on-surface-variant">
                  {t('review.diffTruncated')}
                </div>
              )}
            </ScrollArea>
          )}
        </div>

        {showOutline && (
          <ReviewFileOutline
            scope={reviewScope}
            files={files}
            gitStatus={gitStatus}
            activeFilePath={selectedDiffFile ?? files[0]?.path ?? null}
            onSelectFile={scrollToFile}
          />
        )}
      </div>
    </div>
  );
});
