/**
 * TelemetryDrawer — compact Antigravity-style floating Context & Usage popover
 * anchored above the Composer's context ring icon.
 *
 * Shows the Context Window segmented progress bar, legend (`Instructions &
 * cached prefix`, `Conversation`, `Free`), live KV/horizon/TTL status, and
 * billing-mode-aware bottom section:
 *   - `subscription` -> quota section
 *   - own API / self-hosted -> honest cost breakdown only when
 *     `pricing_source !== 'estimated_ratio'` (AGENTS.md #10).
 */
import { memo, useState, type CSSProperties } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type { PluginUiViewDescriptor, Telemetry } from '../../rpc/protocol';
import { formatUsd } from '../../rpc/parse.mjs';
import { useI18n } from '../i18n';
import { DeclarativeUiRenderer } from './plugins/DeclarativeUiRenderer';
import { formatTps, formatTtft } from './composer/useLiveTps';
import { TelemetryDetailsSection } from './panes/TelemetryDetailsSection';
import { LegendRow, TtlCounter, formatCompactTokens, pctText } from './panes/TelemetryHelpers';
import { TelemetryTraceExport } from './panes/TelemetryTraceExport';
import { Icon, Tag } from './ui';

interface Props {
  telemetry: Telemetry | null;
  open: boolean;
  onClose?: () => void;
  client?: TobiRpcClient;
  threadId?: string | null;
  statusHudViews?: PluginUiViewDescriptor[];
}

