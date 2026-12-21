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
import { memo, useCallback, useEffect, useState, type CSSProperties } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type { PluginUiViewDescriptor, ProviderQuotaResult, Telemetry } from '../../rpc/protocol';
import { formatUsd } from '../../rpc/parse.mjs';
import { useI18n } from '../i18n';
import { DeclarativeUiRenderer } from './plugins/DeclarativeUiRenderer';
import { formatTps, formatTtft } from './composer/useLiveTps';
import { TelemetryDetailsSection } from './panes/TelemetryDetailsSection';
import { LegendRow, TtlCounter, formatCompactTokens, pctText } from './panes/TelemetryHelpers';
import { TelemetryTraceExport } from './panes/TelemetryTraceExport';
import { Icon, OverflowTooltip, PropertyGrid, Tag, Tooltip } from './ui';

function formatQuotaResetDuration(resetAt?: number | null): string | null {
  if (typeof resetAt !== 'number' || !Number.isFinite(resetAt)) return null;
  const diffSec = Math.max(0, Math.round(resetAt - Date.now() / 1000));
  if (diffSec < 60) return '<1m';
  const totalMins = Math.floor(diffSec / 60);
  const days = Math.floor(totalMins / (60 * 24));
  const hours = Math.floor((totalMins % (60 * 24)) / 60);
  const mins = totalMins % 60;
  if (days > 0) return hours > 0 ? `${days}d ${hours}h` : `${days}d`;
  if (hours > 0) return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`;
  return `${mins}m`;
}

interface Props {
  telemetry: Telemetry | null;
  open: boolean;
  onClose?: () => void;
  onOpenContextDetails?: () => void;
  client?: TobiRpcClient;
  threadId?: string | null;
  provider?: string;
  statusHudViews?: PluginUiViewDescriptor[];
}

/** Floating Context & Usage telemetry popover anchored to the Composer. */
export const TelemetryDrawer = memo(function TelemetryDrawer({
  telemetry,
  open,
  onClose,
  onOpenContextDetails,
  client,
  threadId,
  provider,
  statusHudViews = [],
}: Props) {
  const { t } = useI18n();
  const [showDetails, setShowDetails] = useState(false);
  const [quota, setQuota] = useState<ProviderQuotaResult | null>(null);
  const [quotaLoading, setQuotaLoading] = useState(false);

  const loadQuota = useCallback(
    async (forceRefresh = false) => {
      if (!client || (!provider && !threadId)) return;
      setQuotaLoading(true);
      try {
        const res = await client.call('provider.quota', {
          provider: provider || undefined,
          thread_id: threadId || undefined,
          force_refresh: forceRefresh,
        });
        setQuota(res);
      } catch {
        setQuota(null);
      } finally {
        setQuotaLoading(false);
      }
    },
    [client, provider, threadId],
  );

  useEffect(() => {
    if (!open || !client || (!provider && !threadId)) return;
    let active = true;
    setQuotaLoading(true);
    void client
      .call('provider.quota', {
        provider: provider || undefined,
        thread_id: threadId || undefined,
      })
      .then((res) => {
        if (active) setQuota(res);
      })
      .catch(() => {
        if (active) setQuota(null);
      })
      .finally(() => {
        if (active) setQuotaLoading(false);
      });
    return () => {
      active = false;
    };
  }, [client, open, provider, telemetry, threadId]);

  if (!open) return null;

  const budget = telemetry?.context_budget ?? 0;
  const active = telemetry?.est_active_tokens ?? 0;
  const usedPct = budget > 0 ? Math.min(100, Math.round((active / budget) * 100)) : 0;
  const prefixTokens = telemetry ? Math.min(active, Math.max(0, telemetry.cached_tokens)) : 0;
  const convTokens = Math.max(0, active - prefixTokens);
  const freeTokens = Math.max(0, budget - active);

  const prefixBarPct = budget > 0 ? Math.min(100, (prefixTokens / budget) * 100) : 0;
  const convBarPct = budget > 0 ? Math.min(100 - prefixBarPct, (convTokens / budget) * 100) : 0;
  const showUsdCost =
    telemetry !== null &&
    telemetry.cost.pricing_source !== 'estimated_ratio' &&
    telemetry.cost.billing_mode !== 'subscription' &&
    telemetry.cost.billing_mode !== 'self_hosted';
  const showQuota = Boolean(
    quota?.supported && ((quota.windows?.length ?? 0) > 0 || Boolean(quota.note)),
  );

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
            <OverflowTooltip
              text={telemetry.model}
              className="max-w-[168px] font-code text-code-sm text-on-surface-variant"
            />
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

            {onOpenContextDetails && threadId && (
              <button
                type="button"
                onClick={() => {
                  onClose?.();
                  onOpenContextDetails();
                }}
                className="mt-1 inline-flex w-full items-center justify-between rounded-lg border border-hairline/80 bg-surface-container-low/70 px-3 py-1 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
              >
                <span>{t('workbench.contextViewDetails')}</span>
                <Icon name="arrow_forward" size={14} />
              </button>
            )}
          </>
        )}
      </section>

      {telemetry && (
        <section className="flex flex-col gap-2 border-t border-hairline/70 pt-3">
          <PropertyGrid
            columns={3}
            items={[
              {
                key: 'kv-hit',
                label: t('telemetry.kvHit'),
                value: <span className="font-medium whitespace-nowrap">{pctText(telemetry.kv_hit_rate)}</span>,
                mono: true,
              },
              {
                key: 'horizon',
                label: t('telemetry.horizon'),
                value: <span className="font-medium whitespace-nowrap">{telemetry.horizon_step}</span>,
                mono: true,
              },
              {
                key: 'ttl',
                label: t('telemetry.ttl'),
                value: telemetry.cache_ttl.ttl_expired ? (
                  <span className="text-on-surface-variant whitespace-nowrap">{t('telemetry.expired')}</span>
                ) : (
                  <TtlCounter
                    seconds={telemetry.cache_ttl.seconds_remaining}
                    expiredLabel={t('telemetry.expired')}
                  />
                ),
                mono: true,
              },
            ]}
          />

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

      {showQuota && quota && (
        <section className="border-t border-hairline pt-3 flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-label text-label-md text-on-surface-variant">
              {t('telemetry.usageSection')}
            </span>
            <div className="flex items-center gap-1">
              <Tag tone="running">
                {quota.plan_label || t('telemetry.subscriptionQuota')}
              </Tag>
              {client && (
                <Tooltip label={t('telemetry.quotaRefresh')}>
                  <button
                    type="button"
                    aria-label={t('telemetry.quotaRefresh')}
                    disabled={quotaLoading}
                    onClick={() => void loadQuota(true)}
                    className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-50"
                  >
                    <Icon name="refresh" size={14} spin={quotaLoading} />
                  </button>
                </Tooltip>
              )}
            </div>
          </div>

          {quota.windows.map((win) => {
            const rawRem =
              typeof win.remaining_percent === 'number' && Number.isFinite(win.remaining_percent)
                ? win.remaining_percent
                : typeof win.used_percent === 'number' && Number.isFinite(win.used_percent)
                  ? 100 - win.used_percent
                  : typeof win.limit === 'number' &&
                      win.limit > 0 &&
                      typeof win.used === 'number'
                    ? ((win.limit - win.used) / win.limit) * 100
                    : null;
            const remPct =
              rawRem !== null ? Math.max(0, Math.min(100, Math.round(rawRem))) : null;
            const resetStr = formatQuotaResetDuration(win.reset_at);
            return (
              <div key={win.label} className="flex flex-col gap-1">
                <div className="flex items-center justify-between gap-2 font-code text-code-sm tabular-nums">
                  <span className="font-medium text-on-surface">{win.label}</span>
                  <span className="text-on-surface-variant">
                    {remPct !== null ? t('telemetry.quotaLeft', { pct: remPct }) : (win.detail ?? '')}
                    {resetStr ? ` · ${t('telemetry.quotaResetIn', { time: resetStr })}` : ''}
                  </span>
                </div>
                {remPct !== null && (
                  <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container">
                    <div
                      className="h-full rounded-full bg-primary transition-all duration-state-change"
                      style={{ width: `${remPct}%` }}
                    />
                  </div>
                )}
              </div>
            );
          })}

          {quota.note && (
            <p className="font-body text-body-sm text-on-surface-variant">{quota.note}</p>
          )}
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
