/**
 * Shared hover-intent clock, 90ms pointer velocity tracker, safe-triangle geometry,
 * single-active-overlay coordinator, and single-instance Label (Tooltip) store.
 */

export const POINTER_VELOCITY_WINDOW_MS = 90;
export const FAST_POINTER_PX_PER_MS = 0.1; // 10px in 100ms
export const SWAP_DWELL_MS = 60;

export const LABEL_OPEN_DELAY_MS = 500;
export const LABEL_WARM_WINDOW_MS = 400;
export const LABEL_EXIT_MS = 60;
export const LABEL_LONG_PRESS_MS = 480;
export const SHARED_TOOLTIP_ID = 'tobi-shared-tooltip';

export interface Point {
  x: number;
  y: number;
}

interface PointerSample extends Point {
  t: number;
}

const MAX_SAMPLES = 16;
const samples: PointerSample[] = [];
let pointerListenerAttached = false;

function ensurePointerListener(): void {
  if (pointerListenerAttached || typeof window === 'undefined') return;
  pointerListenerAttached = true;
  window.addEventListener(
    'pointermove',
    (e) => {
      if (e.pointerType === 'touch') return;
      recordPointerSample(e.clientX, e.clientY);
    },
    { passive: true },
  );
}

/** Record a pointer sample into the shared 90ms rolling velocity buffer. */
export function recordPointerSample(x: number, y: number, now = performance.now()): void {
  ensurePointerListener();
  const prev = samples[samples.length - 1];
  if (prev && now - prev.t < 4 && prev.x === x && prev.y === y) {
    return;
  }
  samples.push({ x, y, t: now });
  if (samples.length > MAX_SAMPLES) {
    samples.shift();
  }
}

/** Return the most recently recorded pointer coordinate, if any. */
export function getLastPointerPoint(): Point | null {
  ensurePointerListener();
  const last = samples[samples.length - 1];
  return last ? { x: last.x, y: last.y } : null;
}

/**
 * Compute average pointer speed (px/ms) over the last 90ms.
 * Returns 0 if the latest sample is older than 90ms (resting).
 */
export function getPointerVelocity(now = performance.now()): number {
  ensurePointerListener();
  if (samples.length < 2) return 0;
  const newest = samples[samples.length - 1];
  if (now - newest.t > POINTER_VELOCITY_WINDOW_MS) return 0;

  const cutoff = now - POINTER_VELOCITY_WINDOW_MS;
  let oldestIdx = samples.length - 1;
  while (oldestIdx > 0 && samples[oldestIdx - 1].t >= cutoff) {
    oldestIdx -= 1;
  }
  if (oldestIdx === samples.length - 1 && samples.length >= 2) {
    oldestIdx = samples.length - 2;
  }

  let totalDist = 0;
  for (let i = oldestIdx + 1; i < samples.length; i += 1) {
    const a = samples[i - 1];
    const b = samples[i];
    totalDist += Math.hypot(b.x - a.x, b.y - a.y);
  }
  const spanMs = Math.max(8, newest.t - samples[oldestIdx].t);
  return totalDist / spanMs;
}

export function isPointerMovingFast(now = performance.now()): boolean {
  return getPointerVelocity(now) > FAST_POINTER_PX_PER_MS;
}

