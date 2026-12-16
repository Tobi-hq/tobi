/**
 * Glyph sampling and procedural decode helpers for `StreamTextEffects`.
 *
 * Samples character bitmaps onto an offscreen canvas with bounded LRU caching
 * for the `pixel-trail` effect and deterministic hash stand-ins for `decode`.
 */

// ---------------------------------------------------------------------------
// Constants & Caches
// ---------------------------------------------------------------------------

const NARROW_DECODE_CHARS = 'il1!:;|.';
const WIDE_DECODE_CHARS = 'acenorsuvxz0235689=+*';
const CJK_DECODE_CHARS = '的一是在不了有和人这中大为上个国我以要他时来用们';
const NARROW_CHAR_SET = new Set(Array.from(`ijlftrI1!.,;:'"|()[]-`));
const CJK_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;

export interface GlyphSample {
  width: number;
  height: number;
  cols: number;
  rows: number;
  solidCells: Array<[number, number]>;
}

const glyphAlphaCache = new Map<string, GlyphSample>();
let scratchCanvas: HTMLCanvasElement | null = null;

// ---------------------------------------------------------------------------
// Math & Glyph Helpers
// ---------------------------------------------------------------------------

/** Solves `cubic-bezier(0, 0, 0.2, 1)` ease-out at normalized time `x` in `[0, 1]`. */
export function easeOutCubicBezier(x: number): number {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  let t = x;
  for (let i = 0; i < 4; i += 1) {
    const xt = 0.6 * t * t + 0.4 * t * t * t;
    const dxt = 1.2 * t + 1.2 * t * t;
    if (Math.abs(dxt) < 1e-6) break;
    t = Math.max(0, Math.min(1, t - (xt - x) / dxt));
  }
  return 3 * t * t - 2 * t * t * t;
}

/** Deterministic integer hash of character position and flicker tick. */
export function hashPosTick(pos: number, tick: number): number {
  let h = (pos * 374761393 + tick * 668265263) | 0;
  h = ((h ^ (h >> 13)) * 1274126177) | 0;
  return (h ^ (h >> 16)) >>> 0;
}

/** Picks a width-matched stand-in glyph for the `decode` streaming tail effect. */
export function pickStandIn(realChar: string, pos: number, tick: number): string {
  if (!realChar || /\s/.test(realChar)) return '';
  const h = hashPosTick(pos, tick);
  if (CJK_CHAR_RE.test(realChar)) {
    return CJK_DECODE_CHARS[h % CJK_DECODE_CHARS.length];
  }
  if (NARROW_CHAR_SET.has(realChar)) {
    return NARROW_DECODE_CHARS[h % NARROW_DECODE_CHARS.length];
  }
  return WIDE_DECODE_CHARS[h % WIDE_DECODE_CHARS.length];
}

/** Samples solid alpha cells of `char` at `(font, blockPx)` with bounded LRU cache. */
export function samplePixelGlyph(
  char: string,
  font: string,
  blockPx: number,
  fontSizePx: number,
): GlyphSample | null {
  if (!char || /\s/.test(char)) return null;
  const key = `${font}|${blockPx}|${char}`;
  const cached = glyphAlphaCache.get(key);
  if (cached) return cached;

  if (typeof document === 'undefined') return null;
  if (!scratchCanvas) scratchCanvas = document.createElement('canvas');
  const measureCtx = scratchCanvas.getContext('2d', { willReadFrequently: true });
  if (!measureCtx) return null;

  measureCtx.font = font;
  const m = measureCtx.measureText(char);
  const w = Math.max(1, Math.ceil(m.width));
  const ascent = m.fontBoundingBoxAscent || m.actualBoundingBoxAscent || fontSizePx * 0.82;
  const descent = m.fontBoundingBoxDescent || m.actualBoundingBoxDescent || fontSizePx * 0.22;
  const h = Math.max(1, Math.ceil(ascent + descent));

  const cols = Math.max(1, Math.round(w / blockPx));
  const rows = Math.max(1, Math.round(h / blockPx));
  scratchCanvas.width = cols;
  scratchCanvas.height = rows;

  const ctx = scratchCanvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) return null;
  ctx.clearRect(0, 0, cols, rows);
  ctx.font = font;
  ctx.fillStyle = '#000000';
  ctx.textBaseline = 'alphabetic';
  ctx.save();
  ctx.scale(cols / w, rows / h);
  ctx.fillText(char, 0, ascent);
  ctx.restore();

  const img = ctx.getImageData(0, 0, cols, rows).data;
  const solidCells: Array<[number, number]> = [];
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      if (img[(r * cols + c) * 4 + 3] > 105) {
        solidCells.push([c, r]);
      }
    }
  }
  const sample: GlyphSample = { width: w, height: h, cols, rows, solidCells };
  if (glyphAlphaCache.size > 2000) glyphAlphaCache.clear();
  glyphAlphaCache.set(key, sample);
  return sample;
}
