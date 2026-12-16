/**
 * useFontPreviewIntent — hover/focus dwell hook for live-previewing font
 * presets without flickering when moving rapidly across preset cards.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  SWAP_DWELL_MS,
  isPointerMovingFast,
  isTouchHoverNone,
  recordPointerSample,
} from '../ui';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const FONT_PREVIEW_OPEN_MS = 180;
const FONT_PREVIEW_GRACE_MS = 200;

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Manages delayed hover and immediate keyboard focus font preview state. */
export function useFontPreviewIntent() {
  const [previewId, setPreviewId] = useState<string | null>(null);
  const previewIdRef = useRef<string | null>(null);
  const openTimerRef = useRef<number | null>(null);
  const graceTimerRef = useRef<number | null>(null);
  const dwellTimerRef = useRef<number | null>(null);

  const clearTimers = useCallback(() => {
    if (openTimerRef.current !== null) {
      window.clearTimeout(openTimerRef.current);
      openTimerRef.current = null;
    }
    if (graceTimerRef.current !== null) {
      window.clearTimeout(graceTimerRef.current);
      graceTimerRef.current = null;
    }
    if (dwellTimerRef.current !== null) {
      window.clearTimeout(dwellTimerRef.current);
      dwellTimerRef.current = null;
    }
  }, []);

  useEffect(() => clearTimers, [clearTimers]);

  const setNow = useCallback((id: string | null) => {
    previewIdRef.current = id;
    setPreviewId(id);
  }, []);

  const scheduleSwap = useCallback(
    (id: string) => {
      if (dwellTimerRef.current !== null) window.clearTimeout(dwellTimerRef.current);
      dwellTimerRef.current = window.setTimeout(() => {
        dwellTimerRef.current = null;
        if (isPointerMovingFast()) {
          scheduleSwap(id);
          return;
        }
        setNow(id);
      }, SWAP_DWELL_MS);
    },
    [setNow],
  );

  const onEnter = useCallback(
    (id: string, x: number, y: number) => {
      recordPointerSample(x, y);
      if (isTouchHoverNone()) return;
      if (graceTimerRef.current !== null) {
        window.clearTimeout(graceTimerRef.current);
        graceTimerRef.current = null;
      }
      if (previewIdRef.current === id) return;
      if (previewIdRef.current === null) {
        if (openTimerRef.current !== null) window.clearTimeout(openTimerRef.current);
        openTimerRef.current = window.setTimeout(() => {
          openTimerRef.current = null;
          setNow(id);
        }, FONT_PREVIEW_OPEN_MS);
      } else {
        scheduleSwap(id);
      }
    },
    [scheduleSwap, setNow],
  );

  const onMove = useCallback(
    (id: string, x: number, y: number) => {
      recordPointerSample(x, y);
      if (isTouchHoverNone()) return;
      if (previewIdRef.current !== null && previewIdRef.current !== id) {
        scheduleSwap(id);
      }
    },
    [scheduleSwap],
  );

  const onLeave = useCallback(() => {
    if (openTimerRef.current !== null) {
      window.clearTimeout(openTimerRef.current);
      openTimerRef.current = null;
    }
    if (dwellTimerRef.current !== null) {
      window.clearTimeout(dwellTimerRef.current);
      dwellTimerRef.current = null;
    }
    if (previewIdRef.current === null) return;
    if (graceTimerRef.current !== null) window.clearTimeout(graceTimerRef.current);
    graceTimerRef.current = window.setTimeout(() => {
      graceTimerRef.current = null;
      setNow(null);
    }, FONT_PREVIEW_GRACE_MS);
  }, [setNow]);

  const onFocus = useCallback(
    (id: string) => {
      clearTimers();
      setNow(id);
    },
    [clearTimers, setNow],
  );

  return { previewId, onEnter, onMove, onLeave, onFocus };
}
