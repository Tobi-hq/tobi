/**
 * Segmented — horizontal segmented control (radio or tablist mode) with a
 * ResizeObserver-tracked sliding active pill indicator.
 */
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Icon, cx } from './primitives';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Option descriptor for the `Segmented` control. */
export interface SegmentOption<T extends string> {
  value: T;
  label: string;
  icon?: string;
  badge?: string | number;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/** Horizontal segmented control with sliding active indicator and keyboard navigation. */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  size = 'sm',
  mode = 'radio',
}: {
  options: SegmentOption<T>[];
  value: T;
  onChange: (next: T) => void;
  label: string;
  size?: 'sm' | 'md';
  mode?: 'radio' | 'tabs';
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const btnRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [indicator, setIndicator] = useState<{ left: number; width: number } | null>(null);
  const hasMeasuredRef = useRef(false);

  useLayoutEffect(() => {
    const measure = () => {
      const btn = btnRefs.current[value];
      if (!btn) {
        setIndicator(null);
        return;
      }
      setIndicator({ left: btn.offsetLeft, width: btn.offsetWidth });
    };
    measure();
    const list = listRef.current;
    if (!list || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(list);
    return () => ro.disconnect();
  }, [options, size, value]);

  useEffect(() => {
    if (indicator && !hasMeasuredRef.current) {
      hasMeasuredRef.current = true;
    }
  }, [indicator]);

  const isTabs = mode === 'tabs';
  const groupRole = isTabs ? 'tablist' : 'radiogroup';
  const itemRole = isTabs ? 'tab' : 'radio';

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (options.length === 0) return;
    let nextIdx: number | null = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
      nextIdx = (idx + 1) % options.length;
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      nextIdx = (idx - 1 + options.length) % options.length;
    } else if (e.key === 'Home') {
      nextIdx = 0;
    } else if (e.key === 'End') {
      nextIdx = options.length - 1;
    }
    if (nextIdx === null) return;
    e.preventDefault();
    const nextOpt = options[nextIdx];
    if (!nextOpt) return;
    onChange(nextOpt.value);
    btnRefs.current[nextOpt.value]?.focus();
  };

  return (
    <div
      ref={listRef}
      role={groupRole}
      aria-label={label}
      className="relative inline-flex items-center p-1 rounded-lg bg-surface-container border border-hairline"
    >
      {indicator && (
        <span
          aria-hidden="true"
          style={{
            width: indicator.width,
            transform: `translateX(${indicator.left}px)`,
          }}
          className={cx(
            'pointer-events-none absolute left-0 top-1 bottom-1 z-0 rounded-md bg-surface-container-lowest shadow-sm',
            hasMeasuredRef.current && 'transition-[transform,width] duration-move ease-move',
          )}
        />
      )}
      {options.map((opt, idx) => {
        const selected = opt.value === value;
        const focusable = selected || (idx === 0 && !options.some((o) => o.value === value));
        return (
          <button
            key={opt.value}
            ref={(el) => {
              btnRefs.current[opt.value] = el;
            }}
            type="button"
            role={itemRole}
            tabIndex={focusable ? 0 : -1}
            {...(isTabs ? { 'aria-selected': selected } : { 'aria-checked': selected })}
            onKeyDown={(e) => handleKeyDown(e, idx)}
            onClick={() => onChange(opt.value)}
            className={cx(
              'relative z-10 inline-flex items-center gap-gutter-2xs rounded-md font-label text-label-md whitespace-nowrap',
              'transition-colors duration-state-change ease-state-change',
              'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary',
              size === 'sm' ? 'px-gutter-sm py-gutter-2xs' : 'px-gutter-md py-gutter-xs',
              selected ? 'text-on-surface' : 'text-on-surface-variant hover:text-on-surface',
            )}
          >
            {opt.icon && <Icon name={opt.icon} size={14} />}
            <span>{opt.label}</span>
            {opt.badge !== undefined && (
              <span className="px-gutter-xs py-0 rounded-full bg-surface-container text-on-surface-variant font-label text-label-sm tabular-nums">
                {opt.badge}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
