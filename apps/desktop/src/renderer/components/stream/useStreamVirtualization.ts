/**
 * Viewport virtualization hook for `StreamView`.
 *
 * Computes prefix-sum block offsets from cached measured heights (falling back
 * to deterministic per-kind estimates), windows rendered blocks to the visible
 * viewport + overscan buffer (with a bounded default cap in SSR/headless or
 * pre-layout mounts), handles `highlightedBlockId` anchor jumps, and publishes
 * virtual scroll snapshots for `ConversationTimeline`.
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react';
import { setVirtualScrollSnapshot, type DisplayBlock } from './shareImage';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const VIRTUAL_THRESHOLD = 28;
const PRE_LAYOUT_CAP = 6;
const DEFAULT_VIEWPORT_CAP = 10;
const OVERSCAN_PX = 240;
const BLOCK_GAP_PX = 16; // Tailwind `gap-4`

// ---------------------------------------------------------------------------
// Height Estimation & Binary Search Helpers
// ---------------------------------------------------------------------------

function estimateBlockHeight(b: DisplayBlock): number {
  switch (b.kind) {
    case 'prompt': {
      const lines = Math.max(1, Math.ceil((b.text.length + 1) / 68));
      return 100 + Math.min(220, lines * 24);
    }
    case 'work_log':
      return 92;
    case 'tools':
      return 56;
    case 'assistant': {
      const lines = Math.max(1, Math.ceil((b.text.length + 1) / 76));
      return 94 + Math.min(640, lines * 24);
    }
    case 'row':
      return 68;
    case 'turn_files_summary':
      return 48 + b.files.length * 36;
  }
}

interface ViewportSnapshot {
  scrollTop: number;
  height: number;
  atBottom: boolean;
}

function readViewport(sc: HTMLElement): ViewportSnapshot {
  const scrollTop = sc.scrollTop;
  const height = sc.clientHeight;
  const atBottom =
    scrollTop > 0 && height > 0 && scrollTop + height >= sc.scrollHeight - 72;
  return { scrollTop, height, atBottom };
}
function lowerBound(arr: number[], target: number): number {
  let lo = 0;
  let hi = arr.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (arr[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function computeVisibleRange(
  viewport: ViewportSnapshot | null,
  total: number,
  offsets: number[],
  highlightIdx: number,
  running: boolean,
  totalHeight: number,
): { startIdx: number; endIdx: number } {
  if (!viewport || viewport.height <= 0 || (viewport.atBottom && highlightIdx < 0)) {
    if (highlightIdx >= 0) {
      const s = Math.max(0, highlightIdx - Math.floor(DEFAULT_VIEWPORT_CAP / 2));
      const e = Math.min(total, s + DEFAULT_VIEWPORT_CAP);
      return { startIdx: s, endIdx: e };
    }
    // Bounded bottom-anchored window: tight pre-layout mount before ResizeObserver/layout syncs.
    const cap = viewport?.atBottom ? DEFAULT_VIEWPORT_CAP : PRE_LAYOUT_CAP;
    const s = Math.max(0, total - cap);
    return { startIdx: s, endIdx: total };
  }

  const viewTop = Math.max(0, viewport.scrollTop - OVERSCAN_PX);
  const viewBottom = viewport.scrollTop + viewport.height + OVERSCAN_PX;

  let s = Math.max(0, lowerBound(offsets, viewTop) - 1);
  let e = Math.min(total, lowerBound(offsets, viewBottom) + 1);

  // Guarantee bounded mount even if a burst of tiny items appears.
  if (e - s > 48) {
    e = s + 48;
  }

  if (highlightIdx >= 0 && (highlightIdx < s || highlightIdx >= e)) {
    s = Math.max(0, highlightIdx - 6);
    e = Math.min(total, highlightIdx + 12);
  }

  // Always include active tail block while running so streaming keeps smoothly mounted.
  if (running && viewport.scrollTop + viewport.height >= totalHeight - OVERSCAN_PX * 2) {
    e = total;
    s = Math.max(s, total - 40);
  }

  return { startIdx: s, endIdx: e };
}

function findScrollAncestor(el: HTMLElement | null): HTMLElement | null {
  let cur = el?.parentElement ?? null;
  while (cur) {
    if (
      cur.classList.contains('overflow-y-auto') ||
      cur.classList.contains('overflow-auto')
    ) {
      return cur;
    }
    if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
      const oy = window.getComputedStyle(cur).overflowY;
      if (oy === 'auto' || oy === 'scroll') return cur;
    }
    cur = cur.parentElement;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export interface StreamVirtualizationResult {
  virtualized: boolean;
  startIdx: number;
  endIdx: number;
  paddingTop: number;
  paddingBottom: number;
  visibleBlocks: DisplayBlock[];
  getEstimatedHeight: (b: DisplayBlock) => number;
  registerBlockEl: (blockId: string, el: HTMLDivElement | null) => void;
}

/**
 * Computes the virtualized window of `displayBlocks` for `StreamView`.
 */
