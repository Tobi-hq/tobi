/**
 * FeedbackControls — shared layout, status, skeleton, and accordion controls
 * (`Tag`, `Delta`, `SearchField`, `Section`, `Row`, `DelayedSkeleton`,
 * `OptimisticStatus`, `ExpandChevron`, `Expandable`).
 */
import { useEffect, useRef, type InputHTMLAttributes, type ReactNode } from 'react';
import { useI18n } from '../../i18n';
import { Icon, cx } from './primitives';
import { useDelayedFlag } from './useDelayedFlag';
import type { OptimisticPhase as OptimisticState } from './useOptimisticAction';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

/** Props for the `SearchField` input wrapper. */
export interface SearchFieldProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  label: string;
  size?: 'sm' | 'md';
}

/** Visual layout variant supported by `DelayedSkeleton`. */
export type SkeletonVariant = 'list' | 'cards' | 'code' | 'diff' | 'panel' | 'mini';

const LIST_SKELETON_WIDTHS = ['w-3/5', 'w-4/5', 'w-2/3', 'w-11/12', 'w-1/2', 'w-3/4'];
const CODE_SKELETON_WIDTHS = ['w-2/3', 'w-5/6', 'w-1/2', 'w-4/5', 'w-1/3', 'w-3/4'];

const TAG_TONES = {
  neutral: 'bg-surface-container text-on-surface-variant',
  add: 'bg-diff-add-bg text-diff-add',
  del: 'bg-diff-del-bg text-diff-del',
  running: 'bg-surface-container text-on-surface',
} as const;

// ---------------------------------------------------------------------------
// Small Display & Form Layout Controls
// ---------------------------------------------------------------------------

