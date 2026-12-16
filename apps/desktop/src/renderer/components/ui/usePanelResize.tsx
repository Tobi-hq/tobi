/**
 * usePanelResize — pointer-capture horizontal resize hook for LeftRail and
 * Inspector workbench panes with cross-instance width synchronization.
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from 'react';
/**
 * usePanelResize — pointer-capture horizontal resize hook for LeftRail and
 * Inspector workbench panes with cross-instance width synchronization.
 */
import { createPortal } from 'react-dom';

const PANEL_RESIZE_EVENT = 'tobi:panel-resize';

export const LEFT_RAIL_RESIZE_CONFIG = {
  storageKey: 'tobi.desktop.leftRailWidth.v1',
  defaultWidth: 264,
  minWidth: 200,
  maxWidth: 420,
  edge: 'right' as const,
  minRemainingCenter: 420,
};

/** Manage persisted horizontal panel width with pointer-capture drag support. */
export function usePanelResize({
  storageKey,
  defaultWidth,
  minWidth,
  maxWidth,
  edge,
  minRemainingCenter = 360,
}: {
  storageKey: string;
  defaultWidth: number;
  minWidth: number;
  maxWidth: number;
  edge: 'left' | 'right';
  minRemainingCenter?: number;
}) {
  const clamp = useCallback(
    (raw: number) => {
      const vwLimit =
        typeof window !== 'undefined'
          ? Math.max(minWidth, window.innerWidth - minRemainingCenter)
          : maxWidth;
      const upper = Math.min(maxWidth, vwLimit);
      return Math.round(Math.max(minWidth, Math.min(upper, raw)));
    },
    [maxWidth, minRemainingCenter, minWidth],
  );

  const [width, setWidth] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved >= minWidth) {
        return clamp(saved);
      }
    } catch {
      /* ignore storage errors */
    }
    return clamp(defaultWidth);
  });
  const [resizing, setResizing] = useState(false);
  const dragRef = useRef<{
    active: boolean;
    pointerId: number | null;
    startX: number;
    startWidth: number;
    latestWidth: number;
    target: HTMLElement | null;
  }>({
    active: false,
    pointerId: null,
    startX: 0,
    startWidth: defaultWidth,
    latestWidth: defaultWidth,
    target: null,
  });

  const persist = useCallback(
    (next: number) => {
      try {
        window.localStorage.setItem(storageKey, String(next));
      } catch {
        /* ignore storage errors */
      }
      if (typeof window !== 'undefined') {
        window.dispatchEvent(
          new CustomEvent<{ storageKey: string; width: number }>(PANEL_RESIZE_EVENT, {
            detail: { storageKey, width: next },
          }),
        );
      }
    },
    [storageKey],
  );

  const stopResize = useCallback(() => {
    const state = dragRef.current;
    if (!state.active) return;
    state.active = false;
    if (state.target && state.pointerId !== null) {
      try {
        if (state.target.hasPointerCapture?.(state.pointerId)) {
          state.target.releasePointerCapture(state.pointerId);
        }
      } catch {
        /* ignore release errors */
      }
    }
    state.pointerId = null;
    state.target = null;
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    persist(state.latestWidth);
    setResizing(false);
  }, [persist]);

  useEffect(() => {
    if (!resizing) return;
    const onStop = () => stopResize();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') stopResize();
    };
    window.addEventListener('pointerup', onStop, true);
    window.addEventListener('mouseup', onStop, true);
    window.addEventListener('blur', onStop);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointerup', onStop, true);
      window.removeEventListener('mouseup', onStop, true);
      window.removeEventListener('blur', onStop);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [resizing, stopResize]);

  useEffect(() => {
    const onWinResize = () => {
      setWidth((cur) => {
        const next = clamp(cur);
        return next === cur ? cur : next;
      });
    };
    const onPeerResize = (e: Event) => {
      const detail = (e as CustomEvent<{ storageKey: string; width: number }>).detail;
      if (!detail || detail.storageKey !== storageKey) return;
      const next = clamp(detail.width);
      dragRef.current.latestWidth = next;
      setWidth((cur) => (cur === next ? cur : next));
    };
    window.addEventListener('resize', onWinResize);
    window.addEventListener(PANEL_RESIZE_EVENT, onPeerResize);
    return () => {
      window.removeEventListener('resize', onWinResize);
      window.removeEventListener(PANEL_RESIZE_EVENT, onPeerResize);
      stopResize();
    };
  }, [clamp, stopResize, storageKey]);

  const onPointerDown = (e: ReactPointerEvent<HTMLElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const clampedStart = clamp(width);
    dragRef.current = {
      active: true,
      pointerId: e.pointerId,
      startX: e.clientX,
      startWidth: clampedStart,
      latestWidth: clampedStart,
      target: e.currentTarget,
    };
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* fallback to window listeners */
    }
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    setResizing(true);
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLElement>) => {
    const state = dragRef.current;
    if (!state.active) return;
    if ((e.buttons & 1) === 0) {
      stopResize();
      return;
    }
    const delta =
      edge === 'right' ? e.clientX - state.startX : state.startX - e.clientX;
    const next = clamp(state.startWidth + delta);
    state.latestWidth = next;
    setWidth(next);
  };

  const resetWidth = useCallback(() => {
    const next = clamp(defaultWidth);
    dragRef.current.latestWidth = next;
    setWidth(next);
    persist(next);
  }, [clamp, defaultWidth, persist]);

  return {
    width,
    resizing,
    resetWidth,
    handleProps: {
      onPointerDown,
      onPointerMove,
      onPointerUp: stopResize,
      onPointerCancel: stopResize,
      onLostPointerCapture: stopResize,
    },
  };
}

/** Full-viewport cursor/selection shield rendered while a panel resize is active. */
export function ResizeOverlay({ active }: { active: boolean }) {
  if (!active || typeof document === 'undefined') return null;
  return createPortal(
    <div
      aria-hidden="true"
      className="app-no-drag fixed inset-0 z-[95] cursor-col-resize select-none"
    />,
    document.body,
  );
}