export function useStreamVirtualization({
  displayBlocks,
  containerRef,
  scrollerRef,
  threadId,
  running,
  highlightedBlockId,
}: {
  displayBlocks: DisplayBlock[];
  containerRef: RefObject<HTMLDivElement | null>;
  scrollerRef?: RefObject<HTMLDivElement | null>;
  threadId: string;
  running: boolean;
  highlightedBlockId?: string | null;
}): StreamVirtualizationResult {
  const total = displayBlocks.length;
  const virtualized = total > VIRTUAL_THRESHOLD;

  const measuredHeightsRef = useRef<Map<string, number>>(new Map());
  const blockNodesRef = useRef<Map<string, HTMLDivElement>>(new Map());
  const nodeToIdRef = useRef<WeakMap<Element, string>>(new WeakMap());
  const activeScrollerRef = useRef<HTMLElement | null>(null);
  const prevThreadIdRef = useRef(threadId);
  const lastJumpedHighlightRef = useRef<string | null>(null);
  const [measureVersion, setMeasureVersion] = useState(0);
  const [viewport, setViewport] = useState<ViewportSnapshot | null>(() => {
    const sc = scrollerRef?.current;
    return sc ? readViewport(sc) : null;
  });

  // Clear measured height cache only when switching to a different thread.
  useEffect(() => {
    if (prevThreadIdRef.current === threadId) return;
    prevThreadIdRef.current = threadId;
    lastJumpedHighlightRef.current = null;
    measuredHeightsRef.current.clear();
    const sc = scrollerRef?.current ?? activeScrollerRef.current;
    setViewport(sc ? readViewport(sc) : null);
  }, [threadId, scrollerRef]);

  const { offsets, blockIds, totalHeight } = useMemo(() => {
    if (!virtualized) {
      return { offsets: [] as number[], blockIds: [] as string[], totalHeight: 0 };
    }
    const offs = new Array<number>(total);
    const ids = new Array<string>(total);
    const cache = measuredHeightsRef.current;
    let y = 0;
    for (let i = 0; i < total; i += 1) {
      const b = displayBlocks[i];
      offs[i] = y;
      ids[i] = b.id;
      const h = cache.get(b.id) ?? estimateBlockHeight(b);
      y += h + (i + 1 < total ? BLOCK_GAP_PX : 0);
    }
    return { offsets: offs, blockIds: ids, totalHeight: y };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [displayBlocks, total, virtualized, measureVersion]);

  // Publish offsets for ConversationTimeline's O(log N) scroll-spy.
  useEffect(() => {
    if (!virtualized) return;
    const scroller = scrollerRef?.current ?? findScrollAncestor(containerRef.current);
    if (scroller) {
      setVirtualScrollSnapshot(scroller, { offsets, blockIds });
    }
  }, [virtualized, offsets, blockIds, scrollerRef, containerRef]);

  // Highlighted anchor index + range computation (shared with scroll rAF no-op check below).
  const highlightIdx = useMemo(() => {
    if (!highlightedBlockId || !virtualized) return -1;
    return displayBlocks.findIndex((b) => b.id === highlightedBlockId);
  }, [highlightedBlockId, displayBlocks, virtualized]);

  const { startIdx, endIdx } = useMemo(() => {
    if (!virtualized) return { startIdx: 0, endIdx: total };
    return computeVisibleRange(viewport, total, offsets, highlightIdx, running, totalHeight);
  }, [virtualized, total, viewport, offsets, highlightIdx, running, totalHeight]);

  const rangeParamsRef = useRef({ total, offsets, highlightIdx, running, totalHeight });
  rangeParamsRef.current = { total, offsets, highlightIdx, running, totalHeight };
  const visibleRangeRef = useRef({ startIdx, endIdx });
  visibleRangeRef.current = { startIdx, endIdx };

  // Observe scroller scroll position and viewport height (sync before paint to avoid double-window mount).
  useLayoutEffect(() => {
    if (!virtualized) return undefined;
    const scroller = scrollerRef?.current ?? findScrollAncestor(containerRef.current);
    activeScrollerRef.current = scroller;
    if (!scroller) return undefined;

    let rafId: number | null = null;
    const syncViewport = () => {
      rafId = null;
      const next = readViewport(scroller);
      setViewport((prev) => {
        if (!prev) return next;
        if (
          prev.scrollTop === next.scrollTop &&
          prev.height === next.height &&
          prev.atBottom === next.atBottom
        ) {
          return prev;
        }
        const rp = rangeParamsRef.current;
        if (rp.offsets.length === rp.total) {
          const curRange = visibleRangeRef.current;
          const nextRange = computeVisibleRange(
            next,
            rp.total,
            rp.offsets,
            rp.highlightIdx,
            rp.running,
            rp.totalHeight,
          );
          if (
            prev.height === next.height &&
            prev.atBottom === next.atBottom &&
            nextRange.startIdx === curRange.startIdx &&
            nextRange.endIdx === curRange.endIdx
          ) {
            return prev;
          }
        }
        return next;
      });
    };

    syncViewport();

    const onScroll = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(syncViewport);
    };
    scroller.addEventListener('scroll', onScroll, { passive: true });

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => syncViewport());
      ro.observe(scroller);
    }

    return () => {
      scroller.removeEventListener('scroll', onScroll);
      ro?.disconnect();
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, [virtualized, scrollerRef, containerRef, threadId]);

  // Measure mounted virtualized block heights via a single shared ResizeObserver.
  const itemResizeObserverRef = useRef<ResizeObserver | null>(null);
  useEffect(() => {
    if (!virtualized || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver((entries) => {
      let changed = false;
      for (const entry of entries) {
        const id = nodeToIdRef.current.get(entry.target);
        if (!id) continue;
        const h = entry.contentRect?.height || (entry.target as HTMLElement).offsetHeight;
        if (h > 0) {
          const prev = measuredHeightsRef.current.get(id);
          if (prev === undefined || Math.abs(prev - h) >= 2) {
            measuredHeightsRef.current.set(id, h);
            changed = true;
          }
        }
      }
      if (changed) setMeasureVersion((v) => v + 1);
    });
    itemResizeObserverRef.current = ro;
    for (const [, el] of blockNodesRef.current) {
      ro.observe(el);
    }
    return () => {
      ro.disconnect();
      itemResizeObserverRef.current = null;
    };
  }, [virtualized, threadId]);

  const registerBlockEl = useCallback((blockId: string, el: HTMLDivElement | null) => {
    const prev = blockNodesRef.current.get(blockId);
    if (prev === el) return;
    if (prev && itemResizeObserverRef.current) {
      itemResizeObserverRef.current.unobserve(prev);
    }
    if (el) {
      blockNodesRef.current.set(blockId, el);
      nodeToIdRef.current.set(el, blockId);
      itemResizeObserverRef.current?.observe(el);
      const h = el.offsetHeight;
      if (h > 0 && measuredHeightsRef.current.get(blockId) === undefined) {
        measuredHeightsRef.current.set(blockId, h);
      }
    } else {
      blockNodesRef.current.delete(blockId);
    }
  }, []);

  useLayoutEffect(() => {
    if (!highlightedBlockId) {
      lastJumpedHighlightRef.current = null;
      return;
    }
    if (!virtualized || highlightIdx < 0) return;
    if (lastJumpedHighlightRef.current === highlightedBlockId) return;
    const scroller = activeScrollerRef.current ?? scrollerRef?.current ?? findScrollAncestor(containerRef.current);
    if (!scroller) return;
    lastJumpedHighlightRef.current = highlightedBlockId;
    const targetTop = Math.max(0, (offsets[highlightIdx] ?? 0) - 16);
    scroller.scrollTop = targetTop;
    setViewport({ scrollTop: targetTop, height: scroller.clientHeight || 800, atBottom: false });
  }, [virtualized, highlightedBlockId, highlightIdx, offsets, scrollerRef, containerRef]);

  const paddingTop = virtualized && startIdx > 0 ? offsets[startIdx] ?? 0 : 0;
  let paddingBottom = 0;
  if (virtualized && endIdx < total && endIdx > 0) {
    const lastVisible = displayBlocks[endIdx - 1];
    const lastH =
      measuredHeightsRef.current.get(lastVisible.id) ?? estimateBlockHeight(lastVisible);
    const endBottom = (offsets[endIdx - 1] ?? 0) + lastH;
    paddingBottom = Math.max(0, totalHeight - endBottom);
  }

  const visibleBlocks = useMemo(
    () => (virtualized ? displayBlocks.slice(startIdx, endIdx) : displayBlocks),
    [virtualized, displayBlocks, startIdx, endIdx],
  );

  const getEstimatedHeight = useCallback((b: DisplayBlock) => {
    return measuredHeightsRef.current.get(b.id) ?? estimateBlockHeight(b);
  }, []);

  return {
    virtualized,
    startIdx,
    endIdx,
    paddingTop,
    paddingBottom,
    visibleBlocks,
    getEstimatedHeight,
    registerBlockEl,
  };
}
