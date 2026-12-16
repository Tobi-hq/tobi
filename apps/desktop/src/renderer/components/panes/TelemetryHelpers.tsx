/**
 * TelemetryHelpers — compact token/percentage formatters, live cache TTL
 * countdown widget, and dot legend row for `TelemetryDrawer`.
 */
import { useEffect, useState } from 'react';
import { cx } from '../ui';

/** Format token count cleanly (`1.2K`, `240K`, `1.0M`). */
export function formatCompactTokens(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}K`;
  return String(Math.round(n));
}

/** Format a `[0, 1]` ratio as a percentage string. */
export function pctText(v: number): string {
  if (!Number.isFinite(v)) return '0%';
  return `${(v * 100).toFixed(1)}%`;
}

/** Live per-second cache TTL countdown indicator. */
export function TtlCounter({ seconds, expiredLabel }: { seconds: number; expiredLabel: string }) {
  const [left, setLeft] = useState(seconds);
  useEffect(() => {
    setLeft(seconds);
    const timer = setInterval(() => setLeft((s) => (s > 0 ? +(s - 1).toFixed(1) : 0)), 1000);
    return () => clearInterval(timer);
  }, [seconds]);
  if (left <= 0) return <span className="text-on-surface-variant">{expiredLabel}</span>;
  const m = Math.floor(left / 60);
  const s = Math.floor(left % 60);
  return (
    <span className="font-code text-code-sm text-on-surface tabular-nums">
      {m}:{s.toString().padStart(2, '0')}
    </span>
  );
}

/** Color-dot legend row displaying context token category totals. */
export function LegendRow({
  dotClass,
  label,
  value,
}: {
  dotClass: string;
  label: string;
  value: string;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <div className="flex items-center gap-2 min-w-0">
        <span className={cx('h-2.5 w-2.5 shrink-0 rounded-full', dotClass)} />
        <span className="truncate font-body text-body-sm text-on-surface">{label}</span>
      </div>
      <span className="shrink-0 font-code text-code-sm text-on-surface tabular-nums">{value}</span>
    </div>
  );
}
