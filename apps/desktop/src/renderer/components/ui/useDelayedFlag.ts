/**
 * useDelayedFlag — delayed loading-visibility hook preventing sub-300ms spinner
 * flicker while guaranteeing a 500ms minimum display duration once shown.
 */
import { useEffect, useRef, useState } from 'react';

/**
 * Enforces the universal waiting rule: wait `delayMs` (300ms) before showing a
 * loader so fast responses never flicker, and once shown hold it for at least
 * `minDisplayMs` (500ms) so it never blinks for a single frame.
 */
export function useDelayedFlag(active: boolean, delayMs = 300, minDisplayMs = 500): boolean {
  const [visible, setVisible] = useState(false);
  const shownAtRef = useRef<number | null>(null);

  useEffect(() => {
    if (active) {
      if (visible) return undefined;
      if (delayMs <= 0) {
        shownAtRef.current = performance.now();
        setVisible(true);
        return undefined;
      }
      const timer = window.setTimeout(() => {
        shownAtRef.current = performance.now();
        setVisible(true);
      }, delayMs);
      return () => window.clearTimeout(timer);
    }

    if (!visible) {
      shownAtRef.current = null;
      return undefined;
    }

    const elapsed =
      shownAtRef.current === null ? minDisplayMs : performance.now() - shownAtRef.current;
    const remaining = Math.max(0, minDisplayMs - elapsed);
    if (remaining === 0) {
      shownAtRef.current = null;
      setVisible(false);
      return undefined;
    }
    const timer = window.setTimeout(() => {
      shownAtRef.current = null;
      setVisible(false);
    }, remaining);
    return () => window.clearTimeout(timer);
  }, [active, delayMs, minDisplayMs, visible]);

  return visible;
}
