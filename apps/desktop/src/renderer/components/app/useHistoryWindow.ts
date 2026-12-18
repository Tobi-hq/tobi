/**
 * Turn-boundary-aligned progressive history windowing for `ThreadStreamPane`.
 *
 * Mounts only the latest `INITIAL_VISIBLE_TURNS` (or fallback tail rows when a
 * thread has many messages in a single turn) so long threads stay fast on open
 * and live streaming, and loads earlier turns on demand (manually or when
 * scrolling near the top) with zero scroll jump via pre-paint `scrollHeight`
 * delta anchoring.
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
  type RefObject,
} from 'react';
import type { StreamRow } from '../../state/stream';

const INITIAL_VISIBLE_TURNS = 20;
const LOAD_MORE_TURNS = 20;
const INITIAL_FALLBACK_ROWS = 200;
const AUTO_LOAD_TOP_PX = 360;
const AUTO_LOAD_COOLDOWN_MS = 120;

export interface UseHistoryWindowParams {
  rows: StreamRow[];
  threadId: string;
  scrollerRef: RefObject<HTMLDivElement | null>;
  nearBottomRef: MutableRefObject<boolean>;
}

export interface HistoryWindowResult {
  visibleRows: StreamRow[];
  windowStartRowIdx: number;
  hasEarlier: boolean;
  hiddenTurnCount: number;
  hiddenRowCount: number;
  nextBatchTurns: number;
  loadMore: () => void;
  loadAll: () => void;
  ensureRowVisible: (rowIdx: number) => void;
  maybeAutoLoadOnScroll: (el: HTMLDivElement) => void;
}

export function useHistoryWindow({
  rows,
  threadId,
  scrollerRef,
  nearBottomRef,
}: UseHistoryWindowParams): HistoryWindowResult {
  const [visibleTurns, setVisibleTurns] = useState(INITIAL_VISIBLE_TURNS);
  const [showAll, setShowAll] = useState(false);

  const anchorRef = useRef<{ prevScrollHeight: number; prevScrollTop: number } | null>(null);
  const prevScrollTopRef = useRef(0);
  const lastAutoLoadAtRef = useRef(0);

  useEffect(() => {
    setVisibleTurns(INITIAL_VISIBLE_TURNS);
    setShowAll(false);
    anchorRef.current = null;
    prevScrollTopRef.current = 0;
    lastAutoLoadAtRef.current = 0;
  }, [threadId]);

  const turnStarts = useMemo(() => {
    const starts: number[] = [];
    for (let i = 0; i < rows.length; i += 1) {
      if (rows[i].type === 'prompt') starts.push(i);
    }
    return starts;
  }, [rows]);

  const windowStartRowIdx = useMemo(() => {
    if (showAll) return 0;
    if (turnStarts.length > visibleTurns) {
      return turnStarts[turnStarts.length - visibleTurns];
    }
    // Never slice mid-turn when a thread has only 1 turn (even with 60+ tool calls),
    // which would hide the user's own prompt and falsely claim "1 earlier turn hidden".
    if (turnStarts.length === 0 && rows.length > INITIAL_FALLBACK_ROWS) {
      return Math.max(0, rows.length - INITIAL_FALLBACK_ROWS);
    }
    return 0;
  }, [showAll, turnStarts, visibleTurns, rows.length]);

  const visibleRows = useMemo(
    () => (windowStartRowIdx > 0 ? rows.slice(windowStartRowIdx) : rows),
    [rows, windowStartRowIdx],
  );

  const hiddenTurnCount = useMemo(() => {
    if (windowStartRowIdx <= 0) return 0;
    let count = 0;
    for (const s of turnStarts) {
      if (s < windowStartRowIdx) count += 1;
      else break;
    }
    return count;
  }, [turnStarts, windowStartRowIdx]);

  const hasEarlier = windowStartRowIdx > 0;
  const hiddenRowCount = windowStartRowIdx;
  const nextBatchTurns = Math.min(LOAD_MORE_TURNS, hiddenTurnCount);

  const captureScrollAnchor = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    anchorRef.current = {
      prevScrollHeight: el.scrollHeight,
      prevScrollTop: el.scrollTop,
    };
  }, [scrollerRef]);

  useLayoutEffect(() => {
    const anchor = anchorRef.current;
    const el = scrollerRef.current;
    if (!anchor || !el) return;
    anchorRef.current = null;
    const delta = el.scrollHeight - anchor.prevScrollHeight;
    if (delta > 0) {
      const nextTop = anchor.prevScrollTop + delta;
      el.scrollTop = nextTop;
      prevScrollTopRef.current = nextTop;
    }
  }, [windowStartRowIdx, scrollerRef]);

  const loadMore = useCallback(() => {
    if (windowStartRowIdx <= 0) return;
    captureScrollAnchor();
    if (turnStarts.length <= 1 || hiddenTurnCount <= LOAD_MORE_TURNS) {
      setShowAll(true);
      return;
    }
    setVisibleTurns((cur) => cur + LOAD_MORE_TURNS);
  }, [windowStartRowIdx, captureScrollAnchor, turnStarts.length, hiddenTurnCount]);

  const loadAll = useCallback(() => {
    if (windowStartRowIdx <= 0) return;
    captureScrollAnchor();
    setShowAll(true);
  }, [windowStartRowIdx, captureScrollAnchor]);

  const ensureRowVisible = useCallback(
    (rowIdx: number) => {
      if (rowIdx < 0 || rowIdx >= windowStartRowIdx) return;
      captureScrollAnchor();
      if (turnStarts.length <= 1) {
        setShowAll(true);
        return;
      }
      // Find the turn index enclosing rowIdx so the whole turn renders cleanly.
      let enclosingTurnIdx = 0;
      for (let tIdx = 0; tIdx < turnStarts.length; tIdx += 1) {
        if (turnStarts[tIdx] <= rowIdx) enclosingTurnIdx = tIdx;
        else break;
      }
      const neededTurns = turnStarts.length - enclosingTurnIdx;
      if (neededTurns >= turnStarts.length) {
        setShowAll(true);
      } else {
        setVisibleTurns((cur) => Math.max(cur, neededTurns));
      }
    },
    [windowStartRowIdx, captureScrollAnchor, turnStarts],
  );

  const maybeAutoLoadOnScroll = useCallback(
    (el: HTMLDivElement) => {
      const top = el.scrollTop;
      const scrolledUp = prevScrollTopRef.current > top || top <= 4;
      prevScrollTopRef.current = top;
      if (!hasEarlier) return;
      // When content barely overflows the viewport, fill it seamlessly.
      const underfilled = el.scrollHeight <= el.clientHeight + 80;
      if (!underfilled && (nearBottomRef.current || !scrolledUp || top > AUTO_LOAD_TOP_PX)) {
        return;
      }
      const now = performance.now();
      if (now - lastAutoLoadAtRef.current < AUTO_LOAD_COOLDOWN_MS) return;
      lastAutoLoadAtRef.current = now;
      loadMore();
    },
    [hasEarlier, nearBottomRef, loadMore],
  );

  // If the initially mounted slice doesn't even fill the viewport while earlier
  // turns exist, seamlessly prepend another batch so the user can always scroll.
  useEffect(() => {
    if (!hasEarlier) return;
    const el = scrollerRef.current;
    if (!el) return;
    if (el.clientHeight > 0 && el.scrollHeight <= el.clientHeight + 80) {
      loadMore();
    }
  }, [hasEarlier, loadMore, scrollerRef, visibleRows.length]);

  return {
    visibleRows,
    windowStartRowIdx,
    hasEarlier,
    hiddenTurnCount,
    hiddenRowCount,
    nextBatchTurns,
    loadMore,
    loadAll,
    ensureRowVisible,
    maybeAutoLoadOnScroll,
  };
}
