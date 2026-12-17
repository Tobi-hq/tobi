/**
 * FilesExplorerPane — Inspector split file viewer and virtualized directory
 * tree explorer.
 */
import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { FsEntry } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  DelayedSkeleton,
  EmptyState,
  ExpandChevron,
  Icon,
  IconButton,
  OverflowTooltip,
  ScrollArea,
  SearchField,
  cx,
} from '../ui';
import { formatBytes } from './diffParser';
import { buildFileTree, flattenVisibleTree } from './fileTreeHelpers';
import { FileViewerPane, type InspectorFileData } from './FileViewerPane';

export { FileViewerPane, type FileViewerPaneProps, type InspectorFileData } from './FileViewerPane';

export const PLAN_DOC_PATH = '__tobi_plan__.md';

export interface PlanDocument {
  title: string;
  path: string;
  content: string;
  approvalId?: string;
}

const TREE_ROW_HEIGHT = 28;
const TREE_INITIAL_WINDOW = 44;
const TREE_OVERSCAN = 8;
const TREE_VIRTUALIZE_THRESHOLD = 80;

export interface FilesExplorerPaneProps {
  entries: FsEntry[];
  fileQuery: string;
  setFileQuery: (q: string) => void;
  filesLoading: boolean;
  filesError: string | null;
  selectedPath: string | null;
  onSelectFile: (relPath: string) => void;
  fileData: InspectorFileData | undefined;
  fileError: string | undefined;
  fileLoading: boolean;
  copiedFile: string | null;
  setCopiedFile: Dispatch<SetStateAction<string | null>>;
  planDoc?: PlanDocument | null;
  inspectorWidth?: number;
  client?: TobiRpcClient;
  threadId?: string;
}

