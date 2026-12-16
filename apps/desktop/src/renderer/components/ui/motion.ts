/**
 * Shared entrance/exit motion primitives, input origin & timing trackers,
 * interruptible presence lifecycle, background recession coordinator, and
 * list-stagger styling helpers.
 */
import { useEffect, useState, type CSSProperties } from 'react';

export interface ClickPoint {
  x: number;
  y: number;
}

let listenersInstalled = false;
let lastClickPoint: ClickPoint | null = null;
let lastClickAt = -Infinity;
let lastKeyDownAt = -Infinity;

function ensureInputTrackers(): void {
  if (listenersInstalled || typeof window === 'undefined') return;
  listenersInstalled = true;
  window.addEventListener(
    'pointerdown',
    (e) => {
      lastClickPoint = { x: e.clientX, y: e.clientY };
      lastClickAt = performance.now();
    },
    { capture: true, passive: true },
  );
  window.addEventListener(
    'keydown',
    () => {
      lastKeyDownAt = performance.now();
    },
    { capture: true, passive: true },
  );
}

if (typeof window !== 'undefined') {
  ensureInputTrackers();
}

/** Return the recent click point (within `maxAgeMs`, default 1500ms) for 2d click-origin previews. */
export function getLastClickPoint(maxAgeMs = 1500): ClickPoint | null {
  ensureInputTrackers();
  if (!lastClickPoint) return null;
  if (performance.now() - lastClickAt > maxAgeMs) return null;
  return lastClickPoint;
}

/** Elapsed ms since the last keydown event (used to skip 2c entrance if > 280ms after keypress). */
export function getMsSinceLastKeyDown(): number {
  ensureInputTrackers();
  if (lastKeyDownAt < 0) return Infinity;
  return performance.now() - lastKeyDownAt;
}

/** Clamp a viewport click point inside `rect` and format as CSS `transform-origin`. */
export function computeClampedOrigin(
  rect: Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>,
  pt: ClickPoint | null,
): string {
  if (!pt || rect.width <= 0 || rect.height <= 0) return 'center center';
  const ox = Math.min(Math.max(pt.x - rect.left, 0), rect.width);
  const oy = Math.min(Math.max(pt.y - rect.top, 0), rect.height);
  return `${Math.round(ox)}px ${Math.round(oy)}px`;
}

/** Check whether user prefers reduced motion. */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/**
 * Interruptible presence state machine (`entering` / `open` / `exiting`).
 *
 * Opening while `exiting` cancels unmount cleanly and transitions back in;
 * closing while `entering` interrupts immediately and unmounts after `exitMs`.
 */
export function useAnimatedPresence(
  open: boolean,
  exitMs = 150,
): { mounted: boolean; state: 'entering' | 'open' | 'exiting' } {
  const [mounted, setMounted] = useState(open);
  const [state, setState] = useState<'entering' | 'open' | 'exiting'>(
    open ? 'entering' : 'exiting',
  );

  useEffect(() => {
    if (open) {
      setMounted(true);
      setState('entering');
      return undefined;
    }
    if (!mounted) return undefined;
    setState('exiting');
    const timer = window.setTimeout(() => {
      setMounted(false);
    }, exitMs);
    return () => window.clearTimeout(timer);
  }, [open, exitMs, mounted]);

  return { mounted, state };
}

// ---------------------------------------------------------------------------
// Global background recession coordinator (Principle 1d)
// ---------------------------------------------------------------------------
let recedeCount = 0;

function syncRecedeAttribute(): void {
  if (typeof document === 'undefined') return;
  const stage = document.getElementById('tobi-app-stage');
  if (!stage) return;
  if (recedeCount > 0) {
    stage.setAttribute('data-receded', 'true');
  } else {
    stage.removeAttribute('data-receded');
  }
}

/** Apply reference-counted background recession (`scale(0.95) blur(4px)`) while `active` is true. */
export function useBackgroundRecede(active: boolean): void {
  useEffect(() => {
    if (!active) return undefined;
    recedeCount += 1;
    syncRecedeAttribute();
    return () => {
      recedeCount = Math.max(0, recedeCount - 1);
      syncRecedeAttribute();
    };
  }, [active]);
}

/**
 * Stagger CSS custom property for lists, grids, and cards (Preset 2h).
 * Capped at `cap` (default 8) so items 0..7 enter 30ms apart and the rest enter together.
 */
export function staggerStyle(index: number, cap = 8): CSSProperties {
  return { '--tobi-stagger-idx': Math.min(Math.max(0, index), cap) } as CSSProperties;
}

// ---------------------------------------------------------------------------
// Active Modal host registry (allows interactive toasts to bypass modal `inert`)
// ---------------------------------------------------------------------------
let activeModalHosts: HTMLElement[] = [];
const modalHostListeners = new Set<() => void>();

function notifyModalHostListeners(): void {
  modalHostListeners.forEach((fn) => fn());
}

/** Register a modal container element while mounted/open so interactive toasts can portal into it. */
export function useRegisterModalHost(
  active: boolean,
  elRef: { current: HTMLElement | null },
): void {
  useEffect(() => {
    if (!active) return undefined;
    const el = elRef.current;
    if (!el) return undefined;
    activeModalHosts = [...activeModalHosts.filter((h) => h !== el), el];
    notifyModalHostListeners();
    return () => {
      activeModalHosts = activeModalHosts.filter((h) => h !== el);
      notifyModalHostListeners();
    };
  }, [active, elRef]);
}

/** Subscribe to the topmost currently open modal host container, if any. */
export function useActiveModalHost(): HTMLElement | null {
  const [host, setHost] = useState<HTMLElement | null>(() =>
    activeModalHosts.length > 0 ? activeModalHosts[activeModalHosts.length - 1] : null,
  );

  useEffect(() => {
    const sync = () => {
      setHost(
        activeModalHosts.length > 0 ? activeModalHosts[activeModalHosts.length - 1] : null,
      );
    };
    modalHostListeners.add(sync);
    sync();
    return () => {
      modalHostListeners.delete(sync);
    };
  }, []);

  return host;
}
