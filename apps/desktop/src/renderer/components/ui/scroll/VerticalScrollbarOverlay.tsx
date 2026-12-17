/**
 * Shared thin vertical overlay scrollbar chrome attached alongside a native
 * scrollable element (`<textarea>` or `contentEditable`) without wrapping or
 * altering the target element's focus, IME, selection, or ref contract.
 */
import { useCallback, useLayoutEffect, useRef, type RefObject } from 'react';
import {
  animateScrollTo,
  createScrollController,
  getScrollbarMode,
  registerScrollController,
  subscribeScrollbarMode,
  unregisterScrollController,
  wakeScrollController,
  type ScrollController,
} from './scrollEngine';
import type { ScrollAreaVariant } from './types';

export function useExternalOverlayScrollbar(
  targetRef: RefObject<HTMLElement | null>,
  variant: ScrollAreaVariant = 'compact',
) {
  const yHitzoneRef = useRef<HTMLDivElement>(null);
  const yThumbRef = useRef<HTMLDivElement>(null);
  const ctrlRef = useRef<ScrollController | null>(null);

  useLayoutEffect(() => {
    const el = targetRef.current;
    if (!el) return;
    const ctrl = createScrollController(el, {
      axis: 'y',
      variant,
      stickyHorizontal: false,
    });
    ctrl.yHitzone = yHitzoneRef.current;
    ctrl.yThumb = yThumbRef.current;
    ctrlRef.current = ctrl;
    registerScrollController(ctrl);

    const onScroll = () => wakeScrollController(ctrl);
    el.addEventListener('scroll', onScroll, { passive: true });
    const unsub = subscribeScrollbarMode(() => wakeScrollController(ctrl));
    return () => {
      el.removeEventListener('scroll', onScroll);
      unsub();
      unregisterScrollController(ctrl);
      ctrlRef.current = null;
    };
  }, [targetRef, variant]);

  const wake = useCallback(() => {
    if (ctrlRef.current) wakeScrollController(ctrlRef.current);
  }, []);

  const onThumbDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      const ctrl = ctrlRef.current;
      const el = targetRef.current;
      if (!ctrl || !el) return;

      ctrl.y.dragging = true;
      wakeScrollController(ctrl);
      const startY = e.clientY;
      const startTop = el.scrollTop;
      const maxScroll = Math.max(1, el.scrollHeight - el.clientHeight);
      const maxTravel = Math.max(1, ctrl.y.maxTravel);

      const onMove = (ev: PointerEvent) => {
        el.scrollTop = Math.max(
          0,
          Math.min(maxScroll, startTop + ((ev.clientY - startY) / maxTravel) * maxScroll),
        );
        wakeScrollController(ctrl);
      };
      const onUp = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        ctrl.y.dragging = false;
        if (getScrollbarMode() === 'overlay') ctrl.y.lastScrollPos -= 0.5;
        wakeScrollController(ctrl);
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    },
    [targetRef],
  );

  const onTrackDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0) return;
      if ((e.target as HTMLElement)?.closest('.tobi-scrollbar-thumb-y')) return;
      const ctrl = ctrlRef.current;
      const el = targetRef.current;
      const hit = yHitzoneRef.current;
      if (!ctrl || !el || !hit) return;
      e.preventDefault();
      const rect = hit.getBoundingClientRect();
      const dir = e.clientY - rect.top - 3 < ctrl.y.pos + ctrl.y.curLen / 2 ? -1 : 1;
      animateScrollTo(el, 'y', el.scrollTop + dir * el.clientHeight * 0.9, 260);
    },
    [targetRef],
  );

  return {
    wake,
    layerNode: (
      <div className="tobi-scrollbar-layer" aria-hidden="true">
        <div
          ref={yHitzoneRef}
          className="tobi-scrollbar-hitzone-y"
          data-variant={variant}
          onPointerEnter={() => {
            if (!ctrlRef.current) return;
            ctrlRef.current.y.hovered = true;
            wakeScrollController(ctrlRef.current);
          }}
          onPointerLeave={() => {
            if (!ctrlRef.current) return;
            ctrlRef.current.y.hovered = false;
            if (getScrollbarMode() === 'overlay' && !ctrlRef.current.y.dragging) {
              ctrlRef.current.y.lastScrollPos -= 0.5;
            }
            wakeScrollController(ctrlRef.current);
          }}
          onPointerDown={onTrackDown}
        >
          <div className="tobi-scrollbar-track-y">
            <div ref={yThumbRef} className="tobi-scrollbar-thumb-y" onPointerDown={onThumbDown} />
          </div>
        </div>
      </div>
    ),
  };
}
