/**
 * Lightweight in-page search utilities (Section 5).
 *
 * Uses the native CSS Custom Highlight API (`CSS.highlights`) when available so
 * DOM & React trees remain unmutated, scans full `StreamRow[]` / DOM content for
 * vertical track match marks, builds ~30-before / ~44-after word-trimmed
 * snippets, and scrolls matches smoothly to 35% of the viewport over 420ms.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import type { StreamRow } from '../../../state/stream';
import { getVirtualScrollSnapshot } from '../../stream/shareImage';
import { animateScrollTo } from './scrollEngine';
import type { ScrollSearchMatch } from './types';

export interface SearchContextTagLabels {
  tableHeader: string;
  tableCell: string;
  codeBlock: string;
  heading: string;
  toolOutput: string;
  diff: string;
}

interface DomRangeMatch {
  range: Range;
  topPx: number;
}

/**
 * Extracts ~30 characters before and ~44 characters after a match, trimming at
 * clean word boundaries where possible and adding `...` when truncated.
 */
export function extractSnippetAround(
  fullText: string,
  matchStart: number,
  matchLen: number,
): { before: string; match: string; after: string } {
  const normalized = fullText.replace(/\s+/g, ' ');
  const rawStart = Math.max(0, Math.min(normalized.length, matchStart));
  const rawEnd = Math.min(normalized.length, rawStart + matchLen);

  let start = Math.max(0, rawStart - 30);
  if (start > 0) {
    const ws = normalized.indexOf(' ', start);
    if (ws !== -1 && ws < rawStart - 6) start = ws + 1;
  }

  let end = Math.min(normalized.length, rawEnd + 44);
  if (end < normalized.length) {
    const ws = normalized.lastIndexOf(' ', end);
    if (ws > rawEnd + 8) end = ws;
  }

  const prefixDots = start > 0 ? '...' : '';
  const suffixDots = end < normalized.length ? '...' : '';

  return {
    before: `${prefixDots}${normalized.slice(start, rawStart)}`,
    match: normalized.slice(rawStart, rawEnd),
    after: `${normalized.slice(rawEnd, end)}${suffixDots}`,
  };
}

/** Infers a concise structural tag for a DOM element containing a match. */
export function detectElementContextTag(
  el: Element | null,
  labels: SearchContextTagLabels,
): string | undefined {
  if (!el) return undefined;
  if (el.closest('thead, th')) return labels.tableHeader;
  if (el.closest('table, td')) return labels.tableCell;
  if (el.closest('pre, code')) return labels.codeBlock;
  if (el.closest('h1, h2, h3, h4, h5, h6')) return labels.heading;
  if (el.closest('[data-tool-card], [data-worklog]')) return labels.toolOutput;
  return undefined;
}

function applyCssHighlights(matches: DomRangeMatch[], activeIdx: number): void {
  try {
    const cssObj = (window as unknown as {
      CSS?: { highlights?: { set: (k: string, h: unknown) => void; delete: (k: string) => void } };
      Highlight?: new (...ranges: Range[]) => unknown;
    }).CSS;
    const HighlightCtor = (window as unknown as { Highlight?: new (...ranges: Range[]) => unknown }).Highlight;
    if (!cssObj?.highlights || !HighlightCtor) return;

    if (matches.length === 0) {
      cssObj.highlights.delete('tobi-find');
      cssObj.highlights.delete('tobi-find-active');
      return;
    }

    const passiveRanges: Range[] = [];
    let activeRange: Range | null = null;
    matches.forEach((m, i) => {
      if (i === activeIdx) activeRange = m.range;
      else passiveRanges.push(m.range);
    });
    if (passiveRanges.length > 0) {
      cssObj.highlights.set('tobi-find', new HighlightCtor(...passiveRanges));
    } else {
      cssObj.highlights.delete('tobi-find');
    }
    if (activeRange) {
      cssObj.highlights.set('tobi-find-active', new HighlightCtor(activeRange));
    } else {
      cssObj.highlights.delete('tobi-find-active');
    }
  } catch {
    /* ignore if Custom Highlight API is restricted */
  }
}

