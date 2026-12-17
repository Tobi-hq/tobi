/**
 * Structural landmark builders for vertical ScrollArea tracks (Section 6).
 *
 * - `buildChatLandmarks`: Converts conversation turns into track landmarks
 *   showing the user question, >=40-char whole-sentence answer snippet, and
 *   structural content tags (e.g. "Table with 17 rows", "Code block").
 * - `buildHeadingLandmarks`: Extracts `h1..h3` section headings + first body
 *   line for Markdown document previews and Settings views.
 */
import type { StreamRow } from '../../../state/stream';
import { getVirtualScrollSnapshot } from '../../stream/shareImage';
import { animateScrollTo } from './scrollEngine';
import type { ScrollLandmark } from './types';

export interface LandmarkTagFormatters {
  formatTableRows: (count: number) => string;
  codeBlockTag: string;
  diffTag: string;
  attachmentOnlyLabel: string;
}

const MARKDOWN_NOISE_RE = /[`*_#>\[\]()]/g;
const QUOTE_TAG_RE = /@\[Quote:\s*([^\]]+)\]/g;
const MULTI_WS_RE = /\s+/g;

function extractAnswerExcerpt(rawText: string): {
  snippet: string | undefined;
  tableRows: number;
  hasCode: boolean;
} {
  const lines = rawText.split(/\r?\n/);
  let tableRows = 0;
  let inTable = false;
  let hasCode = false;
  const proseParts: string[] = [];

  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith('```')) {
      hasCode = true;
      continue;
    }
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      if (!inTable) inTable = true;
      else if (!/^\|[\s:-]+\|$/.test(trimmed.replace(/\|/g, '|'))) {
        tableRows += 1;
      }
      continue;
    }
    inTable = false;
    if (!trimmed) continue;
    const cleaned = trimmed.replace(MARKDOWN_NOISE_RE, '').replace(MULTI_WS_RE, ' ').trim();
    if (cleaned) proseParts.push(cleaned);
  }

  const joined = proseParts.join(' ');
  if (!joined) {
    return { snippet: undefined, tableRows, hasCode };
  }

  // Prefer whole sentences yielding >= 40 chars without splitting mid-sentence unnecessarily.
  const sentences = joined.match(/[^.!?。！？]+[.!?。！？]?/g) ?? [joined];
  let excerpt = '';
  for (const s of sentences) {
    const candidate = excerpt ? `${excerpt} ${s.trim()}` : s.trim();
    excerpt = candidate;
    if (excerpt.length >= 40) break;
  }
  if (excerpt.length > 140) {
    excerpt = `${excerpt.slice(0, 137).trim()}...`;
  }

  return { snippet: excerpt, tableRows, hasCode };
}

/**
 * Builds track landmarks for each turn in a conversation stream.
 */
export function buildChatLandmarks(
  rows: StreamRow[],
  scroller: HTMLDivElement | null,
  fmt: LandmarkTagFormatters,
): ScrollLandmark[] {
  if (rows.length === 0) return [];
  const snap = scroller ? getVirtualScrollSnapshot(scroller) : undefined;
  const totalH = Math.max(1, scroller?.scrollHeight ?? 1);
  const landmarks: ScrollLandmark[] = [];

  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (row.type !== 'prompt') continue;

    const blockId = `p-${row.turnId}-${i}`;
    let question = row.text
      .replace(QUOTE_TAG_RE, (_m, inner: string) => inner.trim())
      .replace(MULTI_WS_RE, ' ')
      .trim();
    if (!question) question = fmt.attachmentOnlyLabel;
    if (question.length > 110) question = `${question.slice(0, 108)}...`;

    // Inspect subsequent rows in the same turn until next prompt
    let answerText = '';
    let maxTableRows = 0;
    let hasCode = false;
    let hasDiff = false;
    for (let j = i + 1; j < rows.length; j += 1) {
      const next = rows[j];
      if (next.type === 'prompt') break;
      if (next.type === 'assistant') {
        answerText = answerText ? `${answerText}\n${next.item.text}` : next.item.text;
      } else if (next.type === 'tool_call') {
        if (next.item.tool_name.includes('patch') || next.item.tool_name.includes('edit')) {
          hasDiff = true;
        }
      }
    }

    const parsed = extractAnswerExcerpt(answerText);
    maxTableRows = parsed.tableRows;
    hasCode = parsed.hasCode;

    let tag: string | undefined;
    if (maxTableRows > 0) tag = fmt.formatTableRows(maxTableRows);
    else if (hasDiff) tag = fmt.diffTag;
    else if (hasCode) tag = fmt.codeBlockTag;

    let ratio = (i + 0.5) / Math.max(1, rows.length);
    if (snap) {
      const bIdx = snap.blockIds.indexOf(blockId);
      if (bIdx >= 0 && snap.offsets[bIdx] !== undefined) {
        ratio = snap.offsets[bIdx] / Math.max(1, totalH);
      }
    }
    ratio = Math.max(0.01, Math.min(0.99, ratio));

    landmarks.push({
      id: blockId,
      ratio,
      title: question,
      snippet: parsed.snippet,
      tag,
      scrollTo: () => {
        if (!scroller) return;
        const target = scroller.querySelector<HTMLElement>(
          `[data-turn-block-id="${CSS.escape(blockId)}"]`,
        );
        if (target) {
          const sRect = scroller.getBoundingClientRect();
          const tRect = target.getBoundingClientRect();
          const top = scroller.scrollTop + (tRect.top - sRect.top) - 24;
          animateScrollTo(scroller, 'y', Math.max(0, top), 260);
        } else if (snap) {
          const bIdx = snap.blockIds.indexOf(blockId);
          const off = bIdx >= 0 ? snap.offsets[bIdx] : ratio * scroller.scrollHeight;
          animateScrollTo(scroller, 'y', Math.max(0, off - 24), 260);
        } else {
          animateScrollTo(
            scroller,
            'y',
            Math.max(0, ratio * scroller.scrollHeight - 24),
            260,
          );
        }
      },
    });
  }

  return landmarks;
}

