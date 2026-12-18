/**
 * Single shared `requestAnimationFrame` engine, system scrollbar probe,
 * shared `ResizeObserver`, and programmatic smooth-scroll controller.
 *
 * Keeps native browser scrolling (wheel, momentum, keyboard, touch, anchor,
 * selection) completely untouched while synchronizing thin overlay thumbs.
 */
import type { ScrollAreaVariant, ScrollAxis, ScrollbarMode } from './types';

export interface AxisState {
  lastScrollPos: number;
  lastScrollSize: number;
  lastClientSize: number;
  lastTargetLen: number;
  curLen: number;
  initialized: boolean;
  visible: boolean;
  hovered: boolean;
  dragging: boolean;
  isStuck: boolean;
  maxScroll: number;
  maxTravel: number;
  trackLen: number;
  pos: number;
  hideTimer: number | null;
}

export interface ScrollController {
  id: number;
  viewport: HTMLElement;
  axis: ScrollAxis;
  variant: ScrollAreaVariant;
  stickyHorizontal: boolean;
  stickyHostEl: HTMLElement | null;
  yHitzone: HTMLElement | null;
  yThumb: HTMLElement | null;
  xHitzone: HTMLElement | null;
  xThumb: HTMLElement | null;
  y: AxisState;
  x: AxisState;
  needsSync: boolean;
  lastClientRectY: number;
  onYMetricChange?: (metrics: {
    hasOverflow: boolean;
    visible: boolean;
    dragging: boolean;
    ratio: number;
    thumbCenterClientY: number;
    trackRect: DOMRect | null;
  }) => void;
  onScrollUpdate?: () => void;
}

interface ActiveScrollAnim {
  el: HTMLElement;
  axis: 'y' | 'x';
  startPos: number;
  targetPos: number;
  startTime: number;
  duration: number;
  cleanup: () => void;
}

// ---------------------------------------------------------------------------
// Environment probes & media helpers
// ---------------------------------------------------------------------------

let cachedMode: ScrollbarMode | null = null;
const modeListeners = new Set<(mode: ScrollbarMode) => void>();
let resizeProbeTimer: number | null = null;
let modeHooksBound = false;

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return Boolean(window.matchMedia('(prefers-reduced-motion: reduce)')?.matches);
}

export function isTouchEnvironment(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return Boolean(window.matchMedia('(hover: none), (pointer: coarse)')?.matches);
}

export function measureSystemScrollbarMode(): ScrollbarMode {
  if (typeof document === 'undefined' || !document.body) return 'overlay';
  const probe = document.createElement('div');
  probe.setAttribute('aria-hidden', 'true');
  probe.style.cssText =
    'position:fixed;top:-9999px;left:-9999px;width:100px;height:100px;overflow:scroll;visibility:hidden;pointer-events:none;scrollbar-width:auto;';
  document.body.appendChild(probe);
  const widthDiff = probe.offsetWidth - probe.clientWidth;
  probe.remove();
  return widthDiff > 0 ? 'classic' : 'overlay';
}

function refreshSystemScrollbarMode(): void {
  const next = measureSystemScrollbarMode();
  if (cachedMode !== next) {
    cachedMode = next;
    for (const fn of modeListeners) fn(next);
    wakeAllControllers();
  }
}

function bindModeHooks(): void {
  if (modeHooksBound || typeof window === 'undefined') return;
  modeHooksBound = true;
  window.addEventListener('focus', refreshSystemScrollbarMode, { passive: true });
  window.addEventListener(
    'resize',
    () => {
      if (resizeProbeTimer !== null) window.clearTimeout(resizeProbeTimer);
      resizeProbeTimer = window.setTimeout(() => {
        resizeProbeTimer = null;
        refreshSystemScrollbarMode();
      }, 150);
    },
    { passive: true },
  );
}

export function getScrollbarMode(): ScrollbarMode {
  if (cachedMode === null) {
    cachedMode = measureSystemScrollbarMode();
    bindModeHooks();
  }
  return cachedMode;
}

export function subscribeScrollbarMode(listener: (mode: ScrollbarMode) => void): () => void {
  modeListeners.add(listener);
  bindModeHooks();
  return () => {
    modeListeners.delete(listener);
  };
}

// ---------------------------------------------------------------------------
// Single shared rAF loop & ResizeObserver
// ---------------------------------------------------------------------------

let nextControllerId = 1;
const controllers = new Set<ScrollController>();
const animations = new Map<HTMLElement, ActiveScrollAnim>();
let rafId: number | null = null;
let lastFrameTime = 0;

let sharedResizeObserver: ResizeObserver | null = null;
const observedElements = new Map<Element, ScrollController>();

