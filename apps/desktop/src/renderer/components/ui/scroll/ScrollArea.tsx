/**
 * Shared thin overlay ScrollArea component.
 *
 * Keeps browser-native scrolling intact (wheel, momentum, keyboard, touch,
 * scroll anchoring, focus, selection) while drawing an edge-overlay track/thumb
 * synchronized via the single shared `scrollEngine` rAF loop.
 */
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { cx } from '../primitives';
import {
  animateScrollTo,
  createScrollController,
  getScrollbarMode,
  isTouchEnvironment,
  onStickyAncestorScroll,
  registerScrollController,
  subscribeScrollbarMode,
  unregisterScrollController,
  wakeScrollController,
  type ScrollController,
} from './scrollEngine';
import { ScrollOverlays, type HoverTarget } from './ScrollOverlays';
import type { ScrollAreaProps, ScrollLandmark, ScrollSearchMatch } from './types';

function assignRef<T>(ref: React.Ref<T> | undefined, val: T | null): void {
  if (!ref) return;
  if (typeof ref === 'function') ref(val);
  else (ref as React.MutableRefObject<T | null>).current = val;
}

/**
 * Shared scrollable container with custom overlay bars, system visibility mode,
 * 40% length cap, sticky horizontal mode for wide tables, search marks, track
 * landmarks, and grouped-list drag bubble.
 */
