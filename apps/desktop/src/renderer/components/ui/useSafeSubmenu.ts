/**
 * useSafeSubmenu — safe-triangle + pointer-velocity intent state machine
 * for cascading submenus with keyboard Arrow/Escape navigation.
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import {
  isPointInSafeTriangle,
  isPointerMovingFast,
  isTouchHoverNone,
  recordPointerSample,
  SWAP_DWELL_MS,
  type Point,
} from './hoverIntent';

/**
 * Safe-triangle + 90ms pointer-velocity intent state for cascading submenus (#002, #025).
 *
 * Keeps a cascading submenu open while the pointer travels diagonally through the
 * safe triangle, swaps cleanly after `swapDwellMs` (60ms) once the pointer slows down
 * on a sibling row, plays a 120ms exit fade, and supports keyboard Arrow/Escape keys.
 */
export function useSafeSubmenu(options?: {
  openDelay?: number;
  closeDelay?: number;
  swapDwellMs?: number;
  exitDurationMs?: number;
  safeWindow?: number;
}) {
  const openDelay = options?.openDelay ?? 200;
  const closeDelay = options?.closeDelay ?? 300;
  const swapDwellMs = options?.swapDwellMs ?? SWAP_DWELL_MS;
  const exitDurationMs = options?.exitDurationMs ?? 140;
  const safeWindow = options?.safeWindow ?? 900;

  const [openState, setOpenState] = useState(false);
  const [rendered, setRendered] = useState(false);
  const openRef = useRef(false);
  const triggerRef = useRef<HTMLDivElement>(null);
  const submenuRef = useRef<HTMLDivElement>(null);
  const anchorRef = useRef<Point | null>(null);

  const openTimerRef = useRef<number | null>(null);
  const closeTimerRef = useRef<number | null>(null);
  const safeTimerRef = useRef<number | null>(null);
  const dwellTimerRef = useRef<number | null>(null);
  const exitTimerRef = useRef<number | null>(null);

  const clearActionTimers = useCallback(() => {
    if (openTimerRef.current !== null) {
      window.clearTimeout(openTimerRef.current);
      openTimerRef.current = null;
    }
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    if (safeTimerRef.current !== null) {
      window.clearTimeout(safeTimerRef.current);
      safeTimerRef.current = null;
    }
    if (dwellTimerRef.current !== null) {
      window.clearTimeout(dwellTimerRef.current);
      dwellTimerRef.current = null;
    }
  }, []);

  const clearExitTimer = useCallback(() => {
    if (exitTimerRef.current !== null) {
      window.clearTimeout(exitTimerRef.current);
      exitTimerRef.current = null;
    }
  }, []);

  const clearAllTimers = useCallback(() => {
    clearActionTimers();
    clearExitTimer();
  }, [clearActionTimers, clearExitTimer]);

  const openImmediately = useCallback(() => {
    clearAllTimers();
    openRef.current = true;
    setOpenState(true);
    setRendered(true);
  }, [clearAllTimers]);

  const closeWithFade = useCallback(() => {
    clearActionTimers();
    if (!openRef.current) return;
    openRef.current = false;
    setOpenState(false);
    clearExitTimer();
    exitTimerRef.current = window.setTimeout(() => {
      exitTimerRef.current = null;
      if (!openRef.current) {
        setRendered(false);
      }
    }, exitDurationMs);
  }, [clearActionTimers, clearExitTimer, exitDurationMs]);

  const setOpen = useCallback(
    (next: boolean | ((prev: boolean) => boolean)) => {
      const resolved = typeof next === 'function' ? next(openRef.current) : next;
      if (resolved) {
        openImmediately();
      } else {
        closeWithFade();
      }
    },
    [closeWithFade, openImmediately],
  );

  const cancelAll = useCallback(() => {
    clearAllTimers();
    openRef.current = false;
    anchorRef.current = null;
    setOpenState(false);
    setRendered(false);
  }, [clearAllTimers]);

  useEffect(() => clearAllTimers, [clearAllTimers]);

  const scheduleClose = useCallback(() => {
    if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null;
      closeWithFade();
    }, closeDelay);
  }, [closeDelay, closeWithFade]);

  const onTriggerEnter = useCallback(
    (e: ReactMouseEvent<HTMLDivElement>) => {
      recordPointerSample(e.clientX, e.clientY);
      anchorRef.current = { x: e.clientX, y: e.clientY };
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
      if (safeTimerRef.current !== null) {
        window.clearTimeout(safeTimerRef.current);
        safeTimerRef.current = null;
      }
      if (dwellTimerRef.current !== null) {
        window.clearTimeout(dwellTimerRef.current);
        dwellTimerRef.current = null;
      }
      if (isTouchHoverNone()) return;
      if (openRef.current) {
        clearExitTimer();
        setRendered(true);
        return;
      }
      if (openTimerRef.current !== null) window.clearTimeout(openTimerRef.current);
      openTimerRef.current = window.setTimeout(() => {
        openTimerRef.current = null;
        openImmediately();
      }, openDelay);
    },
    [clearExitTimer, openDelay, openImmediately],
  );

  const onTriggerMove = useCallback((e: ReactMouseEvent<HTMLDivElement>) => {
    recordPointerSample(e.clientX, e.clientY);
    anchorRef.current = { x: e.clientX, y: e.clientY };
  }, []);

  const onTriggerLeave = useCallback(() => {
    if (openTimerRef.current !== null) {
      window.clearTimeout(openTimerRef.current);
      openTimerRef.current = null;
    }
    if (openRef.current) {
      scheduleClose();
    }
  }, [scheduleClose]);

  const onSubmenuEnter = useCallback(() => {
    clearAllTimers();
    if (!openRef.current && rendered) {
      openRef.current = true;
      setOpenState(true);
    }
  }, [clearAllTimers, rendered]);

  const onSubmenuLeave = useCallback(() => {
    if (openRef.current) {
      scheduleClose();
    }
  }, [scheduleClose]);

  const handleSiblingPointer = useCallback(
    (e: ReactMouseEvent<HTMLElement>) => {
      recordPointerSample(e.clientX, e.clientY);
      if (openTimerRef.current !== null) {
        window.clearTimeout(openTimerRef.current);
        openTimerRef.current = null;
      }
      if (!openRef.current) return;

      const anchor = anchorRef.current;
      const trigEl = triggerRef.current;
      const subEl = submenuRef.current;
      if (!anchor || !trigEl || !subEl) {
        closeWithFade();
        return;
      }

      const trigRect = trigEl.getBoundingClientRect();
      const subRect = subEl.getBoundingClientRect();
      const opensLeft = subRect.left + subRect.width / 2 < trigRect.left + trigRect.width / 2;
      const pt: Point = { x: e.clientX, y: e.clientY };

      if (isPointInSafeTriangle(pt, anchor, subRect, opensLeft, 8)) {
        if (closeTimerRef.current !== null) {
          window.clearTimeout(closeTimerRef.current);
          closeTimerRef.current = null;
        }
        if (safeTimerRef.current === null) {
          safeTimerRef.current = window.setTimeout(() => {
            safeTimerRef.current = null;
            closeWithFade();
          }, safeWindow);
        }
        if (dwellTimerRef.current !== null) {
          window.clearTimeout(dwellTimerRef.current);
          dwellTimerRef.current = null;
        }
        if (!isPointerMovingFast()) {
          dwellTimerRef.current = window.setTimeout(() => {
            dwellTimerRef.current = null;
            if (openRef.current && !isPointerMovingFast()) {
              closeWithFade();
            }
          }, swapDwellMs);
        }
        return;
      }

      closeWithFade();
    },
    [closeWithFade, safeWindow, swapDwellMs],
  );

  const onTriggerKeyDown = useCallback(
    (e: ReactKeyboardEvent<HTMLElement>, opensLeft = false) => {
      const openKey = opensLeft ? 'ArrowLeft' : 'ArrowRight';
      if (e.key !== openKey) return;
      e.preventDefault();
      e.stopPropagation();
      openImmediately();
      window.requestAnimationFrame(() => {
        submenuRef.current?.querySelector<HTMLElement>('[role="menuitem"], button')?.focus();
      });
    },
    [openImmediately],
  );

  const onSubmenuKeyDown = useCallback(
    (e: ReactKeyboardEvent<HTMLElement>, opensLeft = false) => {
      const closeKey = opensLeft ? 'ArrowRight' : 'ArrowLeft';
      if (e.key !== closeKey && e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      cancelAll();
      triggerRef.current?.querySelector<HTMLElement>('[role="menuitem"], button')?.focus();
    },
    [cancelAll],
  );

  const triggerProps = useMemo(
    () => ({
      ref: triggerRef,
      onMouseEnter: onTriggerEnter,
      onMouseMove: onTriggerMove,
      onMouseLeave: onTriggerLeave,
    }),
    [onTriggerEnter, onTriggerMove, onTriggerLeave],
  );

  const submenuProps = useMemo(
    () => ({
      ref: submenuRef,
      onMouseEnter: onSubmenuEnter,
      onMouseLeave: onSubmenuLeave,
    }),
    [onSubmenuEnter, onSubmenuLeave],
  );

  return useMemo(
    () => ({
      open: openState,
      rendered,
      closing: rendered && !openState,
      setOpen,
      cancelAll,
      onSiblingEnter: handleSiblingPointer,
      onSiblingMove: handleSiblingPointer,
      onTriggerKeyDown,
      onSubmenuKeyDown,
      triggerProps,
      submenuProps,
    }),
    [
      openState,
      rendered,
      setOpen,
      cancelAll,
      handleSiblingPointer,
      onTriggerKeyDown,
      onSubmenuKeyDown,
      triggerProps,
      submenuProps,
    ],
  );
}
