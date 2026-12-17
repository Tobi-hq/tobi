/**
 * FileViewerPane — Inspector file viewer with Markdown preview (plus relative
 * workspace asset resolution) and virtualized line-numbered source code view.
 */
import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { AssistantMessage } from '../stream/MarkdownView';
import {
  DelayedSkeleton,
  IconButton,
  InPageFindBar,
  OverflowTooltip,
  ScrollArea,
  Segmented,
  buildHeadingLandmarks,
  resolveActiveLandmarkId,
  splitSmartPath,
  useDomInPageSearch,
  type ScrollLandmark,
} from '../ui';
import {
  extractRelativeImagePaths,
  extractYamlFrontmatter,
  mimeForImagePath,
  normalizeMarkdownDocument,
  resolveRelativeWorkspacePath,
} from './markdownDocHelper';

const SOURCE_LINE_HEIGHT = 20;
const SOURCE_INITIAL_WINDOW = 44;
const SOURCE_OVERSCAN = 8;
const SOURCE_VIRTUALIZE_THRESHOLD = 100;

export interface InspectorFileData {
  content: string;
  total_lines: number;
  truncated: boolean;
}

export interface FileViewerPaneProps {
  filePath: string;
  title: string;
  fileData: InspectorFileData | undefined;
  fileError: string | undefined;
  loading: boolean;
  copiedFile: string | null;
  setCopiedFile: Dispatch<SetStateAction<string | null>>;
  isMarkdown?: boolean;
  headerExtra?: ReactNode;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenWorkspaceFile?: (relPath: string) => void;
}

function indexLineOffsets(content: string): number[] {
  const starts: number[] = [0];
  let idx = content.indexOf('\n');
  while (idx !== -1) {
    starts.push(idx + 1);
    idx = content.indexOf('\n', idx + 1);
  }
  return starts;
}

function sliceLineAt(content: string, starts: number[], lineIdx: number): string {
  const start = starts[lineIdx];
  const rawEnd = lineIdx + 1 < starts.length ? starts[lineIdx + 1] - 1 : content.length;
  const end = rawEnd > start && content.charCodeAt(rawEnd - 1) === 13 ? rawEnd - 1 : rawEnd;
  return content.slice(start, end);
}

