/**
 * PropertyGrid — compact responsive short-fact grid (label above value,
 * aligned columns, zero inner boxes) for dense inspector panels and drawers.
 */
import type { ReactNode } from 'react';
import { cx } from './utils';

export interface PropertyGridItem {
  key: string;
  label: ReactNode;
  value: ReactNode;
  /** Span the full grid width for longer facts or URLs. */
  fullWidth?: boolean;
  /** Render the value in monospace with tabular numerals. */
  mono?: boolean;
}

/** Responsive 2-column (or 3-column) aligned short-fact block without nested borders. */
export function PropertyGrid({
  items,
  columns = 2,
  className,
}: {
  items: PropertyGridItem[];
  columns?: 2 | 3;
  className?: string;
}) {
  if (items.length === 0) return null;
  return (
    <dl
      className={cx(
        'grid gap-x-gutter-md gap-y-gutter-xs',
        columns === 3 ? 'grid-cols-2 sm:grid-cols-3' : 'grid-cols-2',
        className,
      )}
    >
      {items.map((item) => (
        <div
          key={item.key}
          className={cx('flex min-w-0 flex-col gap-0', item.fullWidth && 'col-span-full')}
        >
          <dt className="truncate font-label text-label-sm text-on-surface-variant">{item.label}</dt>
          <dd
            className={cx(
              'min-w-0 text-on-surface',
              item.mono
                ? 'font-code text-code-sm tabular-nums'
                : 'font-body text-body-sm tabular-nums',
            )}
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
