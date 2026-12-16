/**
 * ToastRings — leading icon/status tiles rendered inside `ToastHost`,
 * including the rAF-animated `CountdownRing`, spinning `ProgressRing`, and
 * semantic `ToastIconTile`.
 */
import { useEffect, useRef, useState } from 'react';
import type { ToastEntry } from './feedbackTypes';
import { Icon, cx } from './primitives';

/** Circular countdown timer ring shown on actionable undo/restore toasts. */
export function CountdownRing({
  durationMs,
  paused,
  createdAt,
}: {
  durationMs: number;
  paused: boolean;
  createdAt: number;
}) {
  const [remainingMs, setRemainingMs] = useState(durationMs);
  const lastTickRef = useRef<number>(performance.now());
  const remainingRef = useRef<number>(durationMs);

  useEffect(() => {
    remainingRef.current = durationMs;
    lastTickRef.current = performance.now();
    setRemainingMs(durationMs);
  }, [durationMs, createdAt]);

  useEffect(() => {
    if (paused) {
      lastTickRef.current = performance.now();
      return undefined;
    }
    lastTickRef.current = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      const dt = Math.max(0, now - lastTickRef.current);
      lastTickRef.current = now;
      const next = Math.max(0, remainingRef.current - dt);
      remainingRef.current = next;
      setRemainingMs(next);
      if (next > 0) raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [paused, durationMs, createdAt]);

  const radius = 8.5;
  const circumference = 2 * Math.PI * radius;
  const ratio = durationMs > 0 ? Math.max(0, Math.min(1, remainingMs / durationMs)) : 0;
  const dashOffset = circumference * (1 - ratio);
  const secs = Math.max(1, Math.ceil(remainingMs / 1000));

  return (
    <span className="relative inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary-container/70 text-primary">
      <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" className="-rotate-90">
        <circle
          cx="10"
          cy="10"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.18"
          strokeWidth="1.75"
        />
        <circle
          cx="10"
          cy="10"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
        />
      </svg>
      <span className="absolute inset-0 flex items-center justify-center font-label text-[9px] font-semibold leading-none tabular-nums">
        {secs}
      </span>
    </span>
  );
}

/** Indeterminate spinner ring shown while a progress toast is running. */
export function ProgressRing() {
  return (
    <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary-container/70 text-primary">
      <svg
        width="15"
        height="15"
        viewBox="0 0 16 16"
        aria-hidden="true"
        className="tobi-spinner-ring"
      >
        <circle
          cx="8"
          cy="8"
          r="6"
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.18"
          strokeWidth="1.75"
        />
        <circle
          cx="8"
          cy="8"
          r="6"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeDasharray="24 14"
        />
      </svg>
    </span>
  );
}

/** Leading status tile selecting CountdownRing, ProgressRing, or semantic Icon. */
export function ToastIconTile({
  entry,
  paused,
  animClass,
}: {
  entry: ToastEntry;
  paused: boolean;
  animClass?: string;
}) {
  if (entry.kind === 'action' && entry.action) {
    return (
      <span className={animClass}>
        <CountdownRing
          durationMs={entry.durationMs}
          paused={paused}
          createdAt={entry.createdAt}
        />
      </span>
    );
  }
  if (entry.kind === 'progress' && entry.progressStatus === 'running') {
    return (
      <span className={animClass}>
        <ProgressRing />
      </span>
    );
  }
  const toneClass =
    entry.tone === 'error'
      ? 'bg-error-container text-error'
      : entry.tone === 'info'
        ? 'bg-primary-container text-primary'
        : 'bg-diff-add-bg text-diff-add';
  const iconName =
    entry.icon ??
    (entry.tone === 'error' ? 'error_outline' : entry.tone === 'info' ? 'info' : 'check');

  return (
    <span
      className={cx(
        'inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md',
        toneClass,
        animClass,
      )}
    >
      <Icon name={iconName} size={14} />
    </span>
  );
}
