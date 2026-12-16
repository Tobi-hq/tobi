/**
 * Bounded inline word-diff engine with flat `Uint32Array` DP table and LRU cache.
 */
import type { DiffSegment } from './diffParser';

const WORD_DIFF_CACHE_MAX = 512;
const wordDiffCache = new Map<string, { oldSegs: DiffSegment[]; newSegs: DiffSegment[] }>();
let dpScratch = new Uint32Array(8192);

function isWhitespaceCode(code: number): boolean {
  return code === 32 || code === 9 || code === 10 || code === 13 || code === 11 || code === 12;
}

function tokenizeLine(text: string): string[] {
  const len = text.length;
  if (len === 0) return [];
  const tokens: string[] = [];
  let start = 0;
  let inWs = isWhitespaceCode(text.charCodeAt(0));
  for (let i = 1; i < len; i++) {
    const ws = isWhitespaceCode(text.charCodeAt(i));
    if (ws !== inWs) {
      tokens.push(text.slice(start, i));
      start = i;
      inWs = ws;
    }
  }
  tokens.push(text.slice(start));
  return tokens;
}

function mergeSegments(parts: DiffSegment[]): DiffSegment[] {
  const out: DiffSegment[] = [];
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i];
    if (!p.text) continue;
    const last = out[out.length - 1];
    if (last && last.changed === p.changed) {
      last.text += p.text;
    } else {
      out.push({ text: p.text, changed: p.changed });
    }
  }
  return out;
}

/** Compute bounded inline token-level diff segments between two changed lines. */
export function computeWordDiff(
  oldText: string,
  newText: string,
): { oldSegs: DiffSegment[]; newSegs: DiffSegment[] } {
  if (oldText === newText) {
    const seg = oldText ? [{ text: oldText, changed: false }] : [];
    return { oldSegs: seg, newSegs: seg };
  }

  const cacheKey = oldText.length <= 240 && newText.length <= 240 ? `${oldText}\0${newText}` : '';
  if (cacheKey) {
    const cached = wordDiffCache.get(cacheKey);
    if (cached) return cached;
  }

  const a = tokenizeLine(oldText);
  const b = tokenizeLine(newText);

  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length - 1;
  let endB = b.length - 1;
  while (endA >= start && endB >= start && a[endA] === b[endB]) {
    endA--;
    endB--;
  }

  const head = start > 0 ? a.slice(0, start).join('') : '';
  const tailA = endA + 1 < a.length ? a.slice(endA + 1).join('') : '';
  const tailB = endB + 1 < b.length ? b.slice(endB + 1).join('') : '';
  const n = Math.max(0, endA - start + 1);
  const m = Math.max(0, endB - start + 1);

  let res: { oldSegs: DiffSegment[]; newSegs: DiffSegment[] };

  if (n === 0 && m === 0) {
    res = {
      oldSegs: mergeSegments([{ text: head + tailA, changed: false }]),
      newSegs: mergeSegments([{ text: head + tailB, changed: false }]),
    };
  } else if (n * m > 4096) {
    res = {
      oldSegs: mergeSegments([
        { text: head, changed: false },
        { text: a.slice(start, endA + 1).join(''), changed: true },
        { text: tailA, changed: false },
      ]),
      newSegs: mergeSegments([
        { text: head, changed: false },
        { text: b.slice(start, endB + 1).join(''), changed: true },
        { text: tailB, changed: false },
      ]),
    };
  } else {
    const cols = m + 1;
    const needed = (n + 1) * cols;
    if (dpScratch.length < needed) {
      dpScratch = new Uint32Array(needed);
    } else {
      dpScratch.fill(0, 0, needed);
    }

    for (let i = n - 1; i >= 0; i--) {
      const rowOffset = i * cols;
      const nextRowOffset = (i + 1) * cols;
      const tokA = a[start + i];
      for (let j = m - 1; j >= 0; j--) {
        dpScratch[rowOffset + j] =
          tokA === b[start + j]
            ? dpScratch[nextRowOffset + j + 1] + 1
            : Math.max(dpScratch[nextRowOffset + j], dpScratch[rowOffset + j + 1]);
      }
    }

    const oldParts: DiffSegment[] = [{ text: head, changed: false }];
    const newParts: DiffSegment[] = [{ text: head, changed: false }];
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (a[start + i] === b[start + j]) {
        oldParts.push({ text: a[start + i], changed: false });
        newParts.push({ text: b[start + j], changed: false });
        i++;
        j++;
      } else if (dpScratch[(i + 1) * cols + j] >= dpScratch[i * cols + j + 1]) {
        oldParts.push({ text: a[start + i], changed: true });
        i++;
      } else {
        newParts.push({ text: b[start + j], changed: true });
        j++;
      }
    }
    while (i < n) oldParts.push({ text: a[start + i++], changed: true });
    while (j < m) newParts.push({ text: b[start + j++], changed: true });
    oldParts.push({ text: tailA, changed: false });
    newParts.push({ text: tailB, changed: false });

    res = { oldSegs: mergeSegments(oldParts), newSegs: mergeSegments(newParts) };
  }

  if (cacheKey) {
    if (wordDiffCache.size >= WORD_DIFF_CACHE_MAX) {
      const oldest = wordDiffCache.keys().next().value;
      if (oldest !== undefined) wordDiffCache.delete(oldest);
    }
    wordDiffCache.set(cacheKey, res);
  }
  return res;
}