function cross(o: Point, a: Point, b: Point): number {
  return (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
}

/** Check whether `pt` lies inside the safe triangle between `anchor` and the target panel edge. */
export function isPointInSafeTriangle(
  pt: Point,
  anchor: Point,
  targetRect: Pick<DOMRect, 'left' | 'right' | 'top' | 'bottom'>,
  opensLeft: boolean,
  padY = 8,
): boolean {
  const nearEdgeX = opensLeft ? targetRect.right : targetRect.left;
  const topCorner: Point = { x: nearEdgeX, y: targetRect.top - padY };
  const bottomCorner: Point = { x: nearEdgeX, y: targetRect.bottom + padY };
  const area2 = Math.abs(cross(anchor, topCorner, bottomCorner));
  if (area2 < 1) return false;
  const d1 = cross(anchor, topCorner, pt);
  const d2 = cross(topCorner, bottomCorner, pt);
  const d3 = cross(bottomCorner, anchor, pt);
  const hasNeg = d1 < 0 || d2 < 0 || d3 < 0;
  const hasPos = d1 > 0 || d2 > 0 || d3 > 0;
  return !(hasNeg && hasPos);
}

/** Detect coarse / no-hover primary input (`@media (hover: none)`). */
export function isTouchHoverNone(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return window.matchMedia('(hover: none)').matches;
}

// ---------------------------------------------------------------------------
// Single-active-overlay coordinator (one open overlay per kind at a time)
// ---------------------------------------------------------------------------
export type OverlayKind = 'label' | 'card' | 'preview';

const overlayRegistry: Record<OverlayKind, Map<string, () => void>> = {
  label: new Map(),
  card: new Map(),
  preview: new Map(),
};

export function registerOverlay(kind: OverlayKind, id: string, close: () => void): () => void {
  overlayRegistry[kind].set(id, close);
  return () => {
    if (overlayRegistry[kind].get(id) === close) {
      overlayRegistry[kind].delete(id);
    }
  };
}

export function unregisterOverlay(kind: OverlayKind, id: string): void {
  overlayRegistry[kind].delete(id);
}

export function announceOverlayOpen(kind: OverlayKind, activeId: string): void {
  for (const [id, close] of overlayRegistry[kind].entries()) {
    if (id !== activeId) {
      close();
    }
  }
}

// ---------------------------------------------------------------------------
// Single-instance Shared Tooltip (Label) Store
// ---------------------------------------------------------------------------
export interface TooltipRequest {
  id: string;
  text: string;
  anchorEl: HTMLElement;
  side: 'top' | 'bottom';
  maxWidth?: number;
  breakAll?: boolean;
}

export interface SharedTooltipState extends TooltipRequest {
  phase: 'entering' | 'open' | 'exiting';
  movedInPlace: boolean;
}

let tooltipState: SharedTooltipState | null = null;
let pendingOpenRequest: TooltipRequest | null = null;
let openTimerId: number | null = null;
let exitTimerId: number | null = null;
let lastTooltipClosedAt = -Infinity;
const listeners = new Set<() => void>();

function notifyTooltipListeners(): void {
  for (const listener of listeners) {
    listener();
  }
}

function clearOpenTimer(): void {
  if (openTimerId !== null) {
    window.clearTimeout(openTimerId);
    openTimerId = null;
  }
  pendingOpenRequest = null;
}

function clearExitTimer(): void {
  if (exitTimerId !== null) {
    window.clearTimeout(exitTimerId);
    exitTimerId = null;
  }
}

function activateTooltip(req: TooltipRequest): void {
  clearExitTimer();
  announceOverlayOpen('label', req.id);
  const hadVisible = tooltipState !== null;
  const movedInPlace = hadVisible && tooltipState!.id !== req.id;
  tooltipState = {
    ...req,
    phase: movedInPlace ? 'open' : hadVisible ? 'open' : 'entering',
    movedInPlace,
  };
  notifyTooltipListeners();
}

export function requestTooltipOpen(
  req: TooltipRequest,
  opts?: { immediate?: boolean },
): void {
  if (!req.text) return;
  clearOpenTimer();
  clearExitTimer();

  // If a label is currently showing (or within its 60ms exit), update in place at once.
  if (tooltipState !== null) {
    activateTooltip(req);
    return;
  }

  const isWarm =
    Boolean(opts?.immediate) ||
    performance.now() - lastTooltipClosedAt < LABEL_WARM_WINDOW_MS;
  if (isWarm) {
    activateTooltip(req);
    return;
  }

  pendingOpenRequest = req;
  openTimerId = window.setTimeout(() => {
    const next = pendingOpenRequest;
    openTimerId = null;
    pendingOpenRequest = null;
    if (next && next.anchorEl.isConnected) {
      activateTooltip(next);
    }
  }, LABEL_OPEN_DELAY_MS);
}

export function updateTooltipText(id: string, text: string): void {
  if (pendingOpenRequest && pendingOpenRequest.id === id) {
    pendingOpenRequest = { ...pendingOpenRequest, text };
  }
  if (tooltipState && tooltipState.id === id && tooltipState.text !== text) {
    if (!text) {
      requestTooltipClose(id, { immediate: true });
      return;
    }
    tooltipState = { ...tooltipState, text };
    notifyTooltipListeners();
  }
}

export function requestTooltipClose(
  id?: string,
  opts?: { immediate?: boolean },
): void {
  if (id !== undefined) {
    if (pendingOpenRequest?.id === id) {
      clearOpenTimer();
    }
    if (!tooltipState || tooltipState.id !== id) {
      return;
    }
  } else {
    clearOpenTimer();
  }

  if (!tooltipState) return;
  clearExitTimer();
  lastTooltipClosedAt = performance.now();

  if (opts?.immediate) {
    tooltipState = null;
    notifyTooltipListeners();
    return;
  }

  if (tooltipState.phase !== 'exiting') {
    tooltipState = { ...tooltipState, phase: 'exiting', movedInPlace: false };
    notifyTooltipListeners();
  }

  exitTimerId = window.setTimeout(() => {
    exitTimerId = null;
    if (tooltipState && tooltipState.phase === 'exiting') {
      tooltipState = null;
      notifyTooltipListeners();
    }
  }, LABEL_EXIT_MS);
}

export function subscribeTooltipStore(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getTooltipSnapshot(): SharedTooltipState | null {
  return tooltipState;
}
