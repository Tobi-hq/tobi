/**
 * OverflowTooltip — truncation-aware tooltip component (`OverflowTooltip`)
 * and `splitSmartPath` utility wired into the shared `TooltipLayer`.
 */
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useSyncExternalStore,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import {
  getTooltipSnapshot,
  recordPointerSample,
  requestTooltipClose,
  requestTooltipOpen,
  SHARED_TOOLTIP_ID,
  subscribeTooltipStore,
  updateTooltipText,
} from './hoverIntent';
import { cx } from './utils';

/** Split a file path into its trailing directory prefix and leaf filename. */
export function splitSmartPath(fullPath: string): { dirPrefix: string; fileName: string } {
  const norm = fullPath.replace(/\\/g, '/');
  const slashIdx = norm.lastIndexOf('/');
  if (slashIdx <= 0 || slashIdx >= norm.length - 1) {
    return { dirPrefix: '', fileName: fullPath };
  }
  return {
    dirPrefix: fullPath.slice(0, slashIdx + 1),
    fileName: fullPath.slice(slashIdx + 1),
  };
}

/** Shows the shared `TooltipLayer` label only when the rendered text actually truncates. */
export function OverflowTooltip({
  text,
  display,
  className,
  side = 'top',
}: {
  text: string;
  display?: ReactNode;
  className?: string;
  side?: 'top' | 'bottom';
}) {
  const id = useId();
  const spanRef = useRef<HTMLSpanElement>(null);
  const suppressedUntilLeaveRef = useRef(false);

  const active = useSyncExternalStore(
    subscribeTooltipStore,
    getTooltipSnapshot,
    () => null,
  );
  const isThisActive = active?.id === id && active.phase !== 'exiting';

  const isTruncated = () => {
    const el = spanRef.current;
    return Boolean(el && el.scrollWidth > el.clientWidth + 1);
  };

  useEffect(() => {
    updateTooltipText(id, text);
  }, [id, text]);

  useEffect(() => {
    return () => {
      requestTooltipClose(id, { immediate: true });
    };
  }, [id]);

  const handlePointerEnter = useCallback(
    (e: ReactPointerEvent<HTMLSpanElement>) => {
      if (e.pointerType === 'touch' || suppressedUntilLeaveRef.current) return;
      if (!isTruncated() || !spanRef.current) return;
      recordPointerSample(e.clientX, e.clientY);
      requestTooltipOpen({
        id,
        text,
        anchorEl: spanRef.current,
        side,
        maxWidth: 360,
        breakAll: true,
      });
    },
    [id, text, side],
  );

  const handleFocus = useCallback(() => {
    if (suppressedUntilLeaveRef.current || !isTruncated() || !spanRef.current) return;
    requestTooltipOpen(
      {
        id,
        text,
        anchorEl: spanRef.current,
        side,
        maxWidth: 360,
        breakAll: true,
      },
      { immediate: true },
    );
  }, [id, text, side]);

  const handlePointerDown = useCallback(() => {
    suppressedUntilLeaveRef.current = true;
    requestTooltipClose(id, { immediate: true });
  }, [id]);

  const handleLeave = useCallback(() => {
    suppressedUntilLeaveRef.current = false;
    requestTooltipClose(id);
  }, [id]);

  return (
    <span
      ref={spanRef}
      aria-describedby={isThisActive ? SHARED_TOOLTIP_ID : undefined}
      onPointerEnter={handlePointerEnter}
      onPointerLeave={handleLeave}
      onPointerDown={handlePointerDown}
      onFocus={handleFocus}
      onBlur={handleLeave}
      className={cx('block min-w-0 truncate', className)}
    >
      {display ?? text}
    </span>
  );
}
