/**
 * Pure-TS ANSI SGR & terminal control-sequence renderer.
 *
 * Uses an O(1) fast path for plain strings without ESC/CR/C0 bytes, an
 * inline zero-allocation SGR parser inside a single-pass scanner, and a
 * bounded LRU cache so large terminal outputs never stutter.
 */
import { memo, useMemo, type CSSProperties } from 'react';

export interface AnsiStyle {
  bold?: boolean;
  dim?: boolean;
  italic?: boolean;
  underline?: boolean;
  strike?: boolean;
  fg?: string;
  bg?: string;
}

export interface AnsiSegment {
  text: string;
  style: AnsiStyle;
}

const EMPTY_STYLE: AnsiStyle = Object.freeze({});
const EMPTY_SEGMENTS: AnsiSegment[] = [];
// eslint-disable-next-line no-control-regex
const C0_RE = /[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]/g;
// eslint-disable-next-line no-control-regex
const C0_TEST_RE = /[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]/;

const ANSI_CACHE_MAX = 128;
const ANSI_CACHE_MAX_LEN = 262_144;
const ansiCache = new Map<string, AnsiSegment[]>();

const STANDARD_FG: Record<number, string> = {
  30: 'var(--on-surface-variant)', 31: 'var(--diff-del)', 32: 'var(--diff-add)',
  33: '#b45309', 34: '#2563eb', 35: '#7c3aed', 36: '#0891b2', 37: 'var(--on-surface)',
  90: 'var(--on-surface-variant)', 91: 'var(--diff-del)', 92: 'var(--diff-add)',
  93: '#d97706', 94: '#3b82f6', 95: '#8b5cf6', 96: '#06b6d4', 97: 'var(--on-surface)',
};

const STANDARD_BG: Record<number, string> = {
  40: 'rgba(128, 128, 128, 0.14)', 41: 'rgba(220, 38, 38, 0.14)', 42: 'rgba(22, 163, 74, 0.14)',
  43: 'rgba(217, 119, 6, 0.14)', 44: 'rgba(37, 99, 235, 0.14)', 45: 'rgba(124, 58, 237, 0.14)',
  46: 'rgba(8, 145, 178, 0.14)', 47: 'rgba(128, 128, 128, 0.1)',
  100: 'rgba(128, 128, 128, 0.18)', 101: 'rgba(239, 68, 68, 0.18)', 102: 'rgba(34, 197, 94, 0.18)',
  103: 'rgba(245, 158, 11, 0.18)', 104: 'rgba(59, 130, 246, 0.18)', 105: 'rgba(139, 92, 246, 0.18)',
  106: 'rgba(6, 182, 212, 0.18)', 107: 'rgba(128, 128, 128, 0.14)',
};

const PALETTE_16 = [
  '#4b5563', '#dc2626', '#16a34a', '#b45309', '#2563eb', '#7c3aed', '#0891b2', '#9ca3af',
  '#6b7280', '#ef4444', '#22c55e', '#d97706', '#3b82f6', '#8b5cf6', '#06b6d4', '#d1d5db',
];

const SINGLE_FG_STYLE: Record<number, AnsiStyle> = Object.fromEntries(
  Object.entries(STANDARD_FG).map(([k, v]) => [Number(k), Object.freeze({ fg: v })]),
);
const SINGLE_BG_STYLE: Record<number, AnsiStyle> = Object.fromEntries(
  Object.entries(STANDARD_BG).map(([k, v]) => [Number(k), Object.freeze({ bg: v })]),
);
const SINGLE_ATTR_STYLE: Record<number, AnsiStyle> = {
  1: Object.freeze({ bold: true }),
  2: Object.freeze({ dim: true }),
  3: Object.freeze({ italic: true }),
  4: Object.freeze({ underline: true }),
  9: Object.freeze({ strike: true }),
};

function color256(n: number): string | undefined {
  if (n < 0 || n > 255) return undefined;
  if (n < 16) return PALETTE_16[n];
  if (n < 232) {
    const idx = n - 16;
    const r = (idx / 36) | 0;
    const g = ((idx % 36) / 6) | 0;
    const b = idx % 6;
    const conv = (v: number) => (v === 0 ? 0 : 55 + v * 40);
    return `rgb(${conv(r)}, ${conv(g)}, ${conv(b)})`;
  }
  const gray = 8 + (n - 232) * 10;
  return `rgb(${gray}, ${gray}, ${gray})`;
}

function clampByte(v: number): number {
  return v <= 0 ? 0 : v >= 255 ? 255 : v | 0;
}

function normalizeCarriageReturns(raw: string): string {
  const normalized = raw.includes('\r\n') ? raw.replace(/\r\n/g, '\n') : raw;
  if (!normalized.includes('\r')) return normalized;

  const out: string[] = [];
  let lineStart = 0;
  const len = normalized.length;
  while (lineStart <= len) {
    const nl = normalized.indexOf('\n', lineStart);
    const lineEnd = nl === -1 ? len : nl;
    const cr = normalized.lastIndexOf('\r', lineEnd - 1);
    if (cr < lineStart) {
      out.push(normalized.slice(lineStart, lineEnd));
    } else {
      let end = lineEnd;
      let chosen = '';
      while (end > lineStart) {
        const prevCr = normalized.lastIndexOf('\r', end - 1);
        const segStart = prevCr < lineStart ? lineStart : prevCr + 1;
        if (end > segStart) {
          chosen = normalized.slice(segStart, end);
          break;
        }
        end = prevCr;
      }
      out.push(chosen);
    }
    if (nl === -1) break;
    lineStart = nl + 1;
  }
  return out.join('\n');
}

