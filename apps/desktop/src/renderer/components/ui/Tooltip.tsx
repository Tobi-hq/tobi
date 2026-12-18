/**
 * Tooltip — single-instance warm-group Label portal layer (`TooltipLayer`)
 * and interactive `Tooltip` wrapper.
 */
import {
  cloneElement,
  Fragment,
  isValidElement,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
  type ReactElement,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import {
  getTooltipSnapshot,
  LABEL_LONG_PRESS_MS,
  recordPointerSample,
  requestTooltipClose,
  requestTooltipOpen,
  SHARED_TOOLTIP_ID,
  subscribeTooltipStore,
  updateTooltipText,
} from './hoverIntent';
import { cx } from './utils';

const TOOLTIP_VIEWPORT_INSET = 16;
const TOOLTIP_TRIGGER_GAP = 8;
const TOOLTIP_HEADER_SAFE_TOP = 52;

function computeTooltipPosition(
  anchorRect: DOMRect,
  preferredSide: 'top' | 'bottom',
  tipHeight = 36,
): { x: number; y: number; place: 'top' | 'bottom' } {
  const safeTop = anchorRect.top < TOOLTIP_HEADER_SAFE_TOP ? TOOLTIP_VIEWPORT_INSET : TOOLTIP_HEADER_SAFE_TOP;
  const roomAbove = anchorRect.top - safeTop - TOOLTIP_TRIGGER_GAP;
  const roomBelow = window.innerHeight - anchorRect.bottom - TOOLTIP_VIEWPORT_INSET - TOOLTIP_TRIGGER_GAP;
  const needed = Math.max(36, tipHeight);
  const place: 'top' | 'bottom' =
    preferredSide === 'top'
      ? roomAbove >= needed || roomAbove >= roomBelow
        ? 'top'
        : 'bottom'
      : roomBelow >= needed || roomBelow >= roomAbove
        ? 'bottom'
        : 'top';
  return {
    x: anchorRect.left + anchorRect.width / 2,
    y: place === 'top' ? anchorRect.top - TOOLTIP_TRIGGER_GAP : anchorRect.bottom + TOOLTIP_TRIGGER_GAP,
    place,
  };
}

/** Single shared portal renderer for all `Tooltip` and `OverflowTooltip` instances. */
export function TooltipLayer() {
  const active = useSyncExternalStore(
    subscribeTooltipStore,
    getTooltipSnapshot,
    () => null,
  );
  const tipRef = useRef<HTMLSpanElement>(null);
  const [clamped, setClamped] = useState<{ key: string; x: number; y: number; place: 'top' | 'bottom' } | null>(null);

  const activeKey = active ? `${active.id}:${active.text}:${active.side}` : null;
  const rawPos =
    active && active.anchorEl.isConnected
      ? computeTooltipPosition(active.anchorEl.getBoundingClientRect(), active.side)
      : null;

  useLayoutEffect(() => {
    if (!active || !activeKey || !rawPos) {
      setClamped(null);
      return;
    }
    const tip = tipRef.current;
    let nextX = rawPos.x;
    let nextY = rawPos.y;
    let nextPlace = rawPos.place;
    if (tip) {
      const w = tip.offsetWidth;
      const h = tip.offsetHeight;
      if (active.anchorEl.isConnected && h > 0) {
        const refined = computeTooltipPosition(
          active.anchorEl.getBoundingClientRect(),
          active.side,
          h,
        );
        nextY = refined.y;
        nextPlace = refined.place;
      }
      const minX = w / 2 + TOOLTIP_VIEWPORT_INSET;
      const maxX = Math.max(minX, window.innerWidth - w / 2 - TOOLTIP_VIEWPORT_INSET);
      nextX = Math.min(Math.max(rawPos.x, minX), maxX);
    }
    setClamped((prev) =>
      prev &&
      prev.key === activeKey &&
      prev.x === nextX &&
      prev.y === nextY &&
      prev.place === nextPlace
        ? prev
        : { key: activeKey, x: nextX, y: nextY, place: nextPlace },
    );
  }, [active, activeKey, rawPos?.x, rawPos?.y, rawPos?.place]);

  useEffect(() => {
    if (!active) return undefined;
    const closeNow = () => requestTooltipClose(undefined, { immediate: true });
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeNow();
    };
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('scroll', closeNow, true);
    window.addEventListener('resize', closeNow);
    return () => {
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('scroll', closeNow, true);
      window.removeEventListener('resize', closeNow);
    };
  }, [active !== null]);

  if (!active || !rawPos || typeof document === 'undefined') return null;

  const displayPos = clamped && clamped.key === activeKey ? clamped : rawPos;
  const animClass =
    active.phase === 'exiting'
      ? 'tobi-label-out'
      : active.phase === 'entering'
        ? 'tobi-label-in'
        : '';

  const tipStyle: CSSProperties = {
    position: 'fixed',
    left: displayPos.x,
    top: displayPos.y,
    transform: displayPos.place === 'top' ? 'translate(-50%, -100%)' : 'translate(-50%, 0)',
    '--tobi-tip-y': displayPos.place === 'top' ? '4px' : '-4px',
  } as CSSProperties;

  return createPortal(
    <span
      ref={tipRef}
      id={SHARED_TOOLTIP_ID}
      role="tooltip"
      style={tipStyle}
      className={cx(
        'pointer-events-none z-[100] rounded bg-inverse-surface px-gutter-xs py-gutter-2xs font-label text-label-sm text-inverse-on-surface shadow-popover',
        active.movedInPlace && 'tobi-label-move',
        active.breakAll
          ? 'max-w-[360px] break-all'
          : active.text.length > 48
            ? 'max-w-[280px] whitespace-normal text-center'
            : 'whitespace-nowrap',
      )}
    >
      <span className={cx('block', animClass)}>{active.text}</span>
    </span>,
    document.body,
  );
}

