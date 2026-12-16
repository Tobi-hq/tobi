/**
 * LiveTpsBadge — isolated memoized throughput readout leaf component.
 *
 * Subscribes directly to `streamStore` when provided so 250ms TPS sample ticks
 * never re-render `ThreadView`, `Composer`, or `ComposerRightControls`.
 */
import { memo } from 'react';
import type { Telemetry } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, Tooltip, cx } from '../ui';
import {
  formatTps,
  formatTtft,
  useLiveTpsFromSource,
  type LiveTpsInfo,
  type LiveTpsStreamSource,
} from './useLiveTps';

/** Render the live or settled output tokens-per-second badge. */
export const LiveTpsBadge = memo(function LiveTpsBadge({
  tpsInfo,
  streamStore,
  running,
  telemetry,
  threadId,
  telemetryOpen,
  onToggleTelemetry,
}: {
  tpsInfo?: LiveTpsInfo | null;
  streamStore?: LiveTpsStreamSource | null;
  running: boolean;
  telemetry?: Telemetry | null;
  threadId: string;
  telemetryOpen: boolean;
  onToggleTelemetry: () => void;
}) {
  const { t } = useI18n();
  const storeTpsInfo = useLiveTpsFromSource(
    tpsInfo ? null : streamStore,
    running,
    telemetry,
    threadId,
  );
  const resolved = tpsInfo ?? (streamStore ? storeTpsInfo : null);

  if (!resolved || resolved.tps === null) return null;

  const tooltipLabel = resolved.live
    ? t('telemetry.tpsLiveTooltip', { tps: formatTps(resolved.tps) })
    : resolved.ttftMs !== null
      ? t('telemetry.tpsTooltipWithTtft', {
          tps: formatTps(resolved.tps),
          ttft: formatTtft(resolved.ttftMs),
        })
      : t('telemetry.tpsTooltip', { tps: formatTps(resolved.tps) });

  return (
    <Tooltip label={tooltipLabel} disabled={telemetryOpen}>
      <button
        type="button"
        aria-label={t('telemetry.tpsTooltip', { tps: formatTps(resolved.tps) })}
        onClick={onToggleTelemetry}
        className={cx(
          'hidden sm:inline-flex h-8 items-center gap-rel-tight rounded-md px-inset-xs text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container hover:text-on-surface',
          telemetryOpen && 'bg-surface-container text-on-surface',
        )}
      >
        {resolved.live ? (
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-status-running animate-pulse motion-reduce:animate-none" />
        ) : (
          <Icon name="speed" size={13} className="shrink-0" />
        )}
        <span className="font-code text-[11px] tabular-nums whitespace-nowrap">
          {formatTps(resolved.tps)} tok/s
        </span>
      </button>
    </Tooltip>
  );
});