/** Finds the active landmark: last landmark at or above 30% of viewport height. */
export function resolveActiveLandmarkId(
  landmarks: ScrollLandmark[],
  scroller: HTMLElement | null,
): string | null {
  if (!scroller || landmarks.length === 0) return null;
  const maxScroll = Math.max(1, scroller.scrollHeight - scroller.clientHeight);
  const thresholdRatio =
    (scroller.scrollTop + scroller.clientHeight * 0.3) / Math.max(1, scroller.scrollHeight);

  if (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 24 && maxScroll > 0) {
    return landmarks[landmarks.length - 1].id;
  }

  let chosen = landmarks[0].id;
  for (const lm of landmarks) {
    if (lm.ratio <= thresholdRatio) chosen = lm.id;
    else break;
  }
  return chosen;
}

/**
 * Extracts `h1, h2, h3` headings inside a document or Settings scroller and
 * maps them to Section 6 track landmarks.
 */
export function buildHeadingLandmarks(scroller: HTMLElement | null): ScrollLandmark[] {
  if (!scroller) return [];
  const headings = Array.from(scroller.querySelectorAll<HTMLElement>('h1, h2, h3'));
  if (headings.length < 2) return [];

  const sRect = scroller.getBoundingClientRect();
  const scrollH = Math.max(1, scroller.scrollHeight);
  const out: ScrollLandmark[] = [];

  headings.forEach((h, idx) => {
    const title = (h.textContent ?? '').replace(MULTI_WS_RE, ' ').trim();
    if (!title) return;
    const top = scroller.scrollTop + (h.getBoundingClientRect().top - sRect.top);
    const ratio = Math.max(0.01, Math.min(0.99, top / scrollH));

    let snippet: string | undefined;
    let sib = h.nextElementSibling;
    while (sib && /^h[1-6]$/i.test(sib.tagName)) sib = sib.nextElementSibling;
    if (sib) {
      const text = (sib.textContent ?? '').replace(MULTI_WS_RE, ' ').trim();
      if (text) snippet = text.length > 100 ? `${text.slice(0, 97)}...` : text;
    }

    out.push({
      id: `heading-${idx}-${title.slice(0, 24)}`,
      ratio,
      title,
      snippet,
      scrollTo: () => {
        const freshTop =
          scroller.scrollTop + (h.getBoundingClientRect().top - scroller.getBoundingClientRect().top) - 24;
        animateScrollTo(scroller, 'y', Math.max(0, freshTop), 260);
      },
    });
  });

  return out;
}

/**
 * Resolves the active `data-scroll-group` label beside the vertical thumb's
 * current center for grouped lists (Section 7).
 */
export function resolveDomGroupLabelAtRatio(ratio: number, viewport: HTMLElement): string | null {
  const nodes = viewport.querySelectorAll<HTMLElement>('[data-scroll-group]');
  if (nodes.length === 0) return null;
  const vpRect = viewport.getBoundingClientRect();
  const sampleY = viewport.scrollTop + ratio * viewport.clientHeight;
  let current: string | null = nodes[0].getAttribute('data-scroll-group');
  for (const el of nodes) {
    const top = viewport.scrollTop + (el.getBoundingClientRect().top - vpRect.top);
    if (top <= sampleY + 12) {
      current = el.getAttribute('data-scroll-group');
    } else {
      break;
    }
  }
  return current;
}