/** Warm-group hover/focus/long-press tooltip wired to `TooltipLayer`. */
export function Tooltip({
  label,
  children,
  side = 'top',
  disabled = false,
  className,
}: {
  label: string;
  children: ReactNode;
  side?: 'top' | 'bottom';
  disabled?: boolean;
  className?: string;
}) {
  const id = useId();
  const anchorRef = useRef<HTMLSpanElement>(null);
  const suppressedUntilLeaveRef = useRef(false);
  const longPressTimerRef = useRef<number | null>(null);
  const touchAutoHideRef = useRef<number | null>(null);
  const touchOriginRef = useRef<{ x: number; y: number } | null>(null);

  const active = useSyncExternalStore(
    subscribeTooltipStore,
    getTooltipSnapshot,
    () => null,
  );
  const isThisActive = active?.id === id && active.phase !== 'exiting';

  const clearTouchTimers = useCallback(() => {
    if (longPressTimerRef.current !== null) {
      window.clearTimeout(longPressTimerRef.current);
      longPressTimerRef.current = null;
    }
    if (touchAutoHideRef.current !== null) {
      window.clearTimeout(touchAutoHideRef.current);
      touchAutoHideRef.current = null;
    }
    touchOriginRef.current = null;
  }, []);

  const getAnchorEl = useCallback((): HTMLElement | null => {
    const first = anchorRef.current?.firstElementChild;
    return first instanceof HTMLElement ? first : anchorRef.current;
  }, []);

  useEffect(() => {
    updateTooltipText(id, label);
  }, [id, label]);

  useEffect(() => {
    if (!disabled) return;
    clearTouchTimers();
    requestTooltipClose(id, { immediate: true });
  }, [disabled, id, clearTouchTimers]);

  useEffect(() => {
    return () => {
      clearTouchTimers();
      requestTooltipClose(id, { immediate: true });
    };
  }, [id, clearTouchTimers]);

  const handlePointerEnter = useCallback(
    (e: ReactPointerEvent<HTMLSpanElement>) => {
      if (disabled || !label || e.pointerType === 'touch' || suppressedUntilLeaveRef.current) return;
      recordPointerSample(e.clientX, e.clientY);
      const anchorEl = getAnchorEl();
      if (anchorEl) requestTooltipOpen({ id, text: label, anchorEl, side });
    },
    [disabled, label, getAnchorEl, id, side],
  );

  const handlePointerLeave = useCallback(() => {
    suppressedUntilLeaveRef.current = false;
    clearTouchTimers();
    requestTooltipClose(id);
  }, [clearTouchTimers, id]);

  const handlePointerDown = useCallback(
    (e: ReactPointerEvent<HTMLSpanElement>) => {
      if (e.pointerType !== 'touch') {
        suppressedUntilLeaveRef.current = true;
        requestTooltipClose(id, { immediate: true });
        return;
      }
      clearTouchTimers();
      if (disabled || !label) return;
      touchOriginRef.current = { x: e.clientX, y: e.clientY };
      longPressTimerRef.current = window.setTimeout(() => {
        longPressTimerRef.current = null;
        const anchorEl = getAnchorEl();
        if (!anchorEl) return;
        requestTooltipOpen({ id, text: label, anchorEl, side }, { immediate: true });
        touchAutoHideRef.current = window.setTimeout(() => {
          touchAutoHideRef.current = null;
          requestTooltipClose(id);
        }, 1800);
      }, LABEL_LONG_PRESS_MS);
    },
    [clearTouchTimers, disabled, label, getAnchorEl, id, side],
  );

  const handlePointerMove = useCallback(
    (e: ReactPointerEvent<HTMLSpanElement>) => {
      if (e.pointerType !== 'touch') {
        recordPointerSample(e.clientX, e.clientY);
        return;
      }
      if (touchOriginRef.current && longPressTimerRef.current !== null) {
        const dist = Math.hypot(
          e.clientX - touchOriginRef.current.x,
          e.clientY - touchOriginRef.current.y,
        );
        if (dist > 8) clearTouchTimers();
      }
    },
    [clearTouchTimers],
  );

  const handlePointerUpOrCancel = useCallback(() => {
    if (longPressTimerRef.current !== null) {
      window.clearTimeout(longPressTimerRef.current);
      longPressTimerRef.current = null;
    }
    touchOriginRef.current = null;
  }, []);

  const handleFocus = useCallback(() => {
    if (disabled || !label || suppressedUntilLeaveRef.current) return;
    const anchorEl = getAnchorEl();
    if (anchorEl) requestTooltipOpen({ id, text: label, anchorEl, side }, { immediate: true });
  }, [disabled, label, getAnchorEl, id, side]);

  const handleBlur = useCallback(() => {
    suppressedUntilLeaveRef.current = false;
    clearTouchTimers();
    requestTooltipClose(id);
  }, [clearTouchTimers, id]);

  const handleClickCapture = useCallback(() => {
    suppressedUntilLeaveRef.current = true;
    requestTooltipClose(id, { immediate: true });
  }, [id]);

  let renderedChild = children;
  if (isValidElement(children) && children.type !== Fragment && typeof children.type === 'string') {
    const childEl = children as ReactElement<Record<string, unknown>>;
    const existingDescribedBy =
      typeof childEl.props['aria-describedby'] === 'string'
        ? childEl.props['aria-describedby']
        : undefined;
    const nextDescribedBy = isThisActive
      ? existingDescribedBy && !existingDescribedBy.includes(SHARED_TOOLTIP_ID)
        ? `${existingDescribedBy} ${SHARED_TOOLTIP_ID}`
        : existingDescribedBy ?? SHARED_TOOLTIP_ID
      : existingDescribedBy;
    renderedChild = cloneElement(childEl, { 'aria-describedby': nextDescribedBy });
  }

  return (
    <span
      ref={anchorRef}
      className={cx('relative inline-flex shrink-0', className)}
      onPointerEnter={handlePointerEnter}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
      onPointerDown={handlePointerDown}
      onPointerUp={handlePointerUpOrCancel}
      onPointerCancel={handlePointerUpOrCancel}
      onClickCapture={handleClickCapture}
      onFocus={handleFocus}
      onBlur={handleBlur}
    >
      {renderedChild}
    </span>
  );
}
