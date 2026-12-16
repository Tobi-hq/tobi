/**
 * ModelPricingCard — currency/unit toggles, tiered input/output/cache pricing
 * inputs, and catalog price sync inside `ModelEditModal`.
 */
import type { Dispatch, SetStateAction } from 'react';
import type { PricingGetResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { formatRate, type ModelProfileOverride, type PricingTier } from '../modelProfileStore';
import { ActionSpinIcon, Button, Icon, IconTipButton, Segmented, cx } from '../ui';

/** Editor card for currency, token unit, and tiered token pricing. */
export function ModelPricingCard({
  draft,
  setDraft,
  usingCustomPricing,
  pricingInfo,
  syncingPrice,
  syncNotice,
  onMarkCustomPricing,
  onUseSyncedPrice,
  onSync,
}: {
  draft: ModelProfileOverride;
  setDraft: Dispatch<SetStateAction<ModelProfileOverride>>;
  usingCustomPricing: boolean;
  pricingInfo: PricingGetResult | null;
  syncingPrice: boolean;
  syncNotice: string | null;
  onMarkCustomPricing: () => void;
  onUseSyncedPrice: () => void;
  onSync: () => void;
}) {
  const { t } = useI18n();
  const unitSuffix =
    draft.pricingUnit === '1K'
      ? `${draft.currency} / ${t('modelEdit.unit1K')}`
      : `${draft.currency} / ${t('modelEdit.unit1M')}`;

  const updateTier = (idx: number, patch: Partial<PricingTier>) => {
    onMarkCustomPricing();
    setDraft((prev) => ({
      ...prev,
      pricingTiers: prev.pricingTiers.map((tier, i) => (i === idx ? { ...tier, ...patch } : tier)),
    }));
  };

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-hairline bg-surface-container-low/50 p-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-label text-label-md text-on-surface">
            {t('modelEdit.pricingSection')}
          </span>
          <span
            className={cx(
              'rounded-full px-2 py-0 font-label text-label-sm',
              usingCustomPricing
                ? 'bg-primary/15 text-primary'
                : pricingInfo?.synced_rates
                  ? 'bg-diff-add-bg text-diff-add'
                  : 'bg-surface-container text-on-surface-variant',
            )}
          >
            {usingCustomPricing
              ? t('modelEdit.sourceCustom')
              : pricingInfo?.synced_rates
                ? t('modelEdit.sourceSynced', { source: pricingInfo.synced_source })
                : t('modelEdit.sourceUnsynced')}
          </span>
        </div>
        <div className="flex items-center gap-1">
          {usingCustomPricing && pricingInfo?.synced_rates && (
            <Button variant="secondary" size="sm" onClick={onUseSyncedPrice}>
              {t('modelEdit.useSyncedPrice')}
            </Button>
          )}
          <button
            type="button"
            disabled={syncingPrice}
            onClick={onSync}
            className="inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container disabled:opacity-50"
          >
            <ActionSpinIcon name="sync" size={14} spinning={syncingPrice} />
            <span>{t('modelEdit.syncPrice')}</span>
          </button>
        </div>
      </div>

      {usingCustomPricing && pricingInfo?.synced_rates && (
        <p className="rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-[11px] text-on-surface-variant">
          {t('modelEdit.syncedRef', {
            source: pricingInfo.synced_source,
            input: `$${formatRate(pricingInfo.synced_rates.p_uncached)}`,
            output: `$${formatRate(pricingInfo.synced_rates.p_output)}`,
            cache: `$${formatRate(pricingInfo.synced_rates.p_cached)}`,
          })}
        </p>
      )}

      {syncNotice && (
        <p className="font-body text-body-sm text-on-surface-variant">{syncNotice}</p>
      )}

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('modelEdit.currency')}
          </span>
          <Segmented<ModelProfileOverride['currency']>
            label={t('modelEdit.currency')}
            value={draft.currency}
            onChange={(currency) => {
              onMarkCustomPricing();
              setDraft((p) => ({ ...p, currency }));
            }}
            options={[
              { value: '$', label: '$' },
              { value: '¥', label: '¥' },
              { value: '€', label: '€' },
            ]}
          />
        </div>

        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('modelEdit.pricingUnit')}
          </span>
          <Segmented<ModelProfileOverride['pricingUnit']>
            label={t('modelEdit.pricingUnit')}
            value={draft.pricingUnit}
            onChange={(pricingUnit) => {
              onMarkCustomPricing();
              setDraft((p) => ({ ...p, pricingUnit }));
            }}
            options={[
              { value: '1M', label: t('modelEdit.unit1M') },
              { value: '1K', label: t('modelEdit.unit1K') },
            ]}
          />
        </div>
      </div>

      <p className="font-body text-body-sm leading-relaxed text-on-surface-variant">
        {t('modelEdit.pricingHint')}
      </p>

      {draft.pricingTiers.map((tier, idx) => (
        <div
          key={idx}
          className="flex flex-col gap-2 rounded-md border border-hairline bg-surface-container-lowest p-2"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex flex-col">
              <span className="font-label text-label-md text-on-surface">
                {t('modelEdit.tierTitle', { index: idx + 1 })}
              </span>
              <span className="font-body text-body-sm text-on-surface-variant">
                {idx === 0 ? t('modelEdit.tierFromZero') : t('modelEdit.tierFromTokens')}
              </span>
            </div>
            {idx > 0 && (
              <div className="flex items-center gap-1">
                <input
                  type="number"
                  min={1}
                  value={tier.minInputTokens || ''}
                  placeholder="200000"
                  onChange={(e) =>
                    updateTier(idx, { minInputTokens: Math.max(0, Number(e.target.value) || 0) })
                  }
                  className="w-28 rounded-sm border border-hairline bg-surface-container-low px-2 py-1 text-right font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                />
                <IconTipButton
                  icon="delete"
                  label={t('modelEdit.removeTier')}
                  onClick={() => {
                    onMarkCustomPricing();
                    setDraft((p) => ({
                      ...p,
                      pricingTiers: p.pricingTiers.filter((_, i) => i !== idx),
                    }));
                  }}
                />
              </div>
            )}
          </div>

          {(
            [
              ['input', t('modelEdit.inputPrice'), '0.15'],
              ['output', t('modelEdit.outputPrice'), '0.60'],
              ['cacheRead', t('modelEdit.cacheReadPrice'), t('modelEdit.useInputPrice')],
              ['cacheWrite', t('modelEdit.cacheWritePrice'), t('modelEdit.useInputPrice')],
            ] as const
          ).map(([field, label, placeholder]) => (
            <div key={field} className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">{label}</span>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  min={0}
                  step="any"
                  value={tier[field]}
                  placeholder={placeholder}
                  onChange={(e) => updateTier(idx, { [field]: e.target.value })}
                  className="min-w-0 flex-1 rounded-sm border border-hairline bg-surface-container-lowest px-3 py-1 font-code text-code-sm text-on-surface placeholder:text-on-surface-variant/70 focus:border-primary focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
                />
                <span className="shrink-0 font-body text-body-sm text-on-surface-variant whitespace-nowrap">
                  {unitSuffix}
                </span>
              </div>
            </div>
          ))}
        </div>
      ))}

      <button
        type="button"
        onClick={() => {
          onMarkCustomPricing();
          setDraft((p) => ({
            ...p,
            pricingTiers: [
              ...p.pricingTiers,
              { minInputTokens: 200_000, input: '', output: '', cacheRead: '', cacheWrite: '' },
            ],
          }));
        }}
        className="flex w-full items-center justify-center gap-1 rounded-md border border-dashed border-hairline py-2 font-label text-label-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
      >
        <Icon name="add" size={16} />
        <span>{t('modelEdit.addTier')}</span>
      </button>
    </section>
  );
}
