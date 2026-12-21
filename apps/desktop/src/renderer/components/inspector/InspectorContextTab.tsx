/**
 * InspectorContextTab — native right-side workbench tab showing a fine-grained
 * token breakdown of the active thread's context window (system prompt, skills,
 * tool schemas, user messages, tool calls, tool results, reasoning, assistant
 * answers, folded summaries) plus top tool consumers and segment controls.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ContextBreakdownCategoryId,
  ContextInspectResult,
} from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { Button, Icon, ScrollArea, cx } from '../ui';

const CAT_VISUALS: Record<
  ContextBreakdownCategoryId,
  { icon: string; barClass: string; dotClass: string }
> = {
  system_prompt: { icon: 'tune', barClass: 'bg-sky-500/85', dotClass: 'bg-sky-500' },
  skills: { icon: 'auto_stories', barClass: 'bg-teal-500/85', dotClass: 'bg-teal-500' },
  tools: { icon: 'build', barClass: 'bg-indigo-500/85', dotClass: 'bg-indigo-500' },
  user_messages: { icon: 'person', barClass: 'bg-emerald-500/85', dotClass: 'bg-emerald-500' },
  tool_calls: { icon: 'call_made', barClass: 'bg-amber-500/85', dotClass: 'bg-amber-500' },
  tool_results: { icon: 'terminal', barClass: 'bg-orange-500/85', dotClass: 'bg-orange-500' },
  reasoning: { icon: 'psychology', barClass: 'bg-violet-500/85', dotClass: 'bg-violet-500' },
  assistant: { icon: 'chat', barClass: 'bg-fuchsia-500/85', dotClass: 'bg-fuchsia-500' },
  folded: { icon: 'unfold_less', barClass: 'bg-slate-400/80', dotClass: 'bg-slate-400' },
};

function fmtTok(n: number): string {
  const safe = Math.max(0, Math.round(n || 0));
  if (safe >= 1_000_000) return `${(safe / 1_000_000).toFixed(2)}M`;
  if (safe >= 10_000) return `${Math.round(safe / 1000)}K`;
  if (safe >= 1_000) return `${(safe / 1000).toFixed(1)}K`;
  return String(safe);
}

export function InspectorContextTab({
  client,
  threadId,
  refreshToken = 0,
}: {
  client: TobiRpcClient;
  threadId?: string | null;
  refreshToken?: number;
}) {
  const { t } = useI18n();
  const [data, setData] = useState<ContextInspectResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pinBusyId, setPinBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!threadId) {
      setData(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await client.call('context.inspect', { thread_id: threadId });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [client, threadId]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  const togglePin = useCallback(
    async (segmentId: string, pinned: boolean) => {
      if (!threadId) return;
      setPinBusyId(segmentId);
      try {
        await client.call('context.pin', {
          thread_id: threadId,
          segment_id: segmentId,
          pinned: !pinned,
        });
        await load();
      } finally {
        setPinBusyId(null);
      }
    },
    [client, load, threadId],
  );

  if (!threadId) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-on-surface-variant">
        <Icon name="donut_small" size={24} />
        <p className="font-body text-body-sm">{t('workbench.contextNoThread' as MsgKey)}</p>
      </div>
    );
  }

  const bd = data?.breakdown;
  const budget = bd?.context_budget || data?.context_budget || 0;
  const estTotal = bd?.estimated_total_tokens ?? 0;
  const reported =
    bd?.reported_prompt_tokens ||
    data?.telemetry?.prompt_tokens ||
    data?.telemetry?.est_active_tokens ||
    0;
  const displayUsed = reported > 0 ? reported : estTotal;
  const usedPct = budget > 0 ? Math.min(100, Math.round((displayUsed / budget) * 100)) : 0;
  const freeTokens = bd?.free_tokens ?? Math.max(0, budget - displayUsed);
  const categories = bd?.categories ?? [];
  const barBase = Math.max(budget, estTotal, 1);
  const activeCats = categories.filter((c) => c.tokens > 0);
  const topTools = bd?.top_tools ?? [];
  const segments = data?.segments ?? [];
  const kvRate = data?.telemetry?.kv_hit_rate;

  return (
    <ScrollArea
      axis="y"
      variant="compact"
      noEndClearance
      viewportRole="tabpanel"
      viewportAriaLabel={t('workbench.context')}
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="p-4 flex flex-col gap-4"
    >
      <div className="rounded-xl border border-hairline bg-surface-container-low/60 p-3 flex flex-col gap-3">
        <div className="flex items-start justify-between gap-2">
          <div className="flex flex-col gap-1 min-w-0">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.contextSummaryTitle' as MsgKey)}
            </span>
            <div className="flex items-baseline gap-2">
              <span className="font-title text-title-md tabular-nums text-on-surface">
                {usedPct}%
              </span>
              <span className="font-code text-code-sm tabular-nums text-on-surface-variant">
                {fmtTok(displayUsed)} / {fmtTok(budget)} tokens
              </span>
            </div>
          </div>
          <Button
            size="sm"
            variant="secondary"
            disabled={loading}
            onClick={() => void load()}
          >
            <Icon name="refresh" size={14} spin={loading} />
          </Button>
        </div>

        <div className="flex h-3 w-full overflow-hidden rounded-full bg-surface-container">
          {activeCats.map((cat) => {
            const pct = Math.max(1, (cat.tokens / barBase) * 100);
            const vis = CAT_VISUALS[cat.id];
            return (
              <div
                key={cat.id}
                style={{ width: `${pct}%` }}
                title={`${t(`workbench.contextCat.${cat.id}` as MsgKey)}: ${fmtTok(cat.tokens)} tokens`}
                className={cx('h-full transition-all duration-300', vis.barClass)}
              />
            );
          })}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 font-label text-[11px] text-on-surface-variant tabular-nums">
          <span>
            {t('telemetry.free')}: {fmtTok(freeTokens)}
          </span>
          {typeof kvRate === 'number' && (
            <span>
              {t('telemetry.kvHit')}: {(kvRate * 100).toFixed(1)}%
            </span>
          )}
          <span>
            {t('telemetry.horizon')}: {data?.horizon_step ?? 0}
          </span>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-diff-del/40 bg-diff-del-bg px-3 py-2 font-body text-body-sm text-diff-del">
          {error}
        </div>
      )}

      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <h3 className="font-label text-label-md text-on-surface">
            {t('workbench.contextBreakdownTitle' as MsgKey)}
          </h3>
          {estTotal > 0 && (
            <span className="font-code text-[11px] tabular-nums text-on-surface-variant">
              ~{fmtTok(estTotal)} est.
            </span>
          )}
        </div>

        <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-low/40 overflow-hidden">
          {categories.map((cat) => {
            const vis = CAT_VISUALS[cat.id];
            const pct = budget > 0 ? ((cat.tokens / budget) * 100).toFixed(1) : '0.0';
            return (
              <div
                key={cat.id}
                className="flex items-center justify-between gap-2 px-3 py-2"
              >
                <div className="flex min-w-0 items-center gap-2">
                  <span className={cx('h-2 w-2 rounded-full shrink-0', vis.dotClass)} />
                  <Icon name={vis.icon} size={14} className="shrink-0 text-on-surface-variant" />
                  <span className="truncate font-body text-body-sm text-on-surface">
                    {t(`workbench.contextCat.${cat.id}` as MsgKey)}
                  </span>
                  {cat.items > 0 && (
                    <span className="rounded bg-surface-container px-1 py-0 font-code text-[11px] tabular-nums text-on-surface-variant">
                      {cat.items}
                    </span>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2 font-code text-code-sm tabular-nums">
                  <span className={cat.tokens > 0 ? 'text-on-surface' : 'text-on-surface-variant/60'}>
                    {fmtTok(cat.tokens)}
                  </span>
                  <span className="w-12 text-right text-[11px] text-on-surface-variant">
                    {pct}%
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {topTools.length > 0 && (
        <div className="flex flex-col gap-2">
          <h3 className="font-label text-label-md text-on-surface">
            {t('workbench.contextTopTools' as MsgKey)}
          </h3>
          <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-low/40 overflow-hidden">
            {topTools.map((tool) => (
              <div key={tool.name} className="flex items-center justify-between gap-2 px-3 py-2">
                <div className="flex min-w-0 flex-col">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-code text-code-sm text-on-surface">
                      {tool.name}
                    </span>
                    {tool.calls > 0 && (
                      <span className="rounded bg-surface-container px-1 py-0 font-code text-[11px] tabular-nums text-on-surface-variant">
                        ×{tool.calls}
                      </span>
                    )}
                  </div>
                  <span className="font-code text-[11px] tabular-nums text-on-surface-variant">
                    schema {fmtTok(tool.schema_tokens)} · call {fmtTok(tool.call_tokens)} · out{' '}
                    {fmtTok(tool.result_tokens)}
                  </span>
                </div>
                <span className="shrink-0 font-code text-code-sm tabular-nums text-on-surface">
                  {fmtTok(tool.total_tokens)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {segments.length > 0 && (
        <div className="flex flex-col gap-2">
          <h3 className="font-label text-label-md text-on-surface">
            {t('workbench.contextSegments' as MsgKey)}
          </h3>
          <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-low/40 overflow-hidden">
            {segments.map((seg) => (
              <div key={seg.segment_id} className="flex items-center justify-between gap-2 px-3 py-2">
                <div className="flex min-w-0 flex-col">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-body text-body-sm text-on-surface">
                      {seg.goal || seg.segment_id}
                    </span>
                    {seg.folded && (
                      <span className="rounded bg-surface-container px-1 py-0 font-label text-[11px] text-on-surface-variant">
                        {t('workbench.contextFoldedBadge' as MsgKey)}
                      </span>
                    )}
                  </div>
                  <span className="font-code text-[11px] tabular-nums text-on-surface-variant">
                    steps {seg.start_step}–{seg.end_step}
                  </span>
                </div>
                <Button
                  size="sm"
                  variant={seg.pinned ? 'primary' : 'ghost'}
                  disabled={pinBusyId === seg.segment_id}
                  onClick={() => void togglePin(seg.segment_id, seg.pinned)}
                >
                  <Icon name="push_pin" size={13} />
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}
    </ScrollArea>
  );
}
