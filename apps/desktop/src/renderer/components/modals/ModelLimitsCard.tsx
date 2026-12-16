/**
 * ModelLimitsCard — context/input/output token limit presets, reasoning effort
 * selector, and streaming toggle inside `ModelEditModal`.
 */
import type { Dispatch, SetStateAction } from 'react';
import type { PricingGetResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { TokenLimitField } from '../ModelEditFields';
import {
  CONTEXT_PRESETS,
  INPUT_PRESETS,
  OUTPUT_PRESETS,
  type ModelProfileOverride,
} from '../modelProfileStore';
import { ActionSpinIcon, Button, Checkbox, Icon, Select, Tooltip, cx } from '../ui';
import { formatLimitsSource } from './modelEditUtils';

/** Editor section for model token limits, reasoning effort, and streaming. */
export function ModelLimitsCard({
  draft,
  setDraft,
  usingCustomLimits,
  pricingInfo,
  syncingPrice,
  onMarkCustomLimits,
  onUseSyncedLimits,
  onSync,
}: {
  draft: ModelProfileOverride;
  setDraft: Dispatch<SetStateAction<ModelProfileOverride>>;
  usingCustomLimits: boolean;
  pricingInfo: PricingGetResult | null;
  syncingPrice: boolean;
  onMarkCustomLimits: () => void;
  onUseSyncedLimits: () => void;
  onSync: () => void;
}) {
  const { t } = useI18n();

  return (
    <>
      <section className="flex flex-col gap-3 rounded-xl border border-hairline bg-surface-container-low/50 p-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="font-label text-label-md text-on-surface">
              {t('modelEdit.limitsSection')}
            </span>
            <span
              className={cx(
                'rounded-full px-2 py-0 font-label text-label-sm',
                usingCustomLimits
                  ? 'bg-primary/15 text-primary'
                  : pricingInfo?.synced_limits
                    ? 'bg-diff-add-bg text-diff-add'
                    : 'bg-surface-container text-on-surface-variant',
              )}
            >
              {usingCustomLimits
                ? t('modelEdit.limitsSourceCustom')
                : pricingInfo?.synced_limits
                  ? t('modelEdit.sourceSynced', {
                      source: formatLimitsSource(pricingInfo.synced_limits_source, t),
                    })
                  : t('modelEdit.limitsSourceAuto')}
            </span>
          </div>
          <div className="flex items-center gap-1">
            {usingCustomLimits && pricingInfo?.synced_limits && (
              <Button variant="secondary" size="sm" onClick={onUseSyncedLimits}>
                {t('modelEdit.useSyncedLimits')}
              </Button>
            )}
            <button
              type="button"
              disabled={syncingPrice}
              onClick={onSync}
              className="inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container disabled:opacity-50"
            >
              <ActionSpinIcon name="sync" size={14} spinning={syncingPrice} />
              <span>{t('modelEdit.syncLimits')}</span>
            </button>
          </div>
        </div>

        {usingCustomLimits && pricingInfo?.synced_limits && (
          <p className="rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-[11px] text-on-surface-variant">
            {t('modelEdit.syncedLimitsRef', {
              source: formatLimitsSource(pricingInfo.synced_limits_source, t),
              context:
                pricingInfo.synced_limits.context_window != null
                  ? pricingInfo.synced_limits.context_window.toLocaleString()
                  : '—',
              output:
                pricingInfo.synced_limits.max_output_tokens != null
                  ? pricingInfo.synced_limits.max_output_tokens.toLocaleString()
                  : '—',
            })}
          </p>
        )}

        <TokenLimitField
          label={t('modelEdit.contextWindow')}
          value={draft.contextWindow}
          placeholder={
            pricingInfo?.synced_limits?.context_window != null
              ? String(pricingInfo.synced_limits.context_window)
              : '200000'
          }
          presets={CONTEXT_PRESETS}
          onChange={(contextWindow) => {
            onMarkCustomLimits();
            setDraft((p) => ({ ...p, contextWindow, customTokenLimits: true }));
          }}
        />
        <TokenLimitField
          label={t('modelEdit.maxInput')}
          value={draft.maxInputTokens}
          placeholder={
            pricingInfo?.synced_limits?.max_input_tokens != null
              ? String(pricingInfo.synced_limits.max_input_tokens)
              : t('modelEdit.maxInputPlaceholder')
          }
          presets={INPUT_PRESETS}
          onChange={(maxInputTokens) => {
            onMarkCustomLimits();
            setDraft((p) => ({ ...p, maxInputTokens, customTokenLimits: true }));
          }}
        />
        <TokenLimitField
          label={t('modelEdit.maxOutput')}
          value={draft.maxOutputTokens}
          placeholder={
            pricingInfo?.synced_limits?.max_output_tokens != null
              ? String(pricingInfo.synced_limits.max_output_tokens)
              : t('modelEdit.maxOutputPlaceholder')
          }
          presets={OUTPUT_PRESETS}
          onChange={(maxOutputTokens) => {
            onMarkCustomLimits();
            setDraft((p) => ({ ...p, maxOutputTokens, customTokenLimits: true }));
          }}
        />
      </section>

      <div className="flex items-center justify-between gap-3 rounded-xl border border-hairline bg-surface-container-low/50 px-2 py-2">
        <label htmlFor="me-effort" className="font-label text-label-md text-on-surface">
          {t('modelEdit.reasoningEffort')}
        </label>
        <Select<ModelProfileOverride['reasoningEffort']>
          id="me-effort"
          label={t('modelEdit.reasoningEffort')}
          value={draft.reasoningEffort}
          onChange={(reasoningEffort) => setDraft((p) => ({ ...p, reasoningEffort }))}
          align="right"
          buttonClassName="bg-surface-container-lowest"
          options={[
            { value: '', label: t('modelEdit.effortDefault') },
            { value: 'off', label: t('modelEdit.effortOff') },
            { value: 'low', label: t('modelEdit.effortLow') },
            { value: 'medium', label: t('modelEdit.effortMedium') },
            { value: 'high', label: t('modelEdit.effortHigh') },
            { value: 'max', label: t('modelEdit.effortMax') },
          ]}
        />
      </div>

      <div className="flex items-center justify-between gap-3 rounded-xl border border-hairline bg-surface-container-low/50 px-3 py-3">
        <div className="flex items-center gap-2">
          <Checkbox
            checked={draft.streaming}
            onChange={(streaming) => setDraft((p) => ({ ...p, streaming }))}
            label={t('modelEdit.streaming')}
          />
          <Tooltip label={t('modelEdit.streamingHint')}>
            <Icon name="help_outline" size={15} className="text-on-surface-variant" />
          </Tooltip>
        </div>
      </div>
    </>
  );
}