/** Floating Context & Usage telemetry popover anchored to the Composer. */
export const TelemetryDrawer = memo(function TelemetryDrawer({
  telemetry,
  open,
  client,
  threadId,
  statusHudViews = [],
}: Props) {
  const { t } = useI18n();
  const [showDetails, setShowDetails] = useState(false);

  if (!open) return null;

  const budget = telemetry?.context_budget ?? 0;
  const active = telemetry?.est_active_tokens ?? 0;
  const usedPct = budget > 0 ? Math.min(100, Math.round((active / budget) * 100)) : 0;
  const prefixTokens = telemetry ? Math.min(active, Math.max(0, telemetry.cached_tokens)) : 0;
  const convTokens = Math.max(0, active - prefixTokens);
  const freeTokens = Math.max(0, budget - active);

  const prefixBarPct = budget > 0 ? Math.min(100, (prefixTokens / budget) * 100) : 0;
  const convBarPct = budget > 0 ? Math.min(100 - prefixBarPct, (convTokens / budget) * 100) : 0;
  const isSubscription = telemetry?.cost.billing_mode === 'subscription';
  const showUsdCost =
    telemetry !== null && telemetry.cost.pricing_source !== 'estimated_ratio';

  return (
    <div
      role="dialog"
      aria-label={t('telemetry.contextWindow')}
      style={{ '--tobi-origin': 'bottom right', '--tobi-enter-y': '6px' } as CSSProperties}
      className="tobi-popover-in absolute right-0 bottom-11 z-40 w-[344px] rounded-2xl border border-hairline bg-surface-container-lowest p-3 shadow-popover flex flex-col gap-3"
    >
      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <span className="font-label text-label-md text-on-surface-variant">
            {t('telemetry.contextWindow')}
          </span>
          {telemetry && (
            <span className="truncate font-code text-code-sm text-on-surface-variant max-w-[160px]">
              {telemetry.model}
            </span>
          )}
        </div>

        {!telemetry ? (
          <>
            <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container" />
            <p className="font-body text-body-sm text-on-surface-variant">
              {t('telemetry.emptyHint')}
            </p>
          </>
        ) : (
          <>
            <div className="flex items-baseline justify-between gap-2">
              <span className="font-title text-title-md text-on-surface tabular-nums">
                {t('telemetry.usedPct', { pct: usedPct })}
              </span>
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                {t('telemetry.ofTokens', {
                  used: formatCompactTokens(active),
                  total: formatCompactTokens(budget),
                })}
              </span>
            </div>

            <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface-container">
              {prefixBarPct > 0 && (
                <div
                  className="h-full bg-on-surface/75 transition-all duration-state-change"
                  style={{ width: `${prefixBarPct.toFixed(2)}%` }}
                />
              )}
              {convBarPct > 0 && (
                <div
                  className="h-full bg-on-surface-variant/45 transition-all duration-state-change"
                  style={{ width: `${convBarPct.toFixed(2)}%` }}
                />
              )}
            </div>

            <div className="flex flex-col gap-1 pt-1">
              <LegendRow
                dotClass="bg-on-surface/75"
                label={t('telemetry.prefixCached')}
                value={formatCompactTokens(prefixTokens)}
              />
              <LegendRow
                dotClass="bg-on-surface-variant/45"
                label={t('telemetry.conversation')}
                value={formatCompactTokens(convTokens)}
              />
              <LegendRow
                dotClass="border border-on-surface-variant/60 bg-transparent"
                label={t('telemetry.free')}
                value={formatCompactTokens(freeTokens)}
              />
            </div>
          </>
        )}
      </section>

      {telemetry && (
        <section className="border-t border-hairline pt-3 flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2 text-body-sm">
            <div className="flex items-center gap-3 font-code text-code-sm text-on-surface-variant tabular-nums">
              <span>
                {t('telemetry.kvHit')}{' '}
                <strong className="font-medium text-on-surface">{pctText(telemetry.kv_hit_rate)}</strong>
              </span>
              <span>
                {t('telemetry.horizon')}{' '}
                <strong className="font-medium text-on-surface">{telemetry.horizon_step}</strong>
              </span>
            </div>
            <div className="flex items-center gap-1 font-body text-body-sm text-on-surface-variant">
              <span>{t('telemetry.ttl')}</span>
              {telemetry.cache_ttl.ttl_expired ? (
                <span className="text-on-surface-variant">{t('telemetry.expired')}</span>
              ) : (
                <TtlCounter
                  seconds={telemetry.cache_ttl.seconds_remaining}
                  expiredLabel={t('telemetry.expired')}
                />
              )}
            </div>
          </div>

          {typeof telemetry.output_tps === 'number' &&
            Number.isFinite(telemetry.output_tps) &&
            telemetry.output_tps > 0 && (
              <div className="flex items-center justify-between gap-rel-related text-body-sm">
                <div className="flex items-center gap-rel-related font-code text-code-sm text-on-surface-variant tabular-nums">
                  <Icon name="speed" size={13} className="shrink-0" />
                  <span>{t('telemetry.tpsLabel')}</span>
                  <strong className="font-medium text-on-surface">
                    {formatTps(telemetry.output_tps)} tok/s
                  </strong>
                </div>
                {typeof telemetry.ttft_ms === 'number' && Number.isFinite(telemetry.ttft_ms) && (
                  <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                    {t('telemetry.ttft')}{' '}
                    <strong className="font-medium text-on-surface">
                      {formatTtft(telemetry.ttft_ms)}
                    </strong>
                  </span>
                )}
              </div>
            )}

          <button
            type="button"
            onClick={() => setShowDetails((v) => !v)}
            className="inline-flex items-center gap-1 self-start font-label text-label-sm text-on-surface-variant hover:text-on-surface"
          >
            <Icon name={showDetails ? 'expand_more' : 'chevron_right'} size={14} />
            <span>{t('telemetry.details')}</span>
          </button>

          {showDetails && <TelemetryDetailsSection telemetry={telemetry} />}
        </section>
      )}

      {telemetry && isSubscription && (
        <section className="border-t border-hairline pt-3 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="font-label text-label-md text-on-surface-variant">
              {t('telemetry.usageSection')}
            </span>
            <Tag>{t('telemetry.subscriptionQuota')}</Tag>
          </div>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('telemetry.subscriptionHint')}
          </p>
        </section>
      )}

      {showUsdCost && (
        <section className="border-t border-hairline pt-3 flex flex-col gap-1">
          <div className="flex items-center justify-between">
            <span className="font-label text-label-md text-on-surface-variant">
              {t('telemetry.costSection')}
            </span>
            <Tag>{telemetry.cost.pricing_source}</Tag>
          </div>
          <div className="flex items-center justify-between font-code text-code-sm text-on-surface-variant tabular-nums">
            <span>
              {t('telemetry.turnCost')}:{' '}
              <strong className="font-medium text-on-surface">
                {formatUsd(telemetry.cost.turn_cost_usd, telemetry.cost.pricing_source)}
              </strong>
            </span>
            <span>
              {t('telemetry.sessionCost')}:{' '}
              <strong className="font-medium text-on-surface">
                {formatUsd(telemetry.cost.session_cost_usd, telemetry.cost.pricing_source)}
              </strong>
            </span>
            <span>
              {t('telemetry.savedCost')}:{' '}
              <strong className="font-medium text-diff-add">
                {formatUsd(telemetry.cost.cache_saved_usd, telemetry.cost.pricing_source)}
              </strong>
            </span>
          </div>
        </section>
      )}

      {client && statusHudViews.length > 0 && (
        <section className="border-t border-hairline pt-3 flex flex-col gap-2">
          <span className="font-label text-label-md text-on-surface-variant">
            {t('telemetry.pluginStatus')}
          </span>
          {statusHudViews.map((v) => (
            <DeclarativeUiRenderer
              key={`${v.plugin_id}:${v.view_id}`}
              client={client}
              pluginId={v.plugin_id}
              viewId={v.view_id}
              threadId={threadId}
              compact
            />
          ))}
        </section>
      )}

      {client && threadId && <TelemetryTraceExport client={client} threadId={threadId} />}
    </div>
  );
});
