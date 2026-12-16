/**
 * Per-frame DOM-ref streaming text animator (`blur-in`, `rise`, `soft-edge`,
 * `decode`, `pixel-trail`).
 *
 * Once settled (or on historical messages), emits a plain `<span>{text}</span>`
 * with zero per-unit wrappers and zero `subscribeFrame` registrations.
 */
import { memo, useEffect, useMemo, useRef } from 'react';
import { cx } from '../ui';
import {
  easeOutCubicBezier,
  hashPosTick,
  pickStandIn,
  samplePixelGlyph,
} from './pixelGlyphs';
import { segmentUnits, type TextUnit } from './streamBuffer';
import type { StreamEffect, StreamMotionSettings, StreamUnit } from './streamMotionConfig';
import { isDarkTheme, subscribeFrame, usePrefersReducedMotion } from './streamScheduler';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export interface StreamRenderContext {
  settled: boolean;
  effect: StreamEffect;
  unit: StreamUnit;
  settings: StreamMotionSettings;
  birthTimes: Map<number, number>;
  frontRef: React.MutableRefObject<number>;
  replayNonce: number;
}

interface AnimatedStreamTextProps {
  text: string;
  startOffset: number;
  ctx: StreamRenderContext;
  preserveWhitespace?: boolean;
  className?: string;
}

const EMPTY_UNITS: TextUnit[] = [];

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/**
 * Renders streamed text with per-frame DOM ref updates (zero React per-frame
 * `setState`). Once settled, emits plain text with zero wrapper spans.
 */