function applySgrCode(
  prev: AnsiStyle,
  code: number,
  raw: string,
  pos: number,
  end: number,
): { style: AnsiStyle; nextPos: number } {
  if (code === 0) return { style: EMPTY_STYLE, nextPos: pos };
  const next: AnsiStyle = { ...prev };
  if (code === 1) next.bold = true;
  else if (code === 2) next.dim = true;
  else if (code === 3) next.italic = true;
  else if (code === 4) next.underline = true;
  else if (code === 9) next.strike = true;
  else if (code === 22) {
    delete next.bold;
    delete next.dim;
  } else if (code === 23) delete next.italic;
  else if (code === 24) delete next.underline;
  else if (code === 29) delete next.strike;
  else if (code === 39) delete next.fg;
  else if (code === 49) delete next.bg;
  else if (code in STANDARD_FG) next.fg = STANDARD_FG[code];
  else if (code in STANDARD_BG) next.bg = STANDARD_BG[code];
  else if ((code === 38 || code === 48) && pos <= end) {
    const isFg = code === 38;
    const nums: number[] = [];
    let p = pos;
    const need = 4;
    while (p <= end && nums.length < need) {
      let val = 0;
      let has = false;
      let bad = false;
      while (p < end) {
        const ch = raw.charCodeAt(p);
        p++;
        if (ch === 59) break;
        if (ch >= 48 && ch <= 57) {
          val = val * 10 + (ch - 48);
          has = true;
        } else {
          bad = true;
        }
      }
      nums.push(bad ? -1 : has ? val : 0);
      if (nums.length === 2 && nums[0] === 5) break;
    }
    if (nums[0] === 5 && nums.length >= 2) {
      const c = color256(nums[1]);
      if (c) {
        if (isFg) next.fg = c;
        else next.bg = c;
      }
    } else if (nums[0] === 2 && nums.length >= 4) {
      const rgb = `rgb(${clampByte(nums[1])}, ${clampByte(nums[2])}, ${clampByte(nums[3])})`;
      if (isFg) next.fg = rgb;
      else next.bg = rgb;
    }
    return { style: next, nextPos: p };
  }
  return { style: next, nextPos: pos };
}

function applySgrSlice(prev: AnsiStyle, raw: string, start: number, end: number): AnsiStyle {
  if (start >= end) return EMPTY_STYLE;
  const span = end - start;
  if (span === 1) {
    const d = raw.charCodeAt(start) - 48;
    if (d === 0) return EMPTY_STYLE;
    const singleAttr = SINGLE_ATTR_STYLE[d];
    if (singleAttr !== undefined) return prev === EMPTY_STYLE ? singleAttr : { ...prev, ...singleAttr };
  }
  if (span === 2) {
    const d0 = raw.charCodeAt(start) - 48;
    const d1 = raw.charCodeAt(start + 1) - 48;
    if (d0 >= 0 && d0 <= 9 && d1 >= 0 && d1 <= 9) {
      const code = d0 * 10 + d1;
      if (code === 39) {
        if (!prev.fg) return prev;
        const next = { ...prev };
        delete next.fg;
        return next;
      }
      if (code === 49) {
        if (!prev.bg) return prev;
        const next = { ...prev };
        delete next.bg;
        return next;
      }
      const singleFg = SINGLE_FG_STYLE[code];
      if (singleFg !== undefined) return prev === EMPTY_STYLE ? singleFg : { ...prev, fg: singleFg.fg };
      const singleBg = SINGLE_BG_STYLE[code];
      if (singleBg !== undefined) return prev === EMPTY_STYLE ? singleBg : { ...prev, bg: singleBg.bg };
    }
  }

  let cur = prev;
  let p = start;
  while (p < end) {
    let val = 0;
    let hasDigit = false;
    let invalid = false;
    while (p < end) {
      const ch = raw.charCodeAt(p);
      p++;
      if (ch === 59) break;
      if (ch >= 48 && ch <= 57) {
        val = val * 10 + (ch - 48);
        hasDigit = true;
      } else {
        invalid = true;
      }
    }
    if (invalid) continue;
    const code = hasDigit ? val : 0;
    if (code === 0) {
      cur = EMPTY_STYLE;
    } else if (code === 38 || code === 48) {
      const res = applySgrCode(cur, code, raw, p, end);
      cur = res.style;
      p = res.nextPos;
    } else {
      cur = applySgrCode(cur, code, raw, p, end).style;
    }
  }
  return cur;
}

function hasAnyStyle(s: AnsiStyle): boolean {
  return s !== EMPTY_STYLE && Boolean(s.bold || s.dim || s.italic || s.underline || s.strike || s.fg || s.bg);
}

