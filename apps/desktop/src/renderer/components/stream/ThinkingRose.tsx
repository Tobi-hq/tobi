/**
 * §1 Wait indicator (`ThinkingRose`): draws an `r = cos(3θ)` rhodonea rose
 * on a hi-DPI canvas paired with a shimmering "Thinking" label.
 */
import { memo, useEffect, useRef, useState } from 'react';
import { cx } from '../ui';
import { subscribeFrame, usePrefersReducedMotion } from './streamScheduler';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

interface Props {
  /** Whether we are currently waiting for streamed content. */
  active: boolean;
  /** Accessible / displayed label beside the figure (default "Thinking"). */
  label?: string;
  /** Skip showing completely if dismissed within this window (ms, default 300). */
  skipWithinMs?: number;
  /** Font size in px for the label; the canvas renders at ~1.54x. */
  labelSizePx?: number;
  className?: string;
}

const LOGICAL_SIZE = 64;
const CENTER = 32;
const RADIUS = 26;
const TRAIL_RAD = 1.6;
const ANGULAR_SPEED = 2.0; // rad/s

// ---------------------------------------------------------------------------
// Canvas Drawing Helper
// ---------------------------------------------------------------------------

function drawRose(
  ctx: CanvasRenderingContext2D,
  inkColor: string,
  headTheta: number | null,
): void {
  ctx.clearRect(0, 0, LOGICAL_SIZE, LOGICAL_SIZE);

  ctx.save();
  ctx.strokeStyle = inkColor;
  ctx.globalAlpha = 0.18;
  ctx.lineWidth = 2.4;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.beginPath();
  const guideSteps = 180;
  for (let i = 0; i <= guideSteps; i += 1) {
    const theta = (i / guideSteps) * Math.PI;
    const r = RADIUS * Math.cos(3 * theta);
    const x = CENTER + r * Math.cos(theta);
    const y = CENTER + r * Math.sin(theta);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  ctx.stroke();

  if (headTheta !== null) {
    const segs = 44;
    ctx.lineCap = 'round';
    let prevX = 0;
    let prevY = 0;
    for (let i = 0; i <= segs; i += 1) {
      const s = i / segs;
      const theta = headTheta - (1 - s) * TRAIL_RAD;
      const r = RADIUS * Math.cos(3 * theta);
      const x = CENTER + r * Math.cos(theta);
      const y = CENTER + r * Math.sin(theta);
      if (i > 0) {
        ctx.globalAlpha = Math.pow(s, 1.8);
        ctx.lineWidth = 0.4 + 7 * Math.pow(s, 0.9);
        ctx.beginPath();
        ctx.moveTo(prevX, prevY);
        ctx.lineTo(x, y);
        ctx.stroke();
      }
      prevX = x;
      prevY = y;
    }
  }
  ctx.restore();
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/**
 * Animated wait indicator: `r = cos(3θ)` rose on a hi-DPI canvas paired with a
 * shimmering label. Skips if dismissed within `skipWithinMs`.
 */
export const ThinkingRose = memo(function ThinkingRose({
  active,
  label = 'Thinking',
  skipWithinMs = 300,
  labelSizePx = 13,
  className,
}: Props) {
  const reducedMotion = usePrefersReducedMotion();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const startMsRef = useRef<number | null>(null);
  const [phase, setPhase] = useState<'hidden' | 'in' | 'out'>(() =>
    skipWithinMs <= 0 && active ? 'in' : 'hidden',
  );

  useEffect(() => {
    if (active) {
      if (skipWithinMs <= 0) {
        setPhase('in');
        return undefined;
      }
      const id = window.setTimeout(() => {
        setPhase('in');
      }, skipWithinMs);
      return () => window.clearTimeout(id);
    }

    setPhase((prev) => (prev === 'in' ? 'out' : 'hidden'));
    const outTimer = window.setTimeout(() => {
      setPhase((prev) => (prev === 'out' ? 'hidden' : prev));
    }, 210);
    return () => window.clearTimeout(outTimer);
  }, [active, skipWithinMs]);

  useEffect(() => {
    if (phase === 'hidden') return undefined;
    const canvas = canvasRef.current;
    if (!canvas) return undefined;

    const dpr = Math.max(2, Math.min(3, Math.ceil(window.devicePixelRatio || 2)));
    canvas.width = LOGICAL_SIZE * dpr;
    canvas.height = LOGICAL_SIZE * dpr;
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;

    const paintStatic = () => {
      const ink = window.getComputedStyle(canvas).color || '#141414';
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawRose(ctx, ink, null);
    };

    if (reducedMotion) {
      paintStatic();
      return undefined;
    }

    startMsRef.current = null;
    return subscribeFrame((nowMs) => {
      if (startMsRef.current === null) startMsRef.current = nowMs;
      const elapsedSec = (nowMs - startMsRef.current) / 1000;
      const ink = window.getComputedStyle(canvas).color || '#141414';
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawRose(ctx, ink, elapsedSec * ANGULAR_SPEED);
    });
  }, [phase, reducedMotion]);

  if (phase === 'hidden') return null;

  const boxPx = Math.round(labelSizePx * 1.54);

  return (
    <div
      role="status"
      aria-live="polite"
      className={cx(
        'inline-flex items-center gap-2 text-on-surface select-none',
        phase === 'in' ? 'tobi-wait-enter' : 'tobi-wait-exit',
        className,
      )}
    >
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        style={{ width: `${boxPx}px`, height: `${boxPx}px` }}
        className="shrink-0"
      />
      <span
        style={{ fontSize: `${labelSizePx}px`, lineHeight: 1.3 }}
        className={cx(
          'font-label font-medium text-on-surface-variant',
          !reducedMotion && 'tobi-thinking-shimmer',
        )}
      >
        {label}
      </span>
    </div>
  );
});
