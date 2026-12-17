/**
 * Virtualized unified diff line & hunk body components.
 *
 * Renders only viewport-visible diff rows + overscan against the enclosing
 * scroll container and computes bounded inline word-diffs lazily for visible
 * paired rows only.
 */
import {
  Fragment,
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { Icon, cx } from '../ui';
import { groupDiffHunks, type DiffRow, type DiffSegment } from './diffParser';
import { computeWordDiff } from './wordDiff';

const DIFF_ROW_HEIGHT = 24;
const DIFF_COMPACT_ROW_HEIGHT = 20;
const INITIAL_WINDOW = 14;
const OVERSCAN = 1;
const VIRTUALIZE_THRESHOLD = 32;

const visibleWordSegCache = new WeakMap<DiffRow, DiffSegment[]>();

function computeVisibleSegments(slice: DisplayEntry[]): void {
  let i = 0;
  while (i < slice.length) {
    const cur = slice[i];
    if (cur.kind !== 'row' || cur.row.kind !== 'del') {
      i++;
      continue;
    }
    const next = i + 1 < slice.length ? slice[i + 1] : null;
    if (next && next.kind === 'row' && next.row.kind === 'add') {
      const d = cur.row;
      const a = next.row;
      if (!d.segments && !a.segments && !visibleWordSegCache.has(d) && !visibleWordSegCache.has(a)) {
        if (d.text.length <= 400 && a.text.length <= 400) {
          const { oldSegs, newSegs } = computeWordDiff(d.text.slice(1), a.text.slice(1));
          visibleWordSegCache.set(d, oldSegs);
          visibleWordSegCache.set(a, newSegs);
        }
      }
      i += 2;
      continue;
    }
    i++;
  }
}

type DisplayEntry =
  | { kind: 'row'; key: string; row: DiffRow }
  | {
      kind: 'gap';
      key: string;
      count: number;
      heading?: string;
      canExpand: boolean;
    };

/** Render a single unified diff line (addition, deletion, context, or hunk header). */
export const DiffLineRow = memo(function DiffLineRow({
  row,
  compact = false,
}: {
  row: DiffRow;
  compact?: boolean;
}) {
  if (row.kind === 'hunk') {
    return (
      <div className="bg-surface-container-low px-inset-sm py-inset-micro text-[11px] text-on-surface-variant border-y border-hairline/60">
        {row.text}
      </div>
    );
  }

  const tone =
    row.kind === 'add' ? 'text-diff-add' : row.kind === 'del' ? 'text-diff-del' : 'text-on-surface';
  const segs = row.segments ?? visibleWordSegCache.get(row);
  const oldLabel = row.oldNo !== undefined ? String(row.oldNo) : '';
  const newLabel = row.newNo !== undefined ? String(row.newNo) : '';
  const gutterText = `${oldLabel.padStart(4)}  ${newLabel.padStart(4)}`;
  const sign = row.kind === 'add' ? '+' : row.kind === 'del' ? '-' : ' ';
  const bodyText =
    row.kind === 'add' && row.text.startsWith('+')
      ? row.text.slice(1)
      : row.kind === 'del' && row.text.startsWith('-')
        ? row.text.slice(1)
        : row.kind === 'ctx' && row.text.startsWith(' ')
          ? row.text.slice(1)
          : row.text;

  return (
    <div
      className={cx(
        'grid grid-cols-[76px_20px_1fr] border-l-2 px-inset-xs',
        compact ? 'py-0 leading-5' : 'leading-[1.55]',
        row.kind === 'add'
          ? 'border-diff-add/70 bg-diff-add-bg'
          : row.kind === 'del'
            ? 'border-diff-del/70 bg-diff-del-bg'
            : 'border-transparent',
      )}
    >
      <span className="select-none pr-2 text-right text-[11px] tabular-nums text-on-surface-variant/70 whitespace-pre">
        {gutterText}
      </span>
      <span className={cx('select-none text-center opacity-75', tone)}>{sign}</span>
      <span className={cx('whitespace-pre pl-1 selectable', tone)}>
        {segs ? (
          segs.map((s, i) =>
            s.changed ? (
              <span key={i} className={row.kind === 'add' ? 'bg-diff-add-hl' : 'bg-diff-del-hl'}>
                {s.text}
              </span>
            ) : (
              s.text
            ),
          )
        ) : (
          bodyText
        )}
      </span>
    </div>
  );
});

function GapExpandRow({
  count,
  heading,
  canExpand,
  onExpand,
}: {
  count: number;
  heading?: string;
  canExpand: boolean;
  onExpand: () => void;
}) {
  const { t } = useI18n();
  const label = canExpand
    ? t('diff.expandLines', { count })
    : t('diff.hiddenLines', { count });

  if (!canExpand) {
    return (
      <div className="flex items-center gap-2 border-y first:border-t-0 border-hairline/60 bg-surface-container-low/70 px-3 py-1 font-label text-[11px] text-on-surface-variant select-none">
        <Icon name="unfold_more" size={13} className="shrink-0 opacity-60" />
        <span>{label}</span>
        {heading && (
          <span className="truncate font-code text-[11px] text-on-surface-variant/75">{heading}</span>
        )}
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={onExpand}
      className="flex w-full items-center gap-2 border-y first:border-t-0 border-hairline/60 bg-surface-container-low/75 px-3 py-1 text-left font-label text-[11px] text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface select-none"
    >
      <Icon name="unfold_more" size={13} className="shrink-0" />
      <span>{label}</span>
      {heading && (
        <span className="truncate font-code text-[11px] text-on-surface-variant/75">{heading}</span>
      )}
    </button>
  );
}

function findScrollParent(el: HTMLElement | null): HTMLElement | null {
  let cur = el?.parentElement ?? null;
  while (cur) {
    const cls = cur.className ?? '';
    if (
      typeof cls === 'string' &&
      (cls.includes('overflow-auto') || cls.includes('overflow-y-auto'))
    ) {
      return cur;
    }
    const style = typeof getComputedStyle === 'function' ? getComputedStyle(cur) : null;
    if (style && (style.overflowY === 'auto' || style.overflowY === 'scroll')) {
      return cur;
    }
    cur = cur.parentElement;
  }
  return null;
}

/**
 * Render diff hunks with expandable hidden context gaps and automatic
 * viewport virtualization for large diffs.
 */
export const ExpandableDiffBody = memo(function ExpandableDiffBody({
  rows,
  filePath,
  client,
  threadId,
  expandAll = false,
  compact = false,
  scrollContainerRef,
}: {
  rows: DiffRow[];
  filePath?: string;
  client?: TobiRpcClient;
  threadId?: string;
  expandAll?: boolean;
  compact?: boolean;
  scrollContainerRef?: RefObject<HTMLDivElement | null>;
}) {
  const [fileLines, setFileLines] = useState<string[] | null>(null);
  const [expandedGaps, setExpandedGaps] = useState<Record<string, boolean>>({});
  const anchorRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setExpandedGaps({});
  }, [filePath, rows, expandAll]);

  useEffect(() => {
    setFileLines(null);
    if (!client || !threadId || !filePath) return undefined;
    let alive = true;
    void client
      .call('fs.read', { thread_id: threadId, path: filePath, max_bytes: 1_500_000 })
      .then((res) => {
        if (!alive || typeof res?.content !== 'string') return;
        const normalized = res.content.replace(/\r\n/g, '\n').replace(/\n$/, '');
        setFileLines(normalized.split('\n'));
      })
      .catch(() => {
        if (alive) setFileLines(null);
      });
    return () => {
      alive = false;
    };
  }, [client, filePath, threadId]);

  const hunks = useMemo(() => groupDiffHunks(rows), [rows]);

  const entries = useMemo<DisplayEntry[]>(() => {
    if (hunks.length === 0) return [];
    const out: DisplayEntry[] = [];
    const canUseLines = Boolean(fileLines && fileLines.length > 0);

    const pushContextSlice = (
      gapKey: string,
      startNew: number,
      endNew: number,
      oldOffset: number,
    ) => {
      if (!fileLines) return;
      const clampedStart = Math.max(1, startNew);
      const clampedEnd = Math.min(fileLines.length, endNew);
      for (let n = clampedStart; n <= clampedEnd; n++) {
        const line = fileLines[n - 1] ?? '';
        out.push({
          kind: 'row',
          key: `${gapKey}:line:${n}`,
          row: {
            kind: 'ctx',
            text: line ? ` ${line}` : ' ',
            oldNo: n + oldOffset,
            newNo: n,
          },
        });
      }
    };

    const first = hunks[0];
    if (first.newStart > 1) {
      const gapKey = 'gap:lead';
      const count = first.newStart - 1;
      if ((expandAll || expandedGaps[gapKey]) && canUseLines) {
        pushContextSlice(gapKey, 1, first.newStart - 1, 0);
      } else {
        out.push({
          kind: 'gap',
          key: gapKey,
          count,
          heading: first.heading,
          canExpand: canUseLines,
        });
      }
    }

    for (let idx = 0; idx < hunks.length; idx++) {
      const hunk = hunks[idx];
      for (let rIdx = 0; rIdx < hunk.rows.length; rIdx++) {
        out.push({
          kind: 'row',
          key: `${hunk.key}:r:${rIdx}`,
          row: hunk.rows[rIdx],
        });
      }

      const next = hunks[idx + 1];
      if (next) {
        const gapStart = hunk.newEnd + 1;
        const gapEnd = next.newStart - 1;
        const count = gapEnd - gapStart + 1;
        if (count > 0) {
          const gapKey = `gap:mid:${idx}`;
          const oldOffset = hunk.oldEnd - hunk.newEnd;
          if ((expandAll || expandedGaps[gapKey]) && canUseLines) {
            pushContextSlice(gapKey, gapStart, gapEnd, oldOffset);
          } else {
            out.push({
              kind: 'gap',
              key: gapKey,
              count,
              heading: next.heading,
              canExpand: canUseLines,
            });
          }
        }
      }
    }

    const last = hunks[hunks.length - 1];
    if (fileLines && fileLines.length > last.newEnd) {
      const gapKey = 'gap:trail';
      const count = fileLines.length - last.newEnd;
      const oldOffset = last.oldEnd - last.newEnd;
      if (expandAll || expandedGaps[gapKey]) {
        pushContextSlice(gapKey, last.newEnd + 1, fileLines.length, oldOffset);
      } else {
        out.push({
          kind: 'gap',
          key: gapKey,
          count,
          canExpand: canUseLines,
        });
      }
    }

    return out;
  }, [expandAll, expandedGaps, fileLines, hunks]);

  const rowHeight = compact ? DIFF_COMPACT_ROW_HEIGHT : DIFF_ROW_HEIGHT;
  const shouldVirtualize = entries.length > VIRTUALIZE_THRESHOLD;

  const [windowRange, setWindowRange] = useState<{ start: number; end: number }>(() => ({
    start: 0,
    end: Math.min(entries.length, INITIAL_WINDOW),
  }));

  const updateWindow = useCallback(() => {
    const total = entries.length;
    if (!shouldVirtualize) {
      setWindowRange({ start: 0, end: total });
      return;
    }
    const scroller = scrollContainerRef?.current ?? findScrollParent(anchorRef.current);
    const viewHeight = scroller?.clientHeight ?? 0;
    const scrollTop = scroller?.scrollTop ?? 0;
    if (viewHeight <= 0) {
      setWindowRange((prev) =>
        prev.start === 0 && prev.end === Math.min(total, INITIAL_WINDOW)
          ? prev
          : { start: 0, end: Math.min(total, INITIAL_WINDOW) },
      );
      return;
    }
    const visibleCount = Math.ceil(viewHeight / rowHeight);
    const start = Math.max(0, Math.floor(scrollTop / rowHeight) - OVERSCAN);
    const end = Math.min(total, start + visibleCount + OVERSCAN * 2);
    setWindowRange((prev) => (prev.start === start && prev.end === end ? prev : { start, end }));
  }, [entries.length, rowHeight, scrollContainerRef, shouldVirtualize]);

  useEffect(() => {
    updateWindow();
    if (!shouldVirtualize) return undefined;
    const scroller = scrollContainerRef?.current ?? findScrollParent(anchorRef.current);
    if (!scroller) return undefined;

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
  }, [scrollContainerRef, shouldVirtualize, updateWindow]);

  if (entries.length === 0) return null;

  const startIdx = shouldVirtualize ? Math.min(windowRange.start, entries.length) : 0;
  const endIdx = shouldVirtualize
    ? Math.min(Math.max(windowRange.end, startIdx), entries.length)
    : entries.length;
  const topPad = shouldVirtualize ? startIdx * rowHeight : 0;
  const bottomPad = shouldVirtualize ? Math.max(0, (entries.length - endIdx) * rowHeight) : 0;
  const slice = entries.slice(startIdx, endIdx);
  computeVisibleSegments(slice);

  return (
    <Fragment>
      {!scrollContainerRef && <div ref={anchorRef} className="hidden" aria-hidden="true" />}
      {topPad > 0 && <div style={{ height: topPad }} aria-hidden="true" />}
      {slice.map((entry) =>
        entry.kind === 'gap' ? (
          <GapExpandRow
            key={entry.key}
            count={entry.count}
            heading={entry.heading}
            canExpand={entry.canExpand}
            onExpand={() => setExpandedGaps((prev) => ({ ...prev, [entry.key]: true }))}
          />
        ) : (
          <DiffLineRow key={entry.key} row={entry.row} compact={compact} />
        ),
      )}
      {bottomPad > 0 && <div style={{ height: bottomPad }} aria-hidden="true" />}
    </Fragment>
  );
});