function ensureResizeObserver(): ResizeObserver | null {
  if (typeof ResizeObserver === 'undefined') return null;
  if (!sharedResizeObserver) {
    sharedResizeObserver = new ResizeObserver((entries) => {
      let woke = false;
      for (const entry of entries) {
        const ctrl = observedElements.get(entry.target);
        if (ctrl) {
          ctrl.needsSync = true;
          woke = true;
        }
      }
      if (woke) ensureRaf();
    });
  }
  return sharedResizeObserver;
}

export function createAxisState(): AxisState {
  return {
    lastScrollPos: -1,
    lastScrollSize: -1,
    lastClientSize: -1,
    lastTargetLen: 0,
    curLen: 0,
    initialized: false,
    visible: false,
    hovered: false,
    dragging: false,
    isStuck: false,
    maxScroll: 0,
    maxTravel: 0,
    trackLen: 0,
    pos: 0,
    hideTimer: null,
  };
}

export function createScrollController(
  viewport: HTMLElement,
  opts: {
    axis: ScrollAxis;
    variant: ScrollAreaVariant;
    stickyHorizontal: boolean;
  },
): ScrollController {
  return {
    id: nextControllerId++,
    viewport,
    axis: opts.axis,
    variant: opts.variant,
    stickyHorizontal: opts.stickyHorizontal,
    stickyHostEl: null,
    yHitzone: null,
    yThumb: null,
    xHitzone: null,
    xThumb: null,
    y: createAxisState(),
    x: createAxisState(),
    needsSync: true,
    lastClientRectY: 0,
  };
}

export function registerScrollController(ctrl: ScrollController): void {
  controllers.add(ctrl);
  const ro = ensureResizeObserver();
  if (ro) {
    observedElements.set(ctrl.viewport, ctrl);
    ro.observe(ctrl.viewport);
    const firstChild = ctrl.viewport.firstElementChild;
    if (firstChild) {
      observedElements.set(firstChild, ctrl);
      ro.observe(firstChild);
    }
  }
  ctrl.needsSync = true;
  ensureRaf();
}

export function unregisterScrollController(ctrl: ScrollController): void {
  controllers.delete(ctrl);
  if (ctrl.y.hideTimer !== null) window.clearTimeout(ctrl.y.hideTimer);
  if (ctrl.x.hideTimer !== null) window.clearTimeout(ctrl.x.hideTimer);
  const anim = animations.get(ctrl.viewport);
  if (anim) {
    anim.cleanup();
    animations.delete(ctrl.viewport);
  }
  if (sharedResizeObserver) {
    for (const [el, owner] of observedElements) {
      if (owner === ctrl) {
        sharedResizeObserver.unobserve(el);
        observedElements.delete(el);
      }
    }
  }
  if (controllers.size === 0 && animations.size === 0 && rafId !== null) {
    if (typeof window !== 'undefined') window.cancelAnimationFrame(rafId);
    rafId = null;
  }
}

export function wakeScrollController(ctrl: ScrollController): void {
  ctrl.needsSync = true;
  ensureRaf();
}

export function wakeAllControllers(): void {
  for (const ctrl of controllers) ctrl.needsSync = true;
  ensureRaf();
}

export function refreshObservedChildren(ctrl: ScrollController): void {
  const ro = ensureResizeObserver();
  if (!ro) return;
  const firstChild = ctrl.viewport.firstElementChild;
  if (firstChild && !observedElements.has(firstChild)) {
    observedElements.set(firstChild, ctrl);
    ro.observe(firstChild);
  }
}

// ---------------------------------------------------------------------------
// Programmatic smooth scroll animation (260ms track page / 420ms search jump)
// ---------------------------------------------------------------------------

export function cancelScrollAnimation(el: HTMLElement): void {
  const active = animations.get(el);
  if (active) {
    active.cleanup();
    animations.delete(el);
  }
}

export function animateScrollTo(
  el: HTMLElement,
  axis: 'y' | 'x',
  rawTargetPx: number,
  durationMs: number,
): void {
  cancelScrollAnimation(el);
  const maxPos =
    axis === 'y'
      ? Math.max(0, el.scrollHeight - el.clientHeight)
      : Math.max(0, el.scrollWidth - el.clientWidth);
  const targetPos = Math.max(0, Math.min(maxPos, rawTargetPx));

  if (prefersReducedMotion() || durationMs <= 0) {
    if (axis === 'y') el.scrollTop = targetPos;
    else el.scrollLeft = targetPos;
    return;
  }

  const startPos = axis === 'y' ? el.scrollTop : el.scrollLeft;
  if (Math.abs(targetPos - startPos) < 1) {
    if (axis === 'y') el.scrollTop = targetPos;
    else el.scrollLeft = targetPos;
    return;
  }

  const cancel = () => cancelScrollAnimation(el);
  el.addEventListener('wheel', cancel, { passive: true, once: true });
  el.addEventListener('touchstart', cancel, { passive: true, once: true });

  animations.set(el, {
    el,
    axis,
    startPos,
    targetPos,
    startTime: performance.now(),
    duration: durationMs,
    cleanup: () => {
      el.removeEventListener('wheel', cancel);
      el.removeEventListener('touchstart', cancel);
    },
  });
  ensureRaf();
}