export const ScrollArea = forwardRef<HTMLDivElement, ScrollAreaProps>(function ScrollArea(
  {
    axis = 'y',
    variant = 'default',
    stickyHorizontal = false,
    noEndClearance = false,
    searchMatches,
    activeMatchIndex,
    onSelectMatch,
    landmarks,
    activeLandmarkId,
    onSelectLandmark,
    getGroupLabelAtRatio,
    viewportRef: externalViewportRef,
    className,
    style,
    viewportClassName,
    viewportStyle,
    viewportRole,
    viewportAriaLabel,
    viewportTestId,
    viewportTabIndex,
    onScroll,
    onCopy,
    onKeyDown,
    children,
  },
  forwardedRef,
) {
  const hostRef = useRef<HTMLDivElement>(null);
  const localViewportRef = useRef<HTMLDivElement | null>(null);
  const yHitzoneRef = useRef<HTMLDivElement>(null);
  const yThumbRef = useRef<HTMLDivElement>(null);
  const xHitzoneRef = useRef<HTMLDivElement>(null);
  const xThumbRef = useRef<HTMLDivElement>(null);
  const stickyHostRef = useRef<HTMLDivElement>(null);
  const ctrlRef = useRef<ScrollController | null>(null);

  const [hasYOverflow, setHasYOverflow] = useState(false);
  const [landmarksVisible, setLandmarksVisible] = useState(false);
  const [pointerLocalY, setPointerLocalY] = useState<number | null>(null);
  const [trackHeight, setTrackHeight] = useState(0);
  const [hoverTarget, setHoverTarget] = useState<HoverTarget | null>(null);
  const [groupBubble, setGroupBubble] = useState<{
    label: string;
    clientY: number;
    rightX: number;
    fading: boolean;
  } | null>(null);
  const bubbleFadeTimerRef = useRef<number | null>(null);

  useImperativeHandle(forwardedRef, () => localViewportRef.current as HTMLDivElement, []);

  const setViewportRefs = useCallback(
    (node: HTMLDivElement | null) => {
      localViewportRef.current = node;
      assignRef(externalViewportRef, node);
    },
    [externalViewportRef],
  );

  // Register controller on mount
  useLayoutEffect(() => {
    const vp = localViewportRef.current;
    if (!vp) return;

    const ctrl = createScrollController(vp, { axis, variant, stickyHorizontal });
    ctrl.yHitzone = yHitzoneRef.current;
    ctrl.yThumb = yThumbRef.current;
    ctrl.xHitzone = xHitzoneRef.current;
    ctrl.xThumb = xThumbRef.current;
    ctrl.stickyHostEl = stickyHostRef.current;

    ctrl.onYMetricChange = (m) => {
      setHasYOverflow((prev) => (prev === m.hasOverflow ? prev : m.hasOverflow));
      if (m.dragging && getGroupLabelAtRatio && m.trackRect) {
        const label = getGroupLabelAtRatio(m.ratio, vp);
        if (label) {
          if (bubbleFadeTimerRef.current !== null) {
            window.clearTimeout(bubbleFadeTimerRef.current);
            bubbleFadeTimerRef.current = null;
          }
          setGroupBubble({
            label,
            clientY: m.thumbCenterClientY,
            rightX: m.trackRect.right,
            fading: false,
          });
        } else {
          setGroupBubble(null);
        }
      }
    };

    ctrlRef.current = ctrl;
    registerScrollController(ctrl);

    const unsubMode = subscribeScrollbarMode(() => {
      wakeScrollController(ctrl);
    });

    return () => {
      unsubMode();
      unregisterScrollController(ctrl);
      ctrlRef.current = null;
      if (bubbleFadeTimerRef.current !== null) {
        window.clearTimeout(bubbleFadeTimerRef.current);
      }
    };
  }, [axis, variant, stickyHorizontal, getGroupLabelAtRatio]);

  // Listen for vertical ancestor scroll when stickyHorizontal is enabled (Section 4)
  useEffect(() => {
    if (!stickyHorizontal) return;
    const vp = localViewportRef.current;
    if (!vp) return;
    const ancestors: HTMLElement[] = [];
    let cur = vp.parentElement;
    while (cur) {
      const oy = getComputedStyle(cur).overflowY;
      if (oy === 'auto' || oy === 'scroll') {
        ancestors.push(cur);
      }
      cur = cur.parentElement;
    }
    const handler = () => {
      if (ctrlRef.current) onStickyAncestorScroll(ctrlRef.current);
    };
    for (const anc of ancestors) {
      anc.addEventListener('scroll', handler, { passive: true });
    }
    return () => {
      for (const anc of ancestors) {
        anc.removeEventListener('scroll', handler);
      }
    };
  }, [stickyHorizontal]);

  const handleViewportScroll = useCallback(
    (e: React.UIEvent<HTMLDivElement>) => {
      if (ctrlRef.current) wakeScrollController(ctrlRef.current);
      onScroll?.(e);
    },
    [onScroll],
  );

  // Pointer interactions — Y axis
  const onYPointerEnter = useCallback(() => {
    const ctrl = ctrlRef.current;
    if (!ctrl) return;
    ctrl.y.hovered = true;
    setLandmarksVisible(true);
    setTrackHeight(yHitzoneRef.current?.clientHeight ?? 0);
    wakeScrollController(ctrl);
  }, []);

  const onYPointerMove = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    const hit = yHitzoneRef.current;
    if (!hit) return;
    const rect = hit.getBoundingClientRect();
    setPointerLocalY(e.clientY - rect.top);
    setTrackHeight(rect.height);
  }, []);

  const onYPointerLeave = useCallback(() => {
    const ctrl = ctrlRef.current;
    setPointerLocalY(null);
    setHoverTarget(null);
    if (!ctrl) return;
    ctrl.y.hovered = false;
    if (!ctrl.y.dragging) {
      setLandmarksVisible(false);
    }
    if (getScrollbarMode() === 'overlay' && !ctrl.y.dragging && ctrl.yHitzone) {
      // Trigger normal 800ms fade out
      ctrl.y.lastScrollPos -= 0.5;
    }
    wakeScrollController(ctrl);
  }, []);

  const onYThumbPointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      const ctrl = ctrlRef.current;
      const vp = localViewportRef.current;
      if (!ctrl || !vp) return;

      ctrl.y.dragging = true;
      setLandmarksVisible(true);
      wakeScrollController(ctrl);

      const startY = e.clientY;
      const startScrollTop = vp.scrollTop;
      const maxScroll = Math.max(1, vp.scrollHeight - vp.clientHeight);
      const maxTravel = Math.max(1, ctrl.y.maxTravel);

      const onMove = (ev: PointerEvent) => {
        const delta = ev.clientY - startY;
        const ratioDelta = delta / maxTravel;
        vp.scrollTop = Math.max(0, Math.min(maxScroll, startScrollTop + ratioDelta * maxScroll));
        wakeScrollController(ctrl);
      };
      const onUp = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        ctrl.y.dragging = false;
        if (!ctrl.y.hovered) setLandmarksVisible(false);
        setGroupBubble((prev) => (prev ? { ...prev, fading: true } : null));
        if (bubbleFadeTimerRef.current !== null) window.clearTimeout(bubbleFadeTimerRef.current);
        bubbleFadeTimerRef.current = window.setTimeout(() => {
          bubbleFadeTimerRef.current = null;
          setGroupBubble(null);
        }, 140);
        if (getScrollbarMode() === 'overlay') {
          ctrl.y.lastScrollPos -= 0.5;
        }
        wakeScrollController(ctrl);
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    },
    [],
  );

  const onYTrackPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement)?.closest('.tobi-scrollbar-thumb-y,.tobi-scrollbar-mark,.tobi-scrollbar-tick')) {
      return;
    }
    e.preventDefault();
    const ctrl = ctrlRef.current;
    const vp = localViewportRef.current;
    const hit = yHitzoneRef.current;
    if (!ctrl || !vp || !hit) return;

    const rect = hit.getBoundingClientRect();
    const clickLocalY = e.clientY - rect.top - 3;
    const thumbCenter = ctrl.y.pos + ctrl.y.curLen / 2;
    const dir = clickLocalY < thumbCenter ? -1 : 1;
    const step = vp.clientHeight * 0.9;
    animateScrollTo(vp, 'y', vp.scrollTop + dir * step, 260);
  }, []);

  // Pointer interactions — X axis
  const onXPointerEnter = useCallback(() => {
    const ctrl = ctrlRef.current;
    if (!ctrl) return;
    ctrl.x.hovered = true;
    wakeScrollController(ctrl);
  }, []);

  const onXPointerLeave = useCallback(() => {
    const ctrl = ctrlRef.current;
    if (!ctrl) return;
    ctrl.x.hovered = false;
    if (getScrollbarMode() === 'overlay' && !ctrl.x.dragging) {
      ctrl.x.lastScrollPos -= 0.5;
    }
    wakeScrollController(ctrl);
  }, []);

  const onXThumbPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const ctrl = ctrlRef.current;
    const vp = localViewportRef.current;
    if (!ctrl || !vp) return;

    ctrl.x.dragging = true;
    wakeScrollController(ctrl);

    const startX = e.clientX;
    const startScrollLeft = vp.scrollLeft;
    const maxScroll = Math.max(1, vp.scrollWidth - vp.clientWidth);
    const maxTravel = Math.max(1, ctrl.x.maxTravel);

    const onMove = (ev: PointerEvent) => {
      const delta = ev.clientX - startX;
      vp.scrollLeft = Math.max(0, Math.min(maxScroll, startScrollLeft + (delta / maxTravel) * maxScroll));
      wakeScrollController(ctrl);
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      ctrl.x.dragging = false;
      if (getScrollbarMode() === 'overlay') {
        ctrl.x.lastScrollPos -= 0.5;
      }
      wakeScrollController(ctrl);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  }, []);

  const onXTrackPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement)?.closest('.tobi-scrollbar-thumb-x')) return;
    e.preventDefault();
    const ctrl = ctrlRef.current;
    const vp = localViewportRef.current;
    const hit = xHitzoneRef.current;
    if (!ctrl || !vp || !hit) return;

    const rect = hit.getBoundingClientRect();
    const clickLocalX = e.clientX - rect.left - 3;
    const thumbCenter = ctrl.x.pos + ctrl.x.curLen / 2;
    const dir = clickLocalX < thumbCenter ? -1 : 1;
    animateScrollTo(vp, 'x', vp.scrollLeft + dir * vp.clientWidth * 0.9, 260);
  }, []);

  const handleHoverMatch = useCallback((match: ScrollSearchMatch | null, clientY: number) => {
    if (isTouchEnvironment() || !match) {
      setHoverTarget((prev) => (prev?.kind === 'match' ? null : prev));
      return;
    }
    setHoverTarget({ kind: 'match', match, clientY });
  }, []);

  const handleHoverLandmark = useCallback((landmark: ScrollLandmark | null, clientY: number) => {
    if (isTouchEnvironment() || !landmark) {
      setHoverTarget((prev) => (prev?.kind === 'landmark' ? null : prev));
      return;
    }
    setHoverTarget({ kind: 'landmark', landmark, clientY });
  }, []);

  const overflowClass =
    axis === 'y'
      ? 'overflow-y-auto overflow-x-hidden'
      : axis === 'x'
        ? 'overflow-x-auto overflow-y-hidden'
        : 'overflow-auto';

  const hasY = axis === 'y' || axis === 'both';
  const hasX = axis === 'x' || axis === 'both';

  // Ensure content never sits under the 16px hit zone on default vertical scrollers
  const defaultClearanceClass =
    !noEndClearance && hasY && variant === 'default' && !/\b(p|px|pr)-/.test(viewportClassName ?? '')
      ? 'pr-inset-md'
      : undefined;

  const viewportRect = hostRef.current?.getBoundingClientRect() ?? null;

  return (
    <div ref={hostRef} className={cx('tobi-scroll-area', className)} style={style}>
      <div
        ref={setViewportRefs}
        role={viewportRole}
        aria-label={viewportAriaLabel}
        data-testid={viewportTestId}
        tabIndex={viewportTabIndex}
        onScroll={handleViewportScroll}
        onCopy={onCopy}
        onKeyDown={onKeyDown}
        style={viewportStyle}
        className={cx(
          'tobi-scroll-viewport',
          variant === 'menu' && hasY && 'tobi-scroll-viewport--menu',
          overflowClass,
          defaultClearanceClass,
          viewportClassName,
        )}
      >
        {children}
      </div>

      {/* Section 1, 2, 3, 5, 6, 7 overlay track & thumb layer */}
      {(hasY || (hasX && !stickyHorizontal)) && (
        <div className="tobi-scrollbar-layer" aria-hidden="true">
          {hasY && (
            <div
              ref={yHitzoneRef}
              className="tobi-scrollbar-hitzone-y"
              data-variant={variant}
              data-landmarks-visible={landmarksVisible ? 'true' : 'false'}
              onPointerEnter={onYPointerEnter}
              onPointerMove={onYPointerMove}
              onPointerLeave={onYPointerLeave}
              onPointerDown={onYTrackPointerDown}
            >
              <div className="tobi-scrollbar-track-y">
                <div
                  ref={yThumbRef}
                  className="tobi-scrollbar-thumb-y"
                  onPointerDown={onYThumbPointerDown}
                />
              </div>

              <ScrollOverlays
                hasYOverflow={hasYOverflow}
                trackRightEdgeX={viewportRect?.right ?? 0}
                hoverCardViewportRect={viewportRect}
                searchMatches={searchMatches}
                activeMatchIndex={activeMatchIndex}
                hoveredMatchId={hoverTarget?.kind === 'match' ? hoverTarget.match.id : null}
                onHoverMatch={handleHoverMatch}
                onSelectMatch={(idx) => onSelectMatch?.(idx)}
                landmarks={landmarks}
                activeLandmarkId={activeLandmarkId}
                pointerLocalY={pointerLocalY}
                trackHeight={trackHeight}
                hoveredLandmarkId={
                  hoverTarget?.kind === 'landmark' ? hoverTarget.landmark.id : null
                }
                onHoverLandmark={handleHoverLandmark}
                onSelectLandmark={(lm) => onSelectLandmark?.(lm.id)}
                hoverTarget={hoverTarget}
                groupBubble={groupBubble}
              />
            </div>
          )}

          {hasX && !stickyHorizontal && (
            <div
              ref={xHitzoneRef}
              className="tobi-scrollbar-hitzone-x"
              data-variant={variant}
              onPointerEnter={onXPointerEnter}
              onPointerLeave={onXPointerLeave}
              onPointerDown={onXTrackPointerDown}
            >
              <div className="tobi-scrollbar-track-x">
                <div
                  ref={xThumbRef}
                  className="tobi-scrollbar-thumb-x"
                  onPointerDown={onXThumbPointerDown}
                />
              </div>
            </div>
          )}
        </div>
      )}

      {/* Section 4: Sticky horizontal scrollbar for wide tables / code blocks */}
      {hasX && stickyHorizontal && (
        <div ref={stickyHostRef} className="tobi-scrollbar-sticky-host" aria-hidden="true">
          <div
            ref={xHitzoneRef}
            className="tobi-scrollbar-hitzone-x"
            data-variant={variant}
            onPointerEnter={onXPointerEnter}
            onPointerLeave={onXPointerLeave}
            onPointerDown={onXTrackPointerDown}
          >
            <div className="tobi-scrollbar-track-x">
              <div
                ref={xThumbRef}
                className="tobi-scrollbar-thumb-x"
                onPointerDown={onXThumbPointerDown}
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
});