/** Compact pill badge with semantic status tones. */
export function Tag({
  children,
  tone = 'neutral',
  className,
}: {
  children: ReactNode;
  tone?: 'neutral' | 'add' | 'del' | 'running';
  className?: string;
}) {
  return (
    <span
      className={cx(
        'inline-flex items-center gap-gutter-2xs px-gutter-xs py-0 rounded-full font-label text-label-sm',
        TAG_TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Monospace diff line delta counter (`+N -N`). */
export function Delta({ add, del }: { add?: number; del?: number }) {
  return (
    <span className="inline-flex items-center gap-gutter-2xs font-code text-code-sm tabular-nums">
      {add !== undefined && add > 0 && <span className="text-diff-add">+{add}</span>}
      {del !== undefined && del > 0 && <span className="text-diff-del">-{del}</span>}
    </span>
  );
}

/** Search input with leading magnifying-glass icon and focus ring. */
export function SearchField({ label, size = 'md', className, ...rest }: SearchFieldProps) {
  return (
    <div className="relative flex items-center">
      <Icon
        name="search"
        size={size === 'sm' ? 14 : 16}
        className="text-on-surface-variant absolute left-gutter-xs pointer-events-none"
      />
      <input
        type="search"
        aria-label={label}
        className={cx(
          'w-full rounded border border-hairline bg-surface-container-low font-body text-on-surface',
          'placeholder:text-on-surface-variant',
          'focus:outline-none focus:border-primary focus-visible:ring-2 focus-visible:ring-primary',
          'transition-colors duration-state-change ease-state-change',
          size === 'sm'
            ? 'pl-7 pr-gutter-xs py-gutter-2xs text-body-sm'
            : 'pl-8 pr-gutter-sm py-gutter-xs text-body-md',
          className,
        )}
        {...rest}
      />
    </div>
  );
}

/** Settings/workbench section container with optional title and right-aligned action. */
export function Section({
  title,
  children,
  action,
}: {
  title?: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <section className="flex flex-col gap-gutter-xs">
      {(title || action) && (
        <div className="flex items-center justify-between gap-gutter-sm">
          {title && (
            <h2 className="font-label text-label-md text-on-surface-variant">{title}</h2>
          )}
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

/** Standard label + hint + right-aligned control row. */
export function Row({
  label,
  hint,
  tag,
  children,
}: {
  label: string;
  hint?: string;
  tag?: string;
  children?: ReactNode;
}) {
  return (
    <div className="py-gutter-sm flex items-center justify-between gap-gutter-md">
      <div className="flex min-w-0 flex-col gap-gutter-2xs">
        <div className="flex items-center gap-gutter-xs">
          <span className="font-body text-body-md text-on-surface">{label}</span>
          {tag && <Tag>{tag}</Tag>}
        </div>
        {hint && <span className="font-body text-body-sm text-on-surface-variant">{hint}</span>}
      </div>
      {children && <div className="flex items-center gap-gutter-sm shrink-0">{children}</div>}
    </div>
  );
}

// ---------------------------------------------------------------------------
// DelayedSkeleton
// ---------------------------------------------------------------------------

/**
 * Delayed skeleton placeholder enforcing a 300ms entrance delay and 500ms
 * minimum visible hold to eliminate sub-second loading flicker.
 */
export function DelayedSkeleton({
  loading,
  rows = 6,
  variant = 'list',
  delayMs = 300,
  minDisplayMs = 500,
  className,
}: {
  loading: boolean;
  rows?: number;
  variant?: SkeletonVariant;
  delayMs?: number;
  minDisplayMs?: number;
  className?: string;
}) {
  const visible = useDelayedFlag(loading, delayMs, minDisplayMs);
  if (!visible) return null;

  if (variant === 'cards') {
    return (
      <div
        aria-busy="true"
        aria-hidden="true"
        className={cx(
          'tobi-skeleton-list grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3',
          className,
        )}
      >
        {Array.from({ length: rows }).map((_, i) => (
          <div
            key={i}
            className="flex flex-col gap-2 rounded-xl border border-hairline/70 bg-surface-container-lowest p-3"
          >
            <div className="flex items-center gap-2">
              <span className="h-8 w-8 shrink-0 rounded-md tobi-skeleton-shape" />
              <div className="flex flex-1 flex-col gap-1">
                <span className="h-3 w-2/3 rounded-sm tobi-skeleton-shape" />
                <span className="h-2.5 w-1/3 rounded-sm tobi-skeleton-shape" />
              </div>
            </div>
            <span className="h-3 w-full rounded-sm tobi-skeleton-shape" />
            <span className="h-3 w-4/5 rounded-sm tobi-skeleton-shape" />
          </div>
        ))}
      </div>
    );
  }

  if (variant === 'panel') {
    return (
      <div
        aria-busy="true"
        aria-hidden="true"
        className={cx('tobi-skeleton-list flex flex-col gap-3 p-4', className)}
      >
        <div className="flex items-center justify-between gap-3">
          <span className="h-4 w-40 rounded-sm tobi-skeleton-shape" />
          <span className="h-7 w-20 rounded-md tobi-skeleton-shape" />
        </div>
        <div className="flex flex-col gap-2">
          {Array.from({ length: rows }).map((_, i) => (
            <span
              key={i}
              className={cx(
                'h-3.5 rounded-sm tobi-skeleton-shape',
                LIST_SKELETON_WIDTHS[i % LIST_SKELETON_WIDTHS.length],
              )}
            />
          ))}
        </div>
      </div>
    );
  }

  const gapClass =
    variant === 'mini' ? 'gap-1 p-1' : variant === 'list' ? 'gap-1 p-2' : 'gap-2 p-gutter-md';

  return (
    <div
      aria-busy="true"
      aria-hidden="true"
      className={cx('tobi-skeleton-list flex flex-col', gapClass, className)}
    >
      {Array.from({ length: rows }).map((_, i) =>
        variant === 'list' || variant === 'mini' ? (
          <div
            key={i}
            className={cx(
              'flex items-center gap-2 rounded-md px-2',
              variant === 'mini' ? 'h-6' : 'h-7',
            )}
          >
            <span className="h-3.5 w-3.5 shrink-0 rounded-sm tobi-skeleton-shape" />
            <span
              className={cx(
                'h-3 rounded-sm tobi-skeleton-shape',
                LIST_SKELETON_WIDTHS[i % LIST_SKELETON_WIDTHS.length],
              )}
            />
          </div>
        ) : (
          <div key={i} className="flex h-5 items-center gap-3">
            <span className="h-3 w-7 shrink-0 rounded-sm tobi-skeleton-shape" />
            <span
              className={cx(
                'h-3 rounded-sm tobi-skeleton-shape',
                CODE_SKELETON_WIDTHS[i % CODE_SKELETON_WIDTHS.length],
              )}
            />
          </div>
        ),
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// OptimisticStatus & Accordions
// ---------------------------------------------------------------------------

/** Fixed-place Saving / Saved / Error + Retry indicator for optimistic mutations. */
export function OptimisticStatus({
  status,
  error,
  onRetry,
  className,
}: {
  status: OptimisticState;
  error?: string | null;
  onRetry?: () => void;
  className?: string;
}) {
  const { t } = useI18n();
  if (status === 'idle') return null;

  if (status === 'saving') {
    return (
      <span
        role="status"
        className={cx(
          'inline-flex items-center gap-1 font-label text-label-sm text-on-surface-variant',
          className,
        )}
      >
        <Icon name="progress_activity" size={12} spin />
        <span>{t('common.saving')}</span>
      </span>
    );
  }

  if (status === 'saved') {
    return (
      <span
        role="status"
        className={cx(
          'tobi-text-morph-in inline-flex items-center gap-1 font-label text-label-sm text-on-surface-variant',
          className,
        )}
      >
        <Icon name="check" size={12} className="text-diff-add" />
        <span>{t('common.saved')}</span>
      </span>
    );
  }

  return (
    <span
      role="alert"
      className={cx('inline-flex items-center gap-1 font-label text-label-sm', className)}
    >
      <span className="max-w-[160px] truncate text-error" title={error ?? undefined}>
        {error || t('common.couldNotSave')}
      </span>
      {onRetry && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onRetry();
          }}
          className="rounded px-2 py-0 text-primary hover:bg-surface-container"
        >
          {t('common.retry')}
        </button>
      )}
    </span>
  );
}

/** Animated rotating chevron indicator paired with `Expandable`. */
export function ExpandChevron({
  open,
  size = 16,
  className,
}: {
  open: boolean;
  size?: number;
  className?: string;
}) {
  return (
    <span
      data-open={open ? 'true' : 'false'}
      className={cx('tobi-chevron inline-flex shrink-0 items-center justify-center', className)}
    >
      <Icon name="chevron_right" size={size} />
    </span>
  );
}

/** CSS grid-template-rows `0fr -> 1fr` accordion container with automatic `inert` toggling. */
export function Expandable({
  open,
  className,
  contentClassName,
  children,
}: {
  open: boolean;
  className?: string;
  contentClassName?: string;
  children: ReactNode;
}) {
  const innerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (innerRef.current) {
      innerRef.current.inert = !open;
    }
  }, [open]);

  return (
    <div
      data-open={open ? 'true' : 'false'}
      aria-hidden={!open}
      className={cx('tobi-expand', className)}
    >
      <div ref={innerRef} className="tobi-expand__inner">
        <div className={cx('tobi-expand__content', contentClassName)}>{children}</div>
      </div>
    </div>
  );
}