function clearCssHighlights(): void {
  try {
    const cssObj = (window as unknown as {
      CSS?: { highlights?: { delete: (k: string) => void } };
    }).CSS;
    cssObj?.highlights?.delete('tobi-find');
    cssObj?.highlights?.delete('tobi-find-active');
  } catch {
    /* ignore */
  }
}

function collectDomTextMatches(
  root: HTMLElement,
  scroller: HTMLElement,
  query: string,
  tagLabels: SearchContextTagLabels,
): { items: ScrollSearchMatch[]; domMatches: DomRangeMatch[] } {
  const qLower = query.trim().toLowerCase();
  if (!qLower) return { items: [], domMatches: [] };

  const scrollerRect = scroller.getBoundingClientRect();
  const scrollH = Math.max(1, scroller.scrollHeight);
  const items: ScrollSearchMatch[] = [];
  const domMatches: DomRangeMatch[] = [];

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent) return NodeFilter.FILTER_REJECT;
      if (parent.closest('.tobi-find-bar, [aria-hidden="true"], script, style')) {
        return NodeFilter.FILTER_REJECT;
      }
      if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_SKIP;
      return NodeFilter.FILTER_ACCEPT;
    },
  });

  let node: Node | null;
  let matchIdx = 0;
  const maxMatches = 300;
  while ((node = walker.nextNode()) && items.length < maxMatches) {
    const text = node.nodeValue ?? '';
    const lower = text.toLowerCase();
    let offset = 0;
    while (offset <= lower.length - qLower.length && items.length < maxMatches) {
      const found = lower.indexOf(qLower, offset);
      if (found === -1) break;
      const range = document.createRange();
      range.setStart(node, found);
      range.setEnd(node, found + qLower.length);
      const rect = range.getBoundingClientRect();
      const topInContent = scroller.scrollTop + (rect.top - scrollerRect.top);
      const ratio = Math.max(0.01, Math.min(0.99, topInContent / scrollH));
      const snippet = extractSnippetAround(text, found, qLower.length);
      const tag = detectElementContextTag(node.parentElement, tagLabels);
      const idx = matchIdx++;

      domMatches.push({ range, topPx: topInContent });
      items.push({
        id: `dom-${idx}`,
        ratio,
        before: snippet.before,
        match: snippet.match,
        after: snippet.after,
        tag,
        scrollTo: () => {
          const target = Math.max(0, topInContent - scroller.clientHeight * 0.35);
          animateScrollTo(scroller, 'y', target, 420);
        },
      });
      offset = found + qLower.length;
    }
  }

  return { items, domMatches };
}

/**
 * In-page search hook for DOM-backed views (`FileViewerPane`, `ReviewDiffPane`, etc.).
 */
