/**
 * modelEditUtils — pure helpers for formatting pricing/capability source labels
 * and normalizing `pricing.refresh` responses in `ModelEditModal`.
 */
import type {
  CapabilitiesSource,
  LimitsSource,
  PricingGetResult,
  PricingRefreshResult,
} from '../../../rpc/protocol';
import type { MsgKey } from '../../i18n';

/** Translate a backend `LimitsSource` identifier into a localized label. */
export function formatLimitsSource(
  src: LimitsSource | null | undefined,
  t: (k: MsgKey) => string,
): string {
  if (src === 'provider_models') return t('modelEdit.sourceLabelProvider');
  if (src === 'remote_cache') return t('modelEdit.sourceLabelCatalog');
  if (src === 'well_known') return t('modelEdit.sourceLabelWellKnown');
  return src || 'auto';
}

/** Translate a backend `CapabilitiesSource` identifier into a localized label. */
export function formatCapsSource(
  src: CapabilitiesSource | null | undefined,
  t: (k: MsgKey) => string,
): string {
  if (src === 'provider_models') return t('modelEdit.sourceLabelProvider');
  if (src === 'models_dev') return t('modelEdit.sourceLabelModelsDev');
  if (src === 'openrouter') return t('modelEdit.sourceLabelOpenRouter');
  if (src === 'litellm') return t('modelEdit.sourceLabelLiteLLM');
  if (src === 'remote_cache') return t('modelEdit.sourceLabelCatalog');
  return src || 'auto';
}

/** Normalize a `pricing.refresh` payload into the `PricingGetResult` shape. */
export function normalizePricingRefreshResult(
  res: PricingRefreshResult,
  modelId: string,
): PricingGetResult {
  const fallbackSyncedRates =
    res.synced_rates !== undefined
      ? res.synced_rates
      : res.pricing_source &&
          res.pricing_source !== 'estimated_ratio' &&
          res.pricing_source !== 'user_override'
        ? (res.rates ?? null)
        : null;

  return {
    model: res.model ?? modelId,
    pricing_source: res.pricing_source ?? 'estimated_ratio',
    rates: res.rates ?? { p_cached: 0, p_uncached: 0, p_cache_write: 0, p_output: 0 },
    has_user_override: Boolean(res.has_user_override),
    user_override_key: res.user_override_key ?? null,
    user_override_rates: res.user_override_rates ?? null,
    synced_source: res.synced_source ?? res.pricing_source ?? 'estimated_ratio',
    synced_rates: fallbackSyncedRates,
    context_window: res.context_window ?? null,
    max_input_tokens: res.max_input_tokens ?? null,
    max_output_tokens: res.max_output_tokens ?? null,
    limits_source: res.limits_source ?? 'default',
    has_user_limits_override: Boolean(res.has_user_limits_override),
    user_limits_override_key: res.user_limits_override_key ?? null,
    user_override_limits: res.user_override_limits ?? null,
    synced_limits_source: res.synced_limits_source ?? null,
    synced_limits: res.synced_limits ?? null,
    synced_capabilities: res.synced_capabilities ?? null,
    capabilities_source: res.capabilities_source ?? null,
  };
}
