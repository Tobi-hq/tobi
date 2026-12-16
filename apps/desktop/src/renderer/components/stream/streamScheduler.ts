/**
 * Shared frame-scheduler and reduced-motion/theme helpers for streaming effects.
 *
 * Uses a single page-wide `requestAnimationFrame` loop (active only while
 * subscribers exist) and a single shared `matchMedia` store for
 * `prefers-reduced-motion` so settled messages register zero listeners.
 */
import { useSyncExternalStore } from 'react';

export type FrameSubscriber = (nowMs: number, dtSec: number) => void;

// ---------------------------------------------------------------------------
// Shared rAF Frame Loop
// ---------------------------------------------------------------------------

const subscribers = new Set<FrameSubscriber>();
let rafId: number | null = null;
let lastFrameMs = 0;

function tick(nowMs: number): void {
  rafId = null;
  if (subscribers.size === 0) {
    lastFrameMs = 0;
    return;
  }
  const dtSec = lastFrameMs > 0 ? Math.min(0.1, Math.max(0, (nowMs - lastFrameMs) / 1000)) : 1 / 60;
  lastFrameMs = nowMs;

  // Snapshot subscribers so callbacks can safely unsubscribe inside a frame.
  for (const cb of Array.from(subscribers)) {
    cb(nowMs, dtSec);
  }

  if (subscribers.size > 0) {
    rafId = window.requestAnimationFrame(tick);
  } else {
    lastFrameMs = 0;
  }
}

/**
 * Subscribes to the single page-wide animation-frame loop.
 * Starts automatically on first subscriber and stops cleanly once 0 remain.
 */
export function subscribeFrame(cb: FrameSubscriber): () => void {
  subscribers.add(cb);
  if (rafId === null && typeof window !== 'undefined') {
    lastFrameMs = typeof performance !== 'undefined' ? performance.now() : Date.now();
    rafId = window.requestAnimationFrame(tick);
  }
  return () => {
    subscribers.delete(cb);
    if (subscribers.size === 0 && rafId !== null && typeof window !== 'undefined') {
      window.cancelAnimationFrame(rafId);
      rafId = null;
      lastFrameMs = 0;
    }
  };
}

// ---------------------------------------------------------------------------
// Shared Reduced-Motion Store
// ---------------------------------------------------------------------------

const reducedMotionListeners = new Set<() => void>();
let reducedMotionQuery: MediaQueryList | null = null;

function ensureReducedMotionQuery(): MediaQueryList | null {
  if (reducedMotionQuery) return reducedMotionQuery;
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return null;
  }
  reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  const notify = () => {
    for (const listener of reducedMotionListeners) listener();
  };
  if (typeof reducedMotionQuery.addEventListener === 'function') {
    reducedMotionQuery.addEventListener('change', notify);
  } else {
    reducedMotionQuery.addListener?.(notify);
  }
  return reducedMotionQuery;
}

function subscribeReducedMotion(cb: () => void): () => void {
  ensureReducedMotionQuery();
  reducedMotionListeners.add(cb);
  return () => {
    reducedMotionListeners.delete(cb);
  };
}

/** Returns the current `prefers-reduced-motion: reduce` state without subscribing. */
export function getReducedMotionSnapshot(): boolean {
  const mq = ensureReducedMotionQuery();
  return mq ? mq.matches : false;
}

function getReducedMotionServerSnapshot(): boolean {
  return false;
}

/**
 * Subscribes to `prefers-reduced-motion: reduce` via a single shared
 * `useSyncExternalStore` listener rather than per-component `useEffect`s.
 */
export function usePrefersReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeReducedMotion,
    getReducedMotionSnapshot,
    getReducedMotionServerSnapshot,
  );
}

/** Returns true when dark theme is active on `document.documentElement`. */
export function isDarkTheme(): boolean {
  if (typeof document === 'undefined') return false;
  return document.documentElement.classList.contains('dark');
}