export function useDomInPageSearch(params: {
  scrollerRef: RefObject<HTMLElement | null>;
  contentRef?: RefObject<HTMLElement | null>;
  tagLabels: SearchContextTagLabels;
  refreshDeps?: readonly unknown[];
  enabled?: boolean;
}) {
  const { scrollerRef, contentRef, tagLabels, refreshDeps = [], enabled = true } = params;
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [matches, setMatches] = useState<ScrollSearchMatch[]>([]);
  const domMatchesRef = useRef<DomRangeMatch[]>([]);

  const recompute = useCallback(() => {
    if (!isOpen || !query.trim()) {
      domMatchesRef.current = [];
      setMatches([]);
      clearCssHighlights();
      return;
    }
    const scroller = scrollerRef.current;
    const root = contentRef?.current ?? scroller;
    if (!scroller || !root) return;
    const { items, domMatches } = collectDomTextMatches(root, scroller, query, tagLabels);
    domMatchesRef.current = domMatches;
    setMatches(items);
    setActiveIndex((prev) => (items.length === 0 ? 0 : Math.min(prev, items.length - 1)));
  }, [isOpen, query, scrollerRef, contentRef, tagLabels]);

  useEffect(() => {
    recompute();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recompute, ...refreshDeps]);

  useEffect(() => {
    if (!isOpen) {
      clearCssHighlights();
      return;
    }
    applyCssHighlights(domMatchesRef.current, activeIndex);
    return () => clearCssHighlights();
  }, [isOpen, matches, activeIndex]);

  useEffect(() => {
    if (!enabled) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f') {
        const activeEl = document.activeElement;
        const scroller = scrollerRef.current;
        if (scroller && (scroller.contains(activeEl) || activeEl === document.body)) {
          e.preventDefault();
          setIsOpen(true);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [enabled, scrollerRef]);

  const jumpTo = useCallback(
    (idx: number) => {
      if (matches.length === 0) return;
      const wrapped = ((idx % matches.length) + matches.length) % matches.length;
      setActiveIndex(wrapped);
      matches[wrapped]?.scrollTo();
    },
    [matches],
  );

  const close = useCallback(() => {
    setIsOpen(false);
    setQuery('');
    setMatches([]);
    clearCssHighlights();
  }, []);

  return {
    isOpen,
    open: () => setIsOpen(true),
    close,
    query,
    setQuery,
    matches,
    activeIndex,
    setActiveIndex: jumpTo,
    nextMatch: () => jumpTo(activeIndex + 1),
    prevMatch: () => jumpTo(activeIndex - 1),
  };
}

// ---------------------------------------------------------------------------
// Conversation Stream in-page search (supports offscreen virtualized turns)
// ---------------------------------------------------------------------------

function extractStreamRowSearchSource(
  row: StreamRow,
  tagLabels: SearchContextTagLabels,
): { text: string; blockKey: string; tag?: string } | null {
  switch (row.type) {
    case 'prompt':
      return { text: row.text, blockKey: row.turnId };
    case 'assistant': {
      const hasTable = row.item.text.includes('\n|');
      const hasCode = row.item.text.includes('```');
      return {
        text: row.item.text,
        blockKey: row.item.item_id,
        tag: hasTable ? tagLabels.tableCell : hasCode ? tagLabels.codeBlock : undefined,
      };
    }
    case 'tool_call':
      return {
        text: `${row.item.tool_name} ${row.item.stdout ?? ''} ${row.item.stderr ?? ''}`,
        blockKey: row.item.item_id,
        tag: tagLabels.toolOutput,
      };
    case 'error':
      return { text: row.item.error.message, blockKey: row.item.item_id };
    case 'command_output':
      return { text: `${row.command}\n${row.text}`, blockKey: row.id, tag: tagLabels.codeBlock };
    default:
      return null;
  }
}

/**
 * In-page search across full `StreamRow[]` history + CSS Custom Highlighting on
 * currently mounted stream DOM nodes.
 */
export function useStreamInPageSearch(params: {
  rows: StreamRow[];
  scrollerRef: RefObject<HTMLDivElement | null>;
  tagLabels: SearchContextTagLabels;
  visibleStartRowIdx?: number;
  onEnsureRowVisible?: (rowIdx: number) => void;
  enabled?: boolean;
}) {
  const {
    rows,
    scrollerRef,
    tagLabels,
    visibleStartRowIdx = 0,
    onEnsureRowVisible,
    enabled = true,
  } = params;
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);

  const matches = useMemo<ScrollSearchMatch[]>(() => {
    const q = query.trim();
    const qLower = q.toLowerCase();
    if (!isOpen || !qLower || rows.length === 0) return [];

    const scroller = scrollerRef.current;
    const snap = scroller ? getVirtualScrollSnapshot(scroller) : undefined;
    const totalH = Math.max(1, scroller?.scrollHeight ?? 1);

    const out: ScrollSearchMatch[] = [];
    const visibleRowCount = Math.max(1, rows.length - visibleStartRowIdx);

    for (let rIdx = 0; rIdx < rows.length && out.length < 300; rIdx += 1) {
      const row = rows[rIdx];
      const src = extractStreamRowSearchSource(row, tagLabels);
      if (!src || !src.text) continue;

      const lower = src.text.toLowerCase();
      let offset = 0;
      const isHiddenEarlier = rIdx < visibleStartRowIdx;
      const promptId =
        row.type === 'prompt' ? `p-${row.turnId}-${isHiddenEarlier ? rIdx : rIdx - visibleStartRowIdx}` : null;

      while (offset <= lower.length - qLower.length && out.length < 300) {
        const found = lower.indexOf(qLower, offset);
        if (found === -1) break;

        let ratio: number;
        if (isHiddenEarlier) {
          ratio = 0.01 + 0.02 * (rIdx / Math.max(1, visibleStartRowIdx));
        } else {
          ratio = (rIdx - visibleStartRowIdx + 0.5) / visibleRowCount;
          if (snap && promptId) {
            const bIdx = snap.blockIds.indexOf(promptId);
            if (bIdx >= 0 && snap.offsets[bIdx] !== undefined) {
              ratio = Math.max(0.01, Math.min(0.99, snap.offsets[bIdx] / Math.max(1, totalH)));
            }
          }
        }
        ratio = Math.max(0.01, Math.min(0.99, ratio));
        const snippet = extractSnippetAround(src.text, found, qLower.length);
        const matchRatio = ratio;

        out.push({
          id: `stream-${rIdx}-${found}`,
          ratio: matchRatio,
          before: snippet.before,
          match: snippet.match,
          after: snippet.after,
          tag: src.tag,
          scrollTo: () => {
            const runScroll = () => {
              const el = scrollerRef.current;
              if (!el) return;
              const targetId = row.type === 'prompt' ? `p-${row.turnId}` : null;
              const targetAnchor = promptId
                ? el.querySelector<HTMLElement>(`[data-turn-block-id="${CSS.escape(promptId)}"]`) ??
                  (targetId
                    ? el.querySelector<HTMLElement>(`[data-turn-block-id^="${CSS.escape(targetId)}-"]`)
                    : null)
                : null;
              if (targetAnchor) {
                const scrollerRect = el.getBoundingClientRect();
                const targetRect = targetAnchor.getBoundingClientRect();
                const topInContent = el.scrollTop + (targetRect.top - scrollerRect.top);
                animateScrollTo(el, 'y', Math.max(0, topInContent - el.clientHeight * 0.35), 420);
              } else {
                const estTop = Math.max(
                  0,
                  (isHiddenEarlier ? 0.05 : matchRatio) * Math.max(0, el.scrollHeight) -
                    el.clientHeight * 0.35,
                );
                animateScrollTo(el, 'y', estTop, 420);
              }
            };

            if (isHiddenEarlier && onEnsureRowVisible) {
              onEnsureRowVisible(rIdx);
              window.requestAnimationFrame(() => {
                window.requestAnimationFrame(runScroll);
              });
            } else {
              runScroll();
            }
          },
        });
        offset = found + qLower.length;
      }
    }
    return out;
  }, [isOpen, query, rows, scrollerRef, tagLabels, visibleStartRowIdx, onEnsureRowVisible]);

  useEffect(() => {
    if (activeIndex >= matches.length && matches.length > 0) {
      setActiveIndex(0);
    }
  }, [matches.length, activeIndex]);

  // Paint highlights for mounted stream text matching query
  useEffect(() => {
    if (!isOpen || !query.trim() || !scrollerRef.current) {
      clearCssHighlights();
      return;
    }
    const { domMatches } = collectDomTextMatches(
      scrollerRef.current,
      scrollerRef.current,
      query,
      tagLabels,
    );
    applyCssHighlights(domMatches, Math.min(activeIndex, Math.max(0, domMatches.length - 1)));
    return () => clearCssHighlights();
  }, [isOpen, query, matches, activeIndex, scrollerRef, tagLabels]);

  useEffect(() => {
    if (!enabled) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f') {
        if (document.querySelector('[role="dialog"]')) return;
        e.preventDefault();
        setIsOpen(true);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [enabled]);

  const jumpTo = useCallback(
    (idx: number) => {
      if (matches.length === 0) return;
      const wrapped = ((idx % matches.length) + matches.length) % matches.length;
      setActiveIndex(wrapped);
      matches[wrapped]?.scrollTo();
    },
    [matches],
  );

  const close = useCallback(() => {
    setIsOpen(false);
    setQuery('');
    clearCssHighlights();
  }, []);

  return {
    isOpen,
    open: () => setIsOpen(true),
    close,
    query,
    setQuery,
    matches,
    activeIndex,
    setActiveIndex: jumpTo,
    nextMatch: () => jumpTo(activeIndex + 1),
    prevMatch: () => jumpTo(activeIndex - 1),
  };
}