/** Render the split workspace file viewer and virtualized directory tree sidebar. */
export const FilesExplorerPane = memo(function FilesExplorerPane({
  entries,
  fileQuery,
  setFileQuery,
  filesLoading,
  filesError,
  selectedPath,
  onSelectFile,
  fileData,
  fileError,
  fileLoading,
  copiedFile,
  setCopiedFile,
  planDoc = null,
  inspectorWidth,
  client,
  threadId,
}: FilesExplorerPaneProps) {
  const { t } = useI18n();
  const [treeOpen, setTreeOpen] = useState(() => !selectedPath || (inspectorWidth ?? 0) >= 520);
  const [expandedDirs, setExpandedDirs] = useState<Record<string, boolean>>({});
  const treeScrollRef = useRef<HTMLDivElement>(null);
  const prevSelectedPathRef = useRef<string | null>(selectedPath);

  useEffect(() => {
    if (selectedPath !== prevSelectedPathRef.current) {
      prevSelectedPathRef.current = selectedPath;
      if (selectedPath && (inspectorWidth ?? 0) < 520) {
        setTreeOpen(false);
      }
    }
  }, [inspectorWidth, selectedPath]);

  const tree = useMemo(() => buildFileTree(entries, fileQuery), [entries, fileQuery]);
  const filtering = fileQuery.trim().length > 0;
  const flatRows = useMemo(
    () => flattenVisibleTree(tree, expandedDirs, filtering),
    [expandedDirs, filtering, tree],
  );

  useEffect(() => {
    if (!selectedPath || selectedPath === PLAN_DOC_PATH) return;
    const clean = selectedPath.replace(/\\/g, '/');
    const parts = clean.split('/').filter(Boolean);
    if (parts.length <= 1) return;
    setExpandedDirs((prev) => {
      const next = { ...prev };
      let changed = false;
      let cur = '';
      for (let i = 0; i < parts.length - 1; i++) {
        cur = cur ? `${cur}/${parts[i]}` : parts[i];
        if (!next[cur]) {
          next[cur] = true;
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [selectedPath]);

  const shouldVirtualize = flatRows.length > TREE_VIRTUALIZE_THRESHOLD;
  const [windowRange, setWindowRange] = useState<{ start: number; end: number }>({
    start: 0,
    end: TREE_INITIAL_WINDOW,
  });

  const updateWindow = useCallback(() => {
    const total = flatRows.length;
    if (!shouldVirtualize) {
      setWindowRange({ start: 0, end: total });
      return;
    }
    const scroller = treeScrollRef.current;
    const viewHeight = scroller?.clientHeight ?? 0;
    const scrollTop = scroller?.scrollTop ?? 0;
    if (viewHeight <= 0) {
      setWindowRange({ start: 0, end: Math.min(total, TREE_INITIAL_WINDOW) });
      return;
    }
    const visible = Math.ceil(viewHeight / TREE_ROW_HEIGHT);
    const start = Math.max(0, Math.floor(scrollTop / TREE_ROW_HEIGHT) - TREE_OVERSCAN);
    const end = Math.min(total, start + visible + TREE_OVERSCAN * 2);
    setWindowRange((prev) => (prev.start === start && prev.end === end ? prev : { start, end }));
  }, [flatRows.length, shouldVirtualize]);

  useEffect(() => {
    updateWindow();
    const scroller = treeScrollRef.current;
    if (!treeOpen || !shouldVirtualize || !scroller) return undefined;

    let rafId = 0;
    const onScroll = () => {
      if (rafId) return;
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        updateWindow();
      });
    };
    scroller.addEventListener('scroll', onScroll, { passive: true });
    let ro: ResizeObserver | undefined;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(updateWindow);
      ro.observe(scroller);
    }
    return () => {
      scroller.removeEventListener('scroll', onScroll);
      ro?.disconnect();
      if (rafId) cancelAnimationFrame(rafId);
    };
  }, [shouldVirtualize, treeOpen, updateWindow]);

  const toggleDir = (dirPath: string) => {
    setExpandedDirs((prev) => ({ ...prev, [dirPath]: !prev[dirPath] }));
  };

  const treeToggleButton = (
    <IconButton
      icon="dock_to_left"
      size={16}
      active={treeOpen}
      label={t('workbench.toggleTree')}
      tooltipSide="bottom"
      onClick={() => setTreeOpen((v) => !v)}
      className="h-7 w-7"
    />
  );

  const isPlanSelected = selectedPath === PLAN_DOC_PATH && Boolean(planDoc);
  const treeWidthClass = inspectorWidth && inspectorWidth < 500 ? 'w-44' : 'w-56';

  const startIdx = shouldVirtualize ? Math.min(windowRange.start, flatRows.length) : 0;
  const endIdx = shouldVirtualize
    ? Math.min(Math.max(windowRange.end, startIdx), flatRows.length)
    : flatRows.length;
  const topPad = shouldVirtualize ? startIdx * TREE_ROW_HEIGHT : 0;
  const bottomPad = shouldVirtualize ? Math.max(0, (flatRows.length - endIdx) * TREE_ROW_HEIGHT) : 0;
  const visibleRows = flatRows.slice(startIdx, endIdx);

  return (
    <div
      role="tabpanel"
      aria-label={t('workbench.openFile')}
      className="flex min-h-0 flex-1 overflow-hidden bg-surface-container-lowest"
    >
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        {isPlanSelected && planDoc ? (
          <FileViewerPane
            filePath={planDoc.path || 'plan.md'}
            title={planDoc.title || 'plan.md'}
            fileData={{
              content: planDoc.content,
              total_lines: planDoc.content.split('\n').length,
              truncated: false,
            }}
            fileError={undefined}
            loading={false}
            copiedFile={copiedFile}
            setCopiedFile={setCopiedFile}
            isMarkdown
            headerExtra={treeToggleButton}
            client={client}
            threadId={threadId}
            onOpenWorkspaceFile={onSelectFile}
          />
        ) : selectedPath && selectedPath !== PLAN_DOC_PATH ? (
          <FileViewerPane
            filePath={selectedPath}
            title={selectedPath}
            fileData={fileData}
            fileError={fileError}
            loading={fileLoading}
            copiedFile={copiedFile}
            setCopiedFile={setCopiedFile}
            headerExtra={treeToggleButton}
            client={client}
            threadId={threadId}
            onOpenWorkspaceFile={onSelectFile}
          />
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex items-center justify-between gap-2 border-b border-hairline bg-surface-container-low px-gutter-md py-2">
              <span className="font-label text-label-md text-on-surface-variant">
                {t('workbench.filesTreeTitle')}
              </span>
              {treeToggleButton}
            </div>
            <div className="flex flex-1 items-center justify-center p-gutter-lg">
              <EmptyState
                icon="description"
                title={t('workbench.selectFileTitle')}
                description={t('workbench.selectFileDesc')}
              />
            </div>
          </div>
        )}
      </div>

      {treeOpen && (
        <aside
          aria-label={t('workbench.filesTreeTitle')}
          className={cx(
            'flex min-h-0 shrink-0 flex-col border-l border-hairline bg-surface-container-low/50',
            treeWidthClass,
          )}
        >
          <div className="border-b border-hairline p-2">
            <SearchField
              size="sm"
              label={t('workbench.filterFiles')}
              placeholder={t('workbench.filterFiles')}
              value={fileQuery}
              onChange={(e) => setFileQuery(e.target.value)}
            />
          </div>

          <ScrollArea
            axis="y"
            variant="menu"
            viewportRef={treeScrollRef}
            className="flex min-h-0 flex-1 flex-col"
            viewportClassName="flex min-h-0 flex-1 flex-col gap-rel-tight p-inset-xs"
          >
            <div data-kubai-still="" className="flex flex-col gap-rel-tight">
            {planDoc && (
              <div className="border-b border-hairline/70 pb-inset-xs mb-rel-tight">
                <button
                  type="button"
                  onClick={() => onSelectFile(PLAN_DOC_PATH)}
                  title={planDoc.path || 'plan.md'}
                  className={cx(
                    'flex w-full items-center gap-rel-related rounded-md px-inset-xs py-inset-micro text-left transition-colors',
                    isPlanSelected
                      ? 'bg-surface-container-high text-on-surface font-medium'
                      : 'text-on-surface hover:bg-surface-container',
                  )}
                >
                  <Icon
                    name="assignment"
                    size={14}
                    className={cx('shrink-0', isPlanSelected ? 'text-primary' : 'text-on-surface-variant')}
                  />
                  <span className="min-w-0 flex-1 truncate font-code text-code-sm">
                    plan.md
                  </span>
                  <span className="shrink-0 rounded-full bg-primary/10 px-inset-xs py-0 leading-4 font-label text-[10px] text-primary">
                    {t('plan.currentPlanTag')}
                  </span>
                </button>
              </div>
            )}

            <DelayedSkeleton loading={filesLoading && entries.length === 0} rows={8} variant="list" />
            {filesError && (
              <p className="p-inset-xs font-body text-body-sm text-error">fs.list: {filesError}</p>
            )}
            {!filesLoading && !filesError && flatRows.length === 0 && (
              <div className="px-inset-xs py-space-6 text-center font-body text-body-sm text-on-surface-variant">
                {t('workbench.noFiles')}
              </div>
            )}
            {flatRows.length > 0 && (
              <div className="flex flex-col gap-rel-tight">
                {topPad > 0 && <div style={{ height: topPad }} aria-hidden="true" />}
                {visibleRows.map(({ node, depth, isExpanded }) => {
                  if (node.kind === 'dir') {
                    return (
                      <button
                        key={`dir:${node.path}`}
                        type="button"
                        onClick={() => toggleDir(node.path)}
                        style={{ paddingLeft: 8 + depth * 12 }}
                        className="flex w-full items-center gap-1 rounded-md pr-2 py-1 text-left text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                      >
                        <ExpandChevron open={isExpanded} size={13} />
                        <Icon
                          name={isExpanded ? 'folder_open' : 'folder'}
                          size={14}
                          className="shrink-0 text-on-surface-variant"
                        />
                        <span className="min-w-0 flex-1 truncate font-code text-code-sm">
                          {node.name}
                        </span>
                      </button>
                    );
                  }
                  const active = selectedPath === node.path;
                  const titleTip =
                    node.sizeBytes !== undefined
                      ? `${node.path} (${formatBytes(node.sizeBytes)})`
                      : node.path;
                  return (
                    <button
                      key={`file:${node.path}`}
                      type="button"
                      title={titleTip}
                      onClick={() => onSelectFile(node.path)}
                      style={{ paddingLeft: 22 + depth * 12 }}
                      className={cx(
                        'flex w-full items-center gap-rel-related rounded-md pr-inset-xs py-inset-micro text-left transition-colors',
                        active
                          ? 'bg-surface-container-high text-on-surface font-medium'
                          : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                      )}
                    >
                      <Icon
                        name="description"
                        size={14}
                        className={cx('shrink-0', active ? 'text-primary' : 'text-on-surface-variant')}
                      />
                      <OverflowTooltip
                        text={titleTip}
                        display={node.name}
                        className="min-w-0 flex-1 font-code text-code-sm"
                      />
                    </button>
                  );
                })}
                {bottomPad > 0 && <div style={{ height: bottomPad }} aria-hidden="true" />}
              </div>
            )}
            </div>
          </ScrollArea>
        </aside>
      )}
    </div>
  );
});