// ---------------------------------------------------------------------------
// Sticky wide-content ancestor detection (Section 4)
// ---------------------------------------------------------------------------

function findVerticalScrollAncestor(el: HTMLElement): HTMLElement | null {
  let cur = el.parentElement;
  while (cur) {
    const oy = getComputedStyle(cur).overflowY;
    if ((oy === 'auto' || oy === 'scroll') && cur.scrollHeight > cur.clientHeight + 1) {
      return cur;
    }
    cur = cur.parentElement;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Axis frame update
// ---------------------------------------------------------------------------

function scheduleOverlayHide(
  ctrl: ScrollController,
  state: AxisState,
  hitzone: HTMLElement,
): void {
  if (state.hideTimer !== null) window.clearTimeout(state.hideTimer);
  state.hideTimer = window.setTimeout(() => {
    state.hideTimer = null;
    if (!state.hovered && !state.dragging) {
      state.visible = false;
      hitzone.dataset.visible = 'false';
      if (ctrl.yHitzone === hitzone && ctrl.onYMetricChange) {
        ctrl.onYMetricChange({
          hasOverflow: state.lastScrollSize - state.lastClientSize > 1,
          visible: false,
          dragging: state.dragging,
          ratio: state.maxScroll > 0 ? state.lastScrollPos / state.maxScroll : 0,
          thumbCenterClientY: 0,
          trackRect: null,
        });
      }
    }
  }, 800);
}

function updateAxis(
  ctrl: ScrollController,
  dir: 'y' | 'x',
  dt: number,
  mode: ScrollbarMode,
  reduced: boolean,
): boolean {
  const isY = dir === 'y';
  const state = isY ? ctrl.y : ctrl.x;
  const hitzone = isY ? ctrl.yHitzone : ctrl.xHitzone;
  const thumb = isY ? ctrl.yThumb : ctrl.xThumb;
  if (!hitzone || !thumb) return false;

  const vp = ctrl.viewport;
  const scrollSize = isY ? vp.scrollHeight : vp.scrollWidth;
  const clientSize = isY ? vp.clientHeight : vp.clientWidth;
  const scrollPos = isY ? vp.scrollTop : vp.scrollLeft;

  const overflowing = scrollSize - clientSize > 1 && clientSize > 0;
  const trackLen = Math.max(0, clientSize - 6);
  const rawLen = overflowing && scrollSize > 0 ? (clientSize / scrollSize) * trackLen : 0;
  // Section 3: cap thumb at 40% of track, floor at 32px
  const targetLen = overflowing
    ? Math.max(Math.min(32, trackLen), Math.min(trackLen * 0.4, rawLen))
    : 0;

  const scrolled = state.initialized && Math.abs(scrollPos - state.lastScrollPos) > 0.25;
  const lengthChanged = Math.abs(targetLen - state.curLen) > 0.35;

  let needsMoreFrames = false;
  if (!state.initialized || reduced || !overflowing || state.curLen === 0) {
    state.curLen = targetLen;
  } else if (lengthChanged) {
    // Smooth easing ONLY when content/rules change thumb length: len += (target - len)*(1 - e^(-14 dt))
    const alpha = 1 - Math.exp(-14 * dt);
    state.curLen += (targetLen - state.curLen) * alpha;
    if (Math.abs(targetLen - state.curLen) <= 0.35) {
      state.curLen = targetLen;
    } else {
      needsMoreFrames = true;
    }
  } else {
    state.curLen = targetLen;
  }

  state.lastTargetLen = targetLen;
  state.lastScrollPos = scrollPos;
  state.lastScrollSize = scrollSize;
  state.lastClientSize = clientSize;
  state.initialized = true;
  state.trackLen = trackLen;

  const maxScroll = Math.max(0, scrollSize - clientSize);
  const maxTravel = Math.max(0, trackLen - state.curLen);
  state.maxScroll = maxScroll;
  state.maxTravel = maxTravel;
  const ratio = maxScroll > 0 ? Math.max(0, Math.min(1, scrollPos / maxScroll)) : 0;
  const pos = ratio * maxTravel;
  state.pos = pos;

  // Visibility state according to system probe setting (Section 2)
  if (!overflowing) {
    state.visible = false;
    if (state.hideTimer !== null) {
      window.clearTimeout(state.hideTimer);
      state.hideTimer = null;
    }
  } else if (mode === 'classic') {
    state.visible = true;
    if (state.hideTimer !== null) {
      window.clearTimeout(state.hideTimer);
      state.hideTimer = null;
    }
  } else {
    if (state.hovered || state.dragging) {
      state.visible = true;
      if (state.hideTimer !== null) {
        window.clearTimeout(state.hideTimer);
        state.hideTimer = null;
      }
    } else if (scrolled) {
      state.visible = true;
      scheduleOverlayHide(ctrl, state, hitzone);
    }
  }

  // Write DOM mutations (transform + size + attributes)
  if (isY) {
    thumb.style.height = `${state.curLen.toFixed(1)}px`;
    thumb.style.transform = `translate3d(0, ${pos.toFixed(2)}px, 0)`;
  } else {
    thumb.style.width = `${state.curLen.toFixed(1)}px`;
    thumb.style.transform = `translate3d(${pos.toFixed(2)}px, 0, 0)`;
    if (ctrl.stickyHorizontal && overflowing) {
      const anc = findVerticalScrollAncestor(vp);
      if (anc) {
        const vpRect = vp.getBoundingClientRect();
        const ancRect = anc.getBoundingClientRect();
        const stuck = vpRect.bottom > ancRect.bottom - 4 && vpRect.top < ancRect.bottom - 20;
        state.isStuck = stuck;
        hitzone.dataset.stuck = stuck ? 'true' : 'false';
      } else {
        state.isStuck = false;
        hitzone.dataset.stuck = 'false';
      }
    }
  }

  hitzone.dataset.mode = mode;
  hitzone.dataset.visible = state.visible ? 'true' : 'false';
  hitzone.dataset.hovered = state.hovered ? 'true' : 'false';
  hitzone.dataset.dragging = state.dragging ? 'true' : 'false';
  hitzone.style.pointerEvents = overflowing ? 'auto' : 'none';

  if (ctrl.stickyHostEl && !isY) {
    ctrl.stickyHostEl.style.display = overflowing ? 'block' : 'none';
  }

  if (isY && ctrl.onYMetricChange) {
    const trackRect = state.dragging || state.hovered ? hitzone.getBoundingClientRect() : null;
    const thumbCenterClientY = trackRect
      ? trackRect.top + 3 + pos + state.curLen / 2
      : 0;
    ctrl.onYMetricChange({
      hasOverflow: overflowing,
      visible: state.visible,
      dragging: state.dragging,
      ratio,
      thumbCenterClientY,
      trackRect,
    });
  }

  return needsMoreFrames;
}

// ---------------------------------------------------------------------------
// Frame runner
// ---------------------------------------------------------------------------

function ensureRaf(): void {
  if (rafId !== null || typeof window === 'undefined') return;
  lastFrameTime = performance.now();
  rafId = window.requestAnimationFrame(runFrame);
}

function runFrame(now: number): void {
  rafId = null;
  if (controllers.size === 0 && animations.size === 0) return;
  const dt = Math.min(0.05, Math.max(0.001, (now - lastFrameTime) / 1000));
  lastFrameTime = now;

  let keepRunning = false;
  const mode = getScrollbarMode();
  const reduced = prefersReducedMotion();

  // 1. Advance active programmatic scroll animations
  for (const [el, anim] of animations) {
    const elapsed = now - anim.startTime;
    const rawT = Math.min(1, elapsed / anim.duration);
    const eased = 1 - Math.pow(1 - rawT, 3);
    const nextPos = anim.startPos + (anim.targetPos - anim.startPos) * eased;
    if (anim.axis === 'y') el.scrollTop = nextPos;
    else el.scrollLeft = nextPos;

    if (rawT >= 1) {
      anim.cleanup();
      animations.delete(el);
    } else {
      keepRunning = true;
    }
  }

  // 2. Sync dirty or animating controllers
  for (const ctrl of controllers) {
    if (!ctrl.viewport.isConnected) continue;
    refreshObservedChildren(ctrl);

    const checkNeed = ctrl.needsSync || ctrl.y.dragging || ctrl.x.dragging;
    if (!checkNeed) continue;
    ctrl.needsSync = false;

    let ctrlNeedsMore = false;
    if (ctrl.axis === 'y' || ctrl.axis === 'both') {
      if (updateAxis(ctrl, 'y', dt, mode, reduced)) ctrlNeedsMore = true;
    }
    if (ctrl.axis === 'x' || ctrl.axis === 'both') {
      if (updateAxis(ctrl, 'x', dt, mode, reduced)) ctrlNeedsMore = true;
    }
    ctrl.onScrollUpdate?.();
    if (ctrlNeedsMore) {
      ctrl.needsSync = true;
      keepRunning = true;
    }
  }

  if (keepRunning) {
    rafId = window.requestAnimationFrame(runFrame);
  }
}

export function onStickyAncestorScroll(ctrl: ScrollController): void {
  if (!ctrl.stickyHorizontal) return;
  ctrl.needsSync = true;
  ensureRaf();
}