export const AnimatedStreamText = memo(function AnimatedStreamText({
  text,
  startOffset,
  ctx,
  preserveWhitespace = false,
  className,
}: AnimatedStreamTextProps) {
  const reducedMotion = usePrefersReducedMotion();
  const containerRef = useRef<HTMLSpanElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const spanRefs = useRef<Map<number, HTMLSpanElement>>(new Map());
  const textRef = useRef(text);
  textRef.current = text;
  const startOffsetRef = useRef(startOffset);
  startOffsetRef.current = startOffset;
  const ctxRef = useRef(ctx);
  ctxRef.current = ctx;
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;

  const effectiveMode: StreamUnit =
    reducedMotion
      ? ctx.unit
      : ctx.effect === 'soft-edge' || ctx.effect === 'decode' || ctx.effect === 'pixel-trail'
        ? 'letter'
        : ctx.unit;

  const localUnits = useMemo(() => {
    if (ctx.settled || !text) return EMPTY_UNITS;
    return segmentUnits(text, effectiveMode, true);
  }, [ctx.settled, text, effectiveMode]);

  useEffect(() => {
    if (ctx.settled || !text) return undefined;

    let unsubscribe: (() => void) | null = null;
    let unsubscribed = false;

    unsubscribe = subscribeFrame((nowMs) => {
      if (unsubscribed) return;
      const c = ctxRef.current;
      const base = startOffsetRef.current;
      const front = c.frontRef.current;
      const cfg = c.settings;
      const eff = c.effect;
      const reduced = reducedRef.current;
      const dark = isDarkTheme();

      const container = containerRef.current;
      const canvas = canvasRef.current;
      const isPixelMode = !reduced && eff === 'pixel-trail' && canvas && container;

      let pixelCtx: CanvasRenderingContext2D | null = null;
      let containerRect: DOMRect | null = null;
      let computedStyle: CSSStyleDeclaration | null = null;
      let dpr = 1;
      let viewScale = 1;

      if (isPixelMode && container && canvas) {
        containerRect = container.getBoundingClientRect();
        dpr = window.devicePixelRatio || 1;
        viewScale =
          container.offsetWidth > 0 ? containerRect.width / container.offsetWidth : 1;
        const scale = Math.max(1, dpr * (viewScale || 1));
        const pxW = Math.max(1, Math.round(containerRect.width * scale));
        const pxH = Math.max(1, Math.round(containerRect.height * scale));
        if (canvas.width !== pxW || canvas.height !== pxH) {
          canvas.width = pxW;
          canvas.height = pxH;
        }
        pixelCtx = canvas.getContext('2d');
        if (pixelCtx) {
          pixelCtx.setTransform(scale, 0, 0, scale, 0, 0);
          pixelCtx.clearRect(0, 0, containerRect.width, containerRect.height);
          pixelCtx.imageSmoothingEnabled = false;
          computedStyle = window.getComputedStyle(container);
        }
      }

      let allFinished = spanRefs.current.size > 0;

      for (const [relStart, el] of spanRefs.current.entries()) {
        const absStart = base + relStart;
        let birth = c.birthTimes.get(absStart);
        if (birth === undefined) {
          for (let probe = absStart - 1; probe >= Math.max(0, absStart - 6); probe -= 1) {
            const nearby = c.birthTimes.get(probe);
            if (nearby !== undefined) {
              birth = nearby;
              break;
            }
          }
          if (birth === undefined) birth = nowMs;
          c.birthTimes.set(absStart, birth);
        }
        const age = Math.max(0, nowMs - birth);

        if (reduced) {
          const p = Math.min(1, age / 150);
          if (p >= 1) {
            el.style.opacity = '';
          } else {
            allFinished = false;
            el.style.opacity = easeOutCubicBezier(p).toFixed(3);
          }
          continue;
        }

        if (eff === 'blur-in') {
          const dur = Math.max(50, cfg.blurIn.durationMs);
          const p = Math.min(1, age / dur);
          if (p >= 1) {
            el.style.opacity = '';
            el.style.filter = '';
            el.style.whiteSpace = '';
          } else {
            allFinished = false;
            const eased = easeOutCubicBezier(p);
            const blurP = Math.min(1, p / 0.6);
            const blurEased = easeOutCubicBezier(blurP);
            const blurEm = (cfg.blurIn.blurPx / 16) * (1 - blurEased);
            el.style.opacity = eased.toFixed(3);
            el.style.filter = blurP < 1 && blurEm > 0.002 ? `blur(${blurEm.toFixed(4)}em)` : '';
            if (cfg.blurIn.unit === 'word' && !/\n/.test(el.textContent ?? '')) {
              el.style.whiteSpace = 'nowrap';
            }
          }
          continue;
        }

        if (eff === 'rise') {
          const dur = Math.max(50, cfg.rise.durationMs);
          const p = Math.min(1, age / dur);
          if (p >= 1) {
            el.style.opacity = '';
            el.style.transform = '';
            el.style.filter = '';
            el.style.display = '';
          } else {
            allFinished = false;
            const eased = easeOutCubicBezier(p);
            const distEm = (cfg.rise.distancePx / 16) * (1 - eased);
            const blurEm = (1 / 16) * (1 - eased);
            el.style.display = /\n/.test(el.textContent ?? '') ? 'inline' : 'inline-block';
            el.style.opacity = eased.toFixed(3);
            el.style.transform = `translate3d(0, ${distEm.toFixed(4)}em, 0)`;
            el.style.filter = blurEm > 0.002 ? `blur(${blurEm.toFixed(4)}em)` : '';
          }
          continue;
        }

        if (eff === 'soft-edge') {
          const edge = Math.max(1, cfg.softEdge.edge);
          const d = Math.max(0, front - absStart);
          const alpha = Math.min(1, d / edge);
          const u = Math.min(1, d / (2.4 * edge));
          const mix = (cfg.softEdge.tint / 100) * (1 - u * u);
          if (alpha < 0.999 || mix > 0.01) allFinished = false;

          el.style.opacity = alpha < 0.999 ? alpha.toFixed(3) : '';
          if (mix > 0.01) {
            const h = 300 + cfg.softEdge.hueSpread * (0.5 - u);
            const L = dark ? 0.8 : 0.62;
            const C = dark ? 0.15 : 0.21;
            el.style.color = `color-mix(in oklab, currentColor, oklch(${L} ${C} ${h.toFixed(1)}) ${(mix * 100).toFixed(1)}%)`;
          } else {
            el.style.color = '';
          }
          continue;
        }

        if (eff === 'decode') {
          const tail = Math.max(1, cfg.decode.tail);
          const d = front - absStart;
          const ch = el.textContent ?? '';
          if (d >= 0 && d <= tail && !/\s/.test(ch)) {
            allFinished = false;
            const t = Math.min(1, d / tail);
            const h = 300 + 120 * (0.5 - t);
            const L = dark ? 0.8 : 0.62;
            const C = dark ? 0.15 : 0.21;
            const op = (cfg.decode.strength / 100) * (0.55 + 0.45 * t);
            const tick = Math.floor(nowMs / Math.max(16, cfg.decode.flickerMs));
            el.classList.add('tobi-decode-ch');
            el.dataset.decode = pickStandIn(ch, absStart, tick);
            el.style.color = 'transparent';
            el.style.setProperty(
              '--tobi-decode-color',
              `oklch(${L} ${C} ${h.toFixed(1)} / ${(op * 100).toFixed(1)}%)`,
            );
          } else {
            if (d < 0) allFinished = false;
            el.classList.remove('tobi-decode-ch');
            delete el.dataset.decode;
            el.style.color = '';
          }
          continue;
        }

        if (eff === 'pixel-trail') {
          const widthChars = Math.max(1, cfg.pixelTrail.width);
          const fineWidth = Math.ceil(widthChars / 2);
          const totalTail = widthChars + fineWidth;
          const d = front - absStart;
          const ch = el.textContent ?? '';
          const pAge = Math.max(0, age);

          if (d >= 0 && d <= totalTail && !/\s/.test(ch)) {
            allFinished = false;
            el.style.color = 'transparent';
            if (pixelCtx && containerRect && computedStyle) {
              const rect = el.getBoundingClientRect();
              const x = (rect.left - containerRect.left) / (viewScale || 1);
              const y = (rect.top - containerRect.top) / (viewScale || 1);
              const fontSizePx = parseFloat(computedStyle.fontSize) || 14;
              const font = `${computedStyle.fontWeight} ${fontSizePx}px ${computedStyle.fontFamily}`;
              const ink = computedStyle.color || '#141414';
              const scale = Math.max(1, dpr * (viewScale || 1));
              const coarseDevPx = Math.max(2, Math.round(cfg.pixelTrail.pixelPx * scale));
              const fineDevPx = Math.max(2, Math.round(coarseDevPx / 2));
              const activeDevPx = d <= widthChars ? coarseDevPx : fineDevPx;
              const blockCss = activeDevPx / scale;

              const sample = samplePixelGlyph(ch, font, blockCss, fontSizePx);
              if (sample && sample.solidCells.length > 0) {
                const cssW = rect.width / (viewScale || 1);
                const cssH = rect.height / (viewScale || 1);
                const cellW = cssW / sample.cols;
                const yTop = y + Math.max(0, (cssH - sample.height) / 2);

                pixelCtx.fillStyle = ink;
                pixelCtx.globalAlpha = Math.max(0.05, Math.min(1, cfg.pixelTrail.tone / 100));
                for (let ci = 0; ci < sample.solidCells.length; ci += 1) {
                  const [cIdx, rIdx] = sample.solidCells[ci];
                  const bx = Math.round((x + cIdx * cellW) * scale) / scale;
                  const by = Math.round((yTop + rIdx * blockCss) * scale) / scale;
                  pixelCtx.fillRect(bx, by, blockCss, blockCss);
                }

                const particleCount = cfg.pixelTrail.particles;
                if (particleCount > 0 && pAge <= 240) {
                  const pFrac = easeOutCubicBezier(pAge / 240);
                  const sizeFactor = pFrac < 0.5 ? 1 : pFrac < 0.85 ? 0.5 : 0;
                  if (sizeFactor > 0) {
                    pixelCtx.globalAlpha = 1;
                    for (let pi = 0; pi < particleCount; pi += 1) {
                      const h = hashPosTick(absStart + 17, pi + 3);
                      const cell = sample.solidCells[h % sample.solidCells.length];
                      const backBlocks = 2 + ((h >> 4) % 4);
                      const upBlocks = 1 + ((h >> 8) % 3);
                      const px =
                        Math.round((x + cell[0] * cellW - backBlocks * blockCss * pFrac) * scale) /
                        scale;
                      const py =
                        Math.round((yTop + cell[1] * blockCss - upBlocks * blockCss * pFrac) * scale) /
                        scale;
                      const s = Math.max(1 / scale, blockCss * sizeFactor);
                      pixelCtx.fillRect(px, py, s, s);
                    }
                  }
                }
              }
            }
          } else {
            if (d < 0) allFinished = false;
            el.style.color = '';
          }
        }
      }

      if (allFinished && unsubscribe) {
        unsubscribed = true;
        unsubscribe();
        unsubscribe = null;
      }
    });

    return () => {
      unsubscribed = true;
      if (unsubscribe) {
        unsubscribe();
        unsubscribe = null;
      }
    };
  }, [ctx.settled, ctx.replayNonce, text]);

  if (ctx.settled || !text) {
    return (
      <span className={cx(preserveWhitespace && 'whitespace-pre-wrap', className)}>
        {text}
      </span>
    );
  }

  return (
    <span
      ref={containerRef}
      className={cx(
        'relative',
        preserveWhitespace && 'whitespace-pre-wrap',
        className,
      )}
    >
      {localUnits.map((u) => (
        <span
          key={startOffset + u.start}
          ref={(el) => {
            if (el) spanRefs.current.set(u.start, el);
            else spanRefs.current.delete(u.start);
          }}
        >
          {u.text}
        </span>
      ))}
      {!reducedMotion && ctx.effect === 'pixel-trail' && (
        <canvas
          ref={canvasRef}
          aria-hidden="true"
          style={{ imageRendering: 'pixelated' }}
          className="pointer-events-none absolute inset-0 h-full w-full"
        />
      )}
    </span>
  );
});