/** Render a workspace file or Markdown preview with virtualized source lines. */
export const FileViewerPane = memo(function FileViewerPane({
  filePath,
  title,
  fileData,
  fileError,
  loading,
  copiedFile,
  setCopiedFile,
  isMarkdown = false,
  headerExtra,
  client,
  threadId,
  onOpenWorkspaceFile,
}: FileViewerPaneProps) {
  const { t } = useI18n();
  const { dirPrefix, fileName } = splitSmartPath(filePath);
  const markdownDoc = isMarkdown || /\.(md|mdx|markdown)$/i.test(filePath);
  const [viewMode, setViewMode] = useState<'preview' | 'source'>(() =>
    markdownDoc ? 'preview' : 'source',
  );
  const [isDark, setIsDark] = useState(() =>
    typeof document !== 'undefined' && document.documentElement.classList.contains('dark'),
  );
  const [resolvedImages, setResolvedImages] = useState<Record<string, string>>({});
  const resolvedImagesRef = useRef<Record<string, string>>({});
  const sourceScrollRef = useRef<HTMLDivElement>(null);
  const previewScrollRef = useRef<HTMLDivElement>(null);
  const activeScrollerRef = viewMode === 'preview' && markdownDoc ? previewScrollRef : sourceScrollRef;
  const [previewLandmarks, setPreviewLandmarks] = useState<ScrollLandmark[]>([]);
  const [activePreviewLandmarkId, setActivePreviewLandmarkId] = useState<string | null>(null);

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
    scrollerRef: activeScrollerRef,
    tagLabels: searchTagLabels,
    refreshDeps: [filePath, viewMode, fileData?.content],
  });

  useEffect(() => {
    if (!(markdownDoc && viewMode === 'preview' && fileData)) {
      setPreviewLandmarks([]);
      setActivePreviewLandmarkId(null);
      return;
    }
    const raf = window.requestAnimationFrame(() => {
      const next = buildHeadingLandmarks(previewScrollRef.current);
      setPreviewLandmarks(next);
      setActivePreviewLandmarkId(resolveActiveLandmarkId(next, previewScrollRef.current));
    });
    return () => window.cancelAnimationFrame(raf);
  }, [markdownDoc, viewMode, fileData]);

  useEffect(() => {
    setViewMode(markdownDoc ? 'preview' : 'source');
  }, [filePath, markdownDoc]);

  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return undefined;
    const root = document.documentElement;
    const sync = () => setIsDark(root.classList.contains('dark'));
    sync();
    const obs = new MutationObserver(sync);
    obs.observe(root, { attributes: true, attributeFilter: ['class'] });
    return () => obs.disconnect();
  }, []);

  const { frontmatter, normalizedMd } = useMemo(() => {
    if (!markdownDoc || !fileData) return { frontmatter: [], normalizedMd: '' };
    const { entries, body } = extractYamlFrontmatter(fileData.content);
    return { frontmatter: entries, normalizedMd: normalizeMarkdownDocument(body, isDark) };
  }, [fileData, isDark, markdownDoc]);

  useEffect(() => {
    if (!markdownDoc || viewMode !== 'preview' || !normalizedMd || !client || !threadId) {
      return undefined;
    }
    const relPaths = extractRelativeImagePaths(normalizedMd);
    if (relPaths.length === 0) return undefined;
    let alive = true;
    for (const relSrc of relPaths.slice(0, 16)) {
      const resolvedPath = resolveRelativeWorkspacePath(filePath, relSrc);
      const mime = resolvedPath ? mimeForImagePath(resolvedPath) : null;
      if (!resolvedPath || !mime) continue;
      const cacheKey = `${threadId}:${filePath}:${relSrc}`;
      if (resolvedImagesRef.current[cacheKey]) continue;
      void client
        .call('fs.read', {
          thread_id: threadId,
          path: resolvedPath,
          encoding: 'binary',
          max_bytes: 2_000_000,
        })
        .then((res) => {
          if (!alive || !res?.content) return;
          const dataUri = `data:${mime};base64,${res.content}`;
          resolvedImagesRef.current[cacheKey] = dataUri;
          setResolvedImages((prev) =>
            prev[cacheKey] === dataUri ? prev : { ...prev, [cacheKey]: dataUri },
          );
        })
        .catch(() => {
          /* keep fallback badge if local asset cannot be read */
        });
    }
    return () => {
      alive = false;
    };
  }, [client, filePath, markdownDoc, normalizedMd, threadId, viewMode]);

  const previewMd = useMemo(() => {
    if (!normalizedMd) return '';
    if (!threadId) return normalizedMd;
    return normalizedMd.replace(
      /(!\[[^\]]*\]\()([^)\s]+)((?:\s+"[^"]*")?\))/g,
      (full, pre: string, src: string, post: string) => {
        const cacheKey = `${threadId}:${filePath}:${src}`;
        const dataUri = resolvedImages[cacheKey];
        return dataUri ? `${pre}${dataUri}${post}` : full;
      },
    );
  }, [filePath, normalizedMd, resolvedImages, threadId]);

  const showSource = Boolean(fileData && (viewMode === 'source' || !markdownDoc));
  const lineStarts = useMemo(
    () => (showSource && fileData ? indexLineOffsets(fileData.content) : []),
    [fileData, showSource],
  );
  const totalLines = lineStarts.length;
  const shouldVirtualize = totalLines > SOURCE_VIRTUALIZE_THRESHOLD;

  const [windowRange, setWindowRange] = useState<{ start: number; end: number }>({
    start: 0,
    end: SOURCE_INITIAL_WINDOW,
  });

  const updateWindow = useCallback(() => {
    if (!shouldVirtualize) {
      setWindowRange({ start: 0, end: totalLines });
      return;
    }
    const scroller = sourceScrollRef.current;
    const viewHeight = scroller?.clientHeight ?? 0;
    const scrollTop = scroller?.scrollTop ?? 0;
    if (viewHeight <= 0) {
      setWindowRange({ start: 0, end: Math.min(totalLines, SOURCE_INITIAL_WINDOW) });
      return;
    }
    const visible = Math.ceil(viewHeight / SOURCE_LINE_HEIGHT);
    const start = Math.max(0, Math.floor(scrollTop / SOURCE_LINE_HEIGHT) - SOURCE_OVERSCAN);
    const end = Math.min(totalLines, start + visible + SOURCE_OVERSCAN * 2);
    setWindowRange((prev) => (prev.start === start && prev.end === end ? prev : { start, end }));
  }, [shouldVirtualize, totalLines]);

  useEffect(() => {
    updateWindow();
    const scroller = sourceScrollRef.current;
    if (!showSource || !shouldVirtualize || !scroller) return undefined;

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
  }, [shouldVirtualize, showSource, updateWindow]);

  const isCopied = copiedFile === filePath;
  const startIdx = shouldVirtualize ? Math.min(windowRange.start, totalLines) : 0;
  const endIdx = shouldVirtualize
    ? Math.min(Math.max(windowRange.end, startIdx), totalLines)
    : totalLines;
  const topPad = shouldVirtualize ? startIdx * SOURCE_LINE_HEIGHT : 0;
  const bottomPad = shouldVirtualize ? Math.max(0, (totalLines - endIdx) * SOURCE_LINE_HEIGHT) : 0;

  const visibleLines: ReactNode[] = [];
  if (showSource && fileData) {
    for (let i = startIdx; i < endIdx; i++) {
      const line = sliceLineAt(fileData.content, lineStarts, i);
      visibleLines.push(
        <div
          key={i}
          className="grid grid-cols-[46px_1fr] px-gutter-xs hover:bg-surface-container-low"
        >
          <span className="select-none pr-2 text-right tabular-nums text-on-surface-variant/70">
            {i + 1}
          </span>
          <span className="whitespace-pre text-on-surface selectable">{line || ' '}</span>
        </div>,
      );
    }
  }

  return (
    <div
      role="tabpanel"
      aria-label={title}
      className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-surface-container-lowest"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-container-low px-gutter-md py-2">
        <OverflowTooltip
          text={filePath}
          display={
            dirPrefix ? (
              <span className="flex min-w-0 items-baseline">
                <span className="min-w-0 truncate text-on-surface-variant">{dirPrefix}</span>
                <span className="shrink-0">{fileName}</span>
              </span>
            ) : (
              fileName
            )
          }
          className="min-w-[96px] flex-1 font-code text-code-sm text-on-surface"
        />
        <div className="flex flex-wrap items-center gap-1">
          {markdownDoc && fileData && (
            <Segmented
              size="sm"
              mode="tabs"
              label={t('workbench.preview')}
              value={viewMode}
              onChange={setViewMode}
              options={[
                { value: 'preview', label: t('workbench.preview') },
                { value: 'source', label: t('workbench.source') },
              ]}
            />
          )}
          {fileData && (
            <IconButton
              icon={isCopied ? 'check' : 'content_copy'}
              size={15}
              label={isCopied ? t('workbench.copied') : t('workbench.copy')}
              tooltipSide="bottom"
              className="h-7 w-7"
              onClick={() => {
                void navigator.clipboard?.writeText(fileData.content);
                setCopiedFile(filePath);
                setTimeout(() => setCopiedFile(null), 1200);
              }}
            />
          )}
          {headerExtra}
        </div>
      </div>

      {fileError && (
        <p className="p-gutter-md font-body text-body-sm text-error">
          fs.read: {fileError}
        </p>
      )}
      <DelayedSkeleton loading={loading && !fileData} rows={10} variant="code" />
      {fileData && (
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
          {viewMode === 'preview' && markdownDoc && (
            <ScrollArea
              axis="y"
              noEndClearance
              viewportRef={previewScrollRef}
              landmarks={previewLandmarks}
              activeLandmarkId={activePreviewLandmarkId}
              searchMatches={findSearch.matches}
              activeMatchIndex={findSearch.activeIndex}
              onSelectMatch={(idx) => findSearch.setActiveIndex(idx)}
              onScroll={() => {
                const next = resolveActiveLandmarkId(previewLandmarks, previewScrollRef.current);
                setActivePreviewLandmarkId((prev) => (prev === next ? prev : next));
              }}
              className="flex min-h-0 flex-1 flex-col"
              viewportClassName="min-h-0 flex-1 px-5 py-4"
            >
              {frontmatter.length > 0 && (
                <dl className="mb-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 border-b border-hairline pb-3 font-body text-body-sm">
                  {frontmatter.map((item) => (
                    <div key={item.key} className="contents">
                      <dt className="font-code text-code-sm text-on-surface-variant">{item.key}</dt>
                      <dd className="min-w-0 break-words text-on-surface">{item.value}</dd>
                    </div>
                  ))}
                </dl>
              )}
              <AssistantMessage
                text={previewMd}
                streaming={false}
                showActions={false}
                onOpenLocalLink={
                  onOpenWorkspaceFile
                    ? (href) => {
                        const resolved = resolveRelativeWorkspacePath(filePath, href);
                        if (resolved) onOpenWorkspaceFile(resolved);
                      }
                    : undefined
                }
              />
            </ScrollArea>
          )}
          {showSource && (
            <>
              <div className="border-b border-hairline px-gutter-md py-1 font-label text-label-sm text-on-surface-variant tabular-nums">
                {fileData.total_lines} lines
                {fileData.truncated ? ' · truncated' : ''}
              </div>
              <ScrollArea
                axis="both"
                noEndClearance
                viewportRef={sourceScrollRef}
                searchMatches={findSearch.matches}
                activeMatchIndex={findSearch.activeIndex}
                onSelectMatch={(idx) => findSearch.setActiveIndex(idx)}
                className="flex min-h-0 flex-1 flex-col"
                viewportClassName="min-h-0 flex-1 py-gutter-xs font-code text-code-sm"
              >
                {topPad > 0 && <div style={{ height: topPad }} aria-hidden="true" />}
                {visibleLines}
                {bottomPad > 0 && <div style={{ height: bottomPad }} aria-hidden="true" />}
              </ScrollArea>
            </>
          )}
        </div>
      )}
    </div>
  );
});
