/**
 * CommandContextCostBodies — visual body renderers for `/context`, `/pin`,
 * `/unpin`, and `/cost` inside `CommandResultCard`.
 */
import type {
  CommandExecuteResult,
  CommandSegmentSummary,
  Telemetry,
} from '../../../rpc/protocol';
import { formatUsd } from '../../../rpc/parse.mjs';
import { useI18n } from '../../i18n';
import { KpiTile, formatCompact } from '../commandCardHelpers';
import { Icon, Tag, Tooltip, cx } from '../ui';

/** Render a list of context segments with optional pin/unpin toggle buttons. */
export function SegmentsList({
  segments,
  pinnedOverrides,
  onTogglePin,
}: {
  segments: CommandSegmentSummary[];
  pinnedOverrides: Record<string, boolean>;
  onTogglePin?: (segId: string, nextPinned: boolean) => void;
}) {
  const { t } = useI18n();

  if (segments.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.noSegments')}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {segments.map((seg, idx) => {
        const segId = String(seg.segment_id || seg.id || `seg-${idx}`);
        const pinned = Object.prototype.hasOwnProperty.call(pinnedOverrides, segId)
          ? pinnedOverrides[segId]
          : Boolean(seg.pinned);
        const summary = String(seg.summary || seg.goal || '').trim();
        const stateLabel = seg.folded ? 'COMPACTED' : 'ACTIVE';
        return (
          <div
            key={segId}
            className="flex items-start justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-2"
          >
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="flex flex-wrap items-center gap-1">
                <span className="rounded-sm bg-surface-container px-1 py-0 font-code text-[11px] text-on-surface">
                  {segId}
                </span>
                {seg.status && <Tag tone="neutral">{seg.status}</Tag>}
                <Tag tone={seg.folded ? 'neutral' : 'add'}>{stateLabel}</Tag>
                {pinned && <Tag tone="add">{t('commandOutput.pinnedBadge')}</Tag>}
              </div>
              {summary && (
                <p className="font-body text-body-sm text-on-surface line-clamp-2">{summary}</p>
              )}
            </div>
            {onTogglePin && (
              <Tooltip
                label={pinned ? t('commandOutput.unpinSegment') : t('commandOutput.pinSegment')}
              >
                <button
                  type="button"
                  aria-label={
                    pinned ? t('commandOutput.unpinSegment') : t('commandOutput.pinSegment')
                  }
                  onClick={() => onTogglePin(segId, !pinned)}
                  className={cx(
                    'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border transition-colors',
                    pinned
                      ? 'border-diff-add/30 bg-diff-add-bg text-diff-add'
                      : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                  )}
                >
                  <Icon name="push_pin" size={14} />
                </button>
              </Tooltip>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Visual `/context` breakdown showing prefix/active bars, KPIs, and segments. */
export function ContextBody({
  data,
  pinnedOverrides,
  onTogglePin,
}: {
  data?: CommandExecuteResult;
  pinnedOverrides: Record<string, boolean>;
  onTogglePin?: (segId: string, nextPinned: boolean) => void;
}) {
  const { t } = useI18n();
  const tel: Telemetry | undefined = data?.telemetry;
  const budget = data?.context_budget ?? tel?.context_budget ?? 0;
  const active = tel?.est_active_tokens ?? 0;
  const cached = tel ? Math.min(active, Math.max(0, tel.cached_tokens)) : 0;
  const conv = Math.max(0, active - cached);
  const usedPct = budget > 0 ? Math.min(100, Math.round((active / budget) * 100)) : 0;
  const prefixPct = budget > 0 ? Math.min(100, (cached / budget) * 100) : 0;
  const convPct = budget > 0 ? Math.min(100 - prefixPct, (conv / budget) * 100) : 0;
  const horizon = data?.horizon_step ?? tel?.horizon_step ?? 0;
  const segments = Array.isArray(data?.segments) ? data.segments : [];
  const pinnedCount = Array.isArray(data?.pinned_segment_ids)
    ? data.pinned_segment_ids.length
    : segments.filter((s) => s.pinned).length;
  const archivedCount = Array.isArray(data?.archived_step_ids)
    ? data.archived_step_ids.length
    : 0;

  if (!tel && segments.length === 0 && !budget) return null;

  return (
    <div className="flex flex-col gap-3">
      {tel && (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              <Tag tone="neutral">{tel.model}</Tag>
              <Tag tone="neutral">{tel.profile}</Tag>
            </div>
            <div className="flex items-baseline gap-2">
              <span className="font-title text-title-sm text-on-surface tabular-nums">
                {t('telemetry.usedPct', { pct: usedPct })}
              </span>
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                {t('telemetry.ofTokens', {
                  used: formatCompact(active),
                  total: formatCompact(budget),
                })}
              </span>
            </div>
          </div>
          <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface-container">
            {prefixPct > 0 && (
              <div className="h-full bg-on-surface/75" style={{ width: `${prefixPct.toFixed(2)}%` }} />
            )}
            {convPct > 0 && (
              <div
                className="h-full bg-on-surface-variant/45"
                style={{ width: `${convPct.toFixed(2)}%` }}
              />
            )}
          </div>
        </div>
      )}

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <KpiTile
          label={t('telemetry.kvHit')}
          value={tel ? `${(tel.kv_hit_rate * 100).toFixed(1)}%` : '0%'}
        />
        <KpiTile label={t('telemetry.horizon')} value={String(horizon)} />
        <KpiTile label={t('commandOutput.segmentsPinned')} value={`${segments.length} (${pinnedCount})`} />
        <KpiTile label={t('commandOutput.archivedSteps')} value={String(archivedCount)} />
      </div>

      <SegmentsList
        segments={segments}
        pinnedOverrides={pinnedOverrides}
        onTogglePin={onTogglePin}
      />
    </div>
  );
}

/** Visual `/cost` KPI breakdown obeying honest `pricing_source` emission. */
export function CostBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const tel = data?.telemetry;
  if (!tel) return null;
  const isEst = tel.cost.pricing_source === 'estimated_ratio';

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <Tag tone="neutral">{tel.model}</Tag>
          <Tag tone="neutral">{tel.profile}</Tag>
        </div>
        <Tag tone={isEst ? 'neutral' : 'add'}>
          {isEst ? t('telemetry.estimatedBadge') : tel.cost.pricing_source}
        </Tag>
      </div>
      <div className="grid grid-cols-3 gap-2">
        <KpiTile
          label={t('telemetry.turnCost')}
          value={formatUsd(tel.cost.turn_cost_usd, tel.cost.pricing_source)}
        />
        <KpiTile
          label={t('telemetry.sessionCost')}
          value={formatUsd(tel.cost.session_cost_usd, tel.cost.pricing_source)}
        />
        <KpiTile
          label={t('telemetry.savedCost')}
          value={formatUsd(tel.cost.cache_saved_usd, tel.cost.pricing_source)}
          tone={!isEst ? 'add' : 'default'}
        />
      </div>
      <div className="grid grid-cols-3 gap-2">
        <KpiTile
          label={t('telemetry.promptTokens')}
          value={formatCompact(tel.prompt_tokens)}
          title={tel.prompt_tokens.toLocaleString()}
        />
        <KpiTile
          label={t('telemetry.cachedTokens')}
          value={formatCompact(tel.cached_tokens)}
          title={tel.cached_tokens.toLocaleString()}
        />
        <KpiTile
          label={t('telemetry.outputTokens')}
          value={formatCompact(tel.output_tokens)}
          title={tel.output_tokens.toLocaleString()}
        />
      </div>
    </div>
  );
}
