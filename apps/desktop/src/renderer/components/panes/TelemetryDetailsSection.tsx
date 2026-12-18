/**
 * TelemetryDetailsSection — collapsible token breakdown KPI grid, compaction
 * totals summary, and long-context cliff indicator inside `TelemetryDrawer`.
 */
import type { Telemetry } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, Tag } from '../ui';
import { formatCompactTokens } from './TelemetryHelpers';

/** Collapsible detailed token, compaction, and long-context cliff breakdown. */
export function TelemetryDetailsSection({ telemetry }: { telemetry: Telemetry }) {
  const { t } = useI18n();
  const pTok = Math.max(0, telemetry.prompt_tokens);
  const cTok = Math.max(0, telemetry.cached_tokens);
  const oTok = Math.max(0, telemetry.output_tokens);
  const uncachedTok = Math.max(0, pTok - cTok);
  const tokSum = uncachedTok + cTok + oTok;
  const pPct = tokSum > 0 ? (uncachedTok / tokSum) * 100 : 0;
  const cPct = tokSum > 0 ? (cTok / tokSum) * 100 : 0;
  const oPct = tokSum > 0 ? Math.max(0, 100 - pPct - cPct) : 0;

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-hairline bg-surface-container-low/60 p-1">
      <div className="flex flex-col gap-1">
        <div className="grid grid-cols-3 gap-1">
          <div
            title={pTok.toLocaleString()}
            className="flex flex-col gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1"
          >
            <div className="flex items-center gap-1 min-w-0">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-on-surface/75" />
              <span className="truncate font-label text-label-sm text-on-surface-variant">
                {t('telemetry.promptTokens')}
              </span>
            </div>
            <span className="font-code text-code-sm font-medium text-on-surface tabular-nums">
              {formatCompactTokens(pTok)}
            </span>
          </div>
          <div
            title={cTok.toLocaleString()}
            className="flex flex-col gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1"
          >
            <div className="flex items-center gap-1 min-w-0">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-diff-add" />
              <span className="truncate font-label text-label-sm text-on-surface-variant">
                {t('telemetry.cachedTokens')}
              </span>
            </div>
            <span className="font-code text-code-sm font-medium text-on-surface tabular-nums">
              {formatCompactTokens(cTok)}
            </span>
          </div>
          <div
            title={oTok.toLocaleString()}
            className="flex flex-col gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1"
          >
            <div className="flex items-center gap-1 min-w-0">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-tertiary" />
              <span className="truncate font-label text-label-sm text-on-surface-variant">
                {t('telemetry.outputTokens')}
              </span>
            </div>
            <span className="font-code text-code-sm font-medium text-on-surface tabular-nums">
              {formatCompactTokens(oTok)}
            </span>
          </div>
        </div>
        {tokSum > 0 && (
          <div className="flex h-1 w-full overflow-hidden rounded-full bg-surface-container">
            {pPct > 0 && <div className="h-full bg-on-surface/75" style={{ width: `${pPct.toFixed(1)}%` }} />}
            {cPct > 0 && <div className="h-full bg-diff-add" style={{ width: `${cPct.toFixed(1)}%` }} />}
            {oPct > 0 && <div className="h-full bg-tertiary" style={{ width: `${oPct.toFixed(1)}%` }} />}
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 gap-1">
        <div className="flex items-center justify-between gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1">
          <div className="flex items-center gap-1 min-w-0">
            <Icon name="compress" size={13} className="shrink-0 text-on-surface-variant" />
            <span className="truncate font-label text-label-sm text-on-surface-variant">
              {t('telemetry.compactionCalls')}
            </span>
          </div>
          <span className="shrink-0 font-code text-code-sm text-on-surface tabular-nums">
            {t('telemetry.callsCount', { count: telemetry.compaction_totals.compaction_calls })}
          </span>
        </div>
        <div className="flex items-center justify-between gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1">
          <div className="flex items-center gap-1 min-w-0">
            <Icon name="data_usage" size={13} className="shrink-0 text-on-surface-variant" />
            <span className="truncate font-label text-label-sm text-on-surface-variant">
              {t('telemetry.compactionTokens')}
            </span>
          </div>
          <span className="shrink-0 font-code text-code-sm text-on-surface tabular-nums">
            {formatCompactTokens(
              telemetry.compaction_totals.prompt_tokens +
                telemetry.compaction_totals.completion_tokens,
            )}
          </span>
        </div>
      </div>

      {telemetry.cost.long_context_cliff && (
        <div className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1">
          <span className="font-label text-label-sm text-on-surface-variant truncate">
            {t('telemetry.cliffLabel', {
              mult: telemetry.cost.long_context_cliff.multiplier,
            })}
          </span>
          <Tag tone={telemetry.cost.long_context_cliff.tokens_to_cliff <= 0 ? 'del' : 'neutral'}>
            {telemetry.cost.long_context_cliff.tokens_to_cliff <= 0
              ? t('telemetry.cliffExceeded')
              : t('telemetry.cliffRemaining', {
                  tokens: formatCompactTokens(telemetry.cost.long_context_cliff.tokens_to_cliff),
                })}
          </Tag>
        </div>
      )}
    </div>
  );
}
