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

/** Format a numeric figure compactly via `Intl.NumberFormat` (e.g. `128.4k`). */
export function formatCompactNumber(value: number, locale?: string): string {
  if (!Number.isFinite(value)) return '0';
  if (Math.abs(value) < 1000) return String(Math.round(value));
  try {
    return new Intl.NumberFormat(locale, {
      notation: 'compact',
      maximumFractionDigits: 1,
    }).format(value);
  } catch {
    return `${(value / 1000).toFixed(1)}k`;
  }
}

/**
 * Middle-truncating text component that preserves the distinguishing tail
 * (filename + extension for paths, trailing chars for IDs/URLs) and reveals
 * the full text via `OverflowTooltip` only when truncated.
 */
export function MiddleTruncate({
  text,
  mode = 'auto',
  tailChars = 8,
  className,
  side = 'top',
}: {
  text: string;
  mode?: 'auto' | 'path' | 'id';
  tailChars?: number;
  className?: string;
  side?: 'top' | 'bottom';
}) {
  const effectiveMode =
    mode === 'auto'
      ? text.includes('/') || text.includes('\\')
        ? 'path'
        : 'id'
      : mode;

  let head = '';
  let tail = text;

  if (effectiveMode === 'path') {
    const { dirPrefix, fileName } = splitSmartPath(text);
    head = dirPrefix;
    tail = fileName;
  } else {
    const chars = Array.from(text);
    const keepTail = Math.max(4, Math.min(tailChars, Math.floor(chars.length / 2)));
    if (chars.length > keepTail + 6) {
      head = chars.slice(0, chars.length - keepTail).join('');
      tail = chars.slice(chars.length - keepTail).join('');
    }
  }

  if (!head) {
    return <OverflowTooltip text={text} className={className} side={side} />;
  }

  return (
    <OverflowTooltip
      text={text}
      side={side}
      className={cx('inline-flex min-w-0 max-w-full items-baseline overflow-hidden', className)}
      display={
        <span aria-label={text} className="inline-flex min-w-0 max-w-full items-baseline">
          <span data-truncate-head className="min-w-0 truncate">
            {head}
          </span>
          <span className="shrink-0 whitespace-nowrap">{tail}</span>
        </span>
      }
    />
  );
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
    if (!el) return false;
    if (el.scrollWidth > el.clientWidth + 1) return true;
    const headEl = el.querySelector<HTMLElement>('[data-truncate-head]');
    return Boolean(headEl && headEl.scrollWidth > headEl.clientWidth + 1);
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