function pushChunk(segments: AnsiSegment[], text: string, style: AnsiStyle, hasC0: boolean): void {
  const clean = hasC0 ? text.replace(C0_RE, '') : text;
  if (!clean) return;
  const last = segments[segments.length - 1];
  if (last && last.style === style) last.text += clean;
  else segments.push({ text: clean, style });
}

function scanAnsiSegments(raw: string): AnsiSegment[] {
  const input = raw.includes('\r') ? normalizeCarriageReturns(raw) : raw;
  const len = input.length;
  if (len === 0) return EMPTY_SEGMENTS;

  const hasC0 = C0_TEST_RE.test(input);
  const segments: AnsiSegment[] = [];
  let style: AnsiStyle = EMPTY_STYLE;
  let pos = 0;

  while (pos < len) {
    const esc = input.indexOf('\x1b', pos);
    if (esc === -1) {
      pushChunk(segments, pos === 0 ? input : input.slice(pos), style, hasC0);
      break;
    }
    if (esc > pos) {
      pushChunk(segments, input.slice(pos, esc), style, hasC0);
    }

    if (esc + 1 >= len) {
      pos = esc + 1;
      break;
    }

    const nextCode = input.charCodeAt(esc + 1);
    if (nextCode === 93) {
      let j = esc + 2;
      let closed = false;
      while (j < len) {
        const c = input.charCodeAt(j);
        if (c === 7) {
          pos = j + 1;
          closed = true;
          break;
        }
        if (c === 27) {
          if (j + 1 < len && input.charCodeAt(j + 1) === 92) {
            pos = j + 2;
            closed = true;
          }
          break;
        }
        j++;
      }
      if (!closed) pos = esc + 1;
      continue;
    }

    if (nextCode === 91) {
      let j = esc + 2;
      let sgrOnly = true;
      while (j < len) {
        const c = input.charCodeAt(j);
        if ((c >= 48 && c <= 57) || c === 59) {
          j++;
        } else if (c === 63) {
          sgrOnly = false;
          j++;
        } else {
          break;
        }
      }
      if (j < len) {
        const finalCode = input.charCodeAt(j);
        if (finalCode === 109 && sgrOnly) {
          style = applySgrSlice(style, input, esc + 2, j);
          pos = j + 1;
          continue;
        }
        if ((finalCode >= 65 && finalCode <= 90) || (finalCode >= 97 && finalCode <= 122)) {
          pos = j + 1;
          continue;
        }
      }
      pos = esc + 1;
      continue;
    }

    if (
      (nextCode >= 64 && nextCode <= 90) ||
      nextCode === 92 ||
      nextCode === 94 ||
      nextCode === 95
    ) {
      pos = esc + 2;
      continue;
    }

    pos = esc + 1;
  }

  return segments;
}

/**
 * Parse raw terminal output into styled ANSI SGR segments, stripping control
 * sequences and applying carriage-return overwrite semantics.
 */
export function parseAnsiSegments(raw: string): AnsiSegment[] {
  if (!raw) return EMPTY_SEGMENTS;
  if (!raw.includes('\x1b') && !raw.includes('\r') && !C0_TEST_RE.test(raw)) {
    return [{ text: raw, style: EMPTY_STYLE }];
  }

  if (raw.length <= ANSI_CACHE_MAX_LEN) {
    const cached = ansiCache.get(raw);
    if (cached) {
      ansiCache.delete(raw);
      ansiCache.set(raw, cached);
      return cached;
    }
  }

  const result = scanAnsiSegments(raw);

  if (raw.length <= ANSI_CACHE_MAX_LEN) {
    if (ansiCache.size >= ANSI_CACHE_MAX) {
      const oldest = ansiCache.keys().next().value;
      if (oldest !== undefined) ansiCache.delete(oldest);
    }
    ansiCache.set(raw, result);
  }
  return result;
}

/** Render ANSI SGR-formatted terminal output as React spans. */
export const AnsiText = memo(function AnsiText({
  text,
  className,
}: {
  text: string;
  className?: string;
}) {
  const segments = useMemo(() => parseAnsiSegments(text), [text]);

  return (
    <span className={className}>
      {segments.map((seg, idx) => {
        if (!hasAnyStyle(seg.style)) {
          return seg.text;
        }
        const css: CSSProperties = {};
        if (seg.style.fg) css.color = seg.style.fg;
        if (seg.style.bg) css.backgroundColor = seg.style.bg;
        if (seg.style.dim) css.opacity = 0.72;
        if (seg.style.underline && seg.style.strike) {
          css.textDecoration = 'underline line-through';
        } else if (seg.style.underline) {
          css.textDecoration = 'underline';
        } else if (seg.style.strike) {
          css.textDecoration = 'line-through';
        }

        const cls = [
          seg.style.bold ? 'font-semibold' : '',
          seg.style.italic ? 'italic' : '',
        ]
          .filter(Boolean)
          .join(' ');

        return (
          <span key={idx} className={cls || undefined} style={css}>
            {seg.text}
          </span>
        );
      })}
    </span>
  );
});
