/**
 * useModelEditState — manages draft overrides, `pricing.get` hydration,
 * `pricing.refresh` catalog sync, and reset/save handlers for `ModelEditModal`.
 */
import { useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { PricingGetResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  hasAnyTierRate,
  hasCustomTokenLimits,
  ratesToPricingTiers,
  type ModelProfileOverride,
  type SyncedCapabilitiesEntry,
} from '../modelProfileStore';
import { normalizePricingRefreshResult } from './modelEditUtils';

/** State and RPC sync handlers for `ModelEditModal`. */
export function useModelEditState({
  open,
  client,
  providerName,
  modelId,
  initialProfile,
  syncedCapabilities,
  onSave,
}: {
  open: boolean;
  client: TobiRpcClient;
  providerName: string;
  modelId: string;
  initialProfile: ModelProfileOverride;
  syncedCapabilities?: SyncedCapabilitiesEntry | null;
  onSave: (next: ModelProfileOverride, extraOverrideKeyToClear?: string | null) => void;
}) {
  const { t } = useI18n();
  const [draft, setDraft] = useState<ModelProfileOverride>(initialProfile);
  const [usingCustomPricing, setUsingCustomPricing] = useState<boolean>(() =>
    hasAnyTierRate(initialProfile.pricingTiers),
  );
  const usingCustomRef = useRef(usingCustomPricing);
  const [usingCustomLimits, setUsingCustomLimits] = useState<boolean>(() =>
    hasCustomTokenLimits(initialProfile),
  );
  const usingCustomLimitsRef = useRef(usingCustomLimits);
  const [usingCustomCaps, setUsingCustomCaps] = useState<boolean>(() =>
    Boolean(initialProfile.customCapabilities),
  );
  const usingCustomCapsRef = useRef(usingCustomCaps);
  const [pricingInfo, setPricingInfo] = useState<PricingGetResult | null>(null);
  const [syncingPrice, setSyncingPrice] = useState(false);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);

  const setCustomPricingMode = (next: boolean) => {
    usingCustomRef.current = next;
    setUsingCustomPricing(next);
  };
  const setCustomLimitsMode = (next: boolean) => {
    usingCustomLimitsRef.current = next;
    setUsingCustomLimits(next);
  };
  const setCustomCapsMode = (next: boolean) => {
    usingCustomCapsRef.current = next;
    setUsingCustomCaps(next);
  };

  const effectiveSyncedCaps = pricingInfo?.synced_capabilities ?? syncedCapabilities?.spec ?? null;
  const effectiveSyncedCapsSource =
    pricingInfo?.capabilities_source ?? syncedCapabilities?.source ?? null;

  useEffect(() => {
    if (!open) return undefined;
    const initCustomPrice = hasAnyTierRate(initialProfile.pricingTiers);
    const initCustomLimits = hasCustomTokenLimits(initialProfile);
    const initCustomCaps = Boolean(initialProfile.customCapabilities);
    setDraft(
      initCustomLimits
        ? initialProfile
        : {
            ...initialProfile,
            contextWindow: null,
            maxInputTokens: null,
            maxOutputTokens: null,
            customTokenLimits: false,
          },
    );
    setPricingInfo(null);
    setSyncNotice(null);
    setCustomPricingMode(initCustomPrice);
    setCustomLimitsMode(initCustomLimits);
    setCustomCapsMode(initCustomCaps);

    let cancelled = false;
    void client
      .call('pricing.get', { model: modelId, provider: providerName, auto_fetch: true })
      .then((res) => {
        if (cancelled) return;
        setPricingInfo(res);
        setDraft((p) => {
          let next = p;
          if (!usingCustomRef.current) {
            if (res.has_user_override && res.user_override_rates) {
              setCustomPricingMode(true);
              next = {
                ...next,
                currency: '$',
                pricingUnit: '1M',
                pricingTiers: ratesToPricingTiers(res.user_override_rates),
              };
            } else if (res.synced_rates && res.synced_source !== 'estimated_ratio') {
              next = {
                ...next,
                currency: '$',
                pricingUnit: '1M',
                pricingTiers: ratesToPricingTiers(res.synced_rates),
              };
            }
          }
          if (!usingCustomLimitsRef.current) {
            if (res.has_user_limits_override && res.user_override_limits) {
              setCustomLimitsMode(true);
              next = {
                ...next,
                contextWindow: res.user_override_limits.context_window,
                maxInputTokens: res.user_override_limits.max_input_tokens,
                maxOutputTokens: res.user_override_limits.max_output_tokens,
                customTokenLimits: true,
              };
            } else if (res.synced_limits) {
              next = {
                ...next,
                contextWindow: res.synced_limits.context_window,
                maxInputTokens: res.synced_limits.max_input_tokens,
                maxOutputTokens: res.synced_limits.max_output_tokens,
                customTokenLimits: false,
              };
            }
          }
          if (!usingCustomCapsRef.current && res.synced_capabilities) {
            next = {
              ...next,
              types: { ...res.synced_capabilities.types },
              capabilities: { ...res.synced_capabilities.capabilities },
              modalities: { ...res.synced_capabilities.modalities },
              customCapabilities: false,
            };
          }
          return next;
        });
      })
      .catch((e) => {
        if (cancelled) return;
        const msg = e instanceof Error ? e.message : String(e);
        if (/method|not found|-32601/i.test(msg)) setSyncNotice(t('modelEdit.serverOutdated'));
      });

    return () => {
      cancelled = true;
    };
  }, [open, client, modelId, providerName, initialProfile, t]);

  const handleSyncPrice = async () => {
    setSyncingPrice(true);
    setSyncNotice(null);
    try {
      const res = await client.call('pricing.refresh', { model: modelId, provider: providerName });
      const nextInfo = normalizePricingRefreshResult(res, modelId);
      setPricingInfo(nextInfo);

      const hasSyncedRates = Boolean(
        nextInfo.synced_rates && nextInfo.synced_source !== 'estimated_ratio',
      );
      const hasSyncedLimits = Boolean(
        nextInfo.synced_limits &&
          (nextInfo.synced_limits.context_window != null ||
            nextInfo.synced_limits.max_input_tokens != null ||
            nextInfo.synced_limits.max_output_tokens != null),
      );
      const hasSyncedCaps = Boolean(nextInfo.synced_capabilities);

      setDraft((p) => {
        let next = p;
        if (hasSyncedRates && !usingCustomRef.current && nextInfo.synced_rates) {
          next = {
            ...next,
            currency: '$',
            pricingUnit: '1M',
            pricingTiers: ratesToPricingTiers(nextInfo.synced_rates),
          };
        }
        if (hasSyncedLimits && !usingCustomLimitsRef.current && nextInfo.synced_limits) {
          next = {
            ...next,
            contextWindow: nextInfo.synced_limits.context_window,
            maxInputTokens: nextInfo.synced_limits.max_input_tokens,
            maxOutputTokens: nextInfo.synced_limits.max_output_tokens,
            customTokenLimits: false,
          };
        }
        if (hasSyncedCaps && !usingCustomCapsRef.current && nextInfo.synced_capabilities) {
          next = {
            ...next,
            types: { ...nextInfo.synced_capabilities.types },
            capabilities: { ...nextInfo.synced_capabilities.capabilities },
            modalities: { ...nextInfo.synced_capabilities.modalities },
            customCapabilities: false,
          };
        }
        return next;
      });

      if (hasSyncedRates) {
        setSyncNotice(
          usingCustomRef.current
            ? t('modelEdit.syncSuccessCustomKept', { count: res.entries })
            : t('modelEdit.syncSuccess', { count: res.entries }),
        );
      } else if (hasSyncedLimits) {
        setSyncNotice(t('modelEdit.syncLimitsMatched', { count: res.entries }));
      } else if (hasSyncedCaps) {
        setSyncNotice(t('modelEdit.syncCapsMatched', { count: res.entries }));
      } else {
        setSyncNotice(t('modelEdit.syncNoMatch', { count: res.entries }));
      }
    } catch (e) {
      setSyncNotice(
        t('modelEdit.syncFailed', { error: e instanceof Error ? e.message : String(e) }),
      );
    } finally {
      setSyncingPrice(false);
    }
  };

  const handleUseSyncedLimits = () => {
    setCustomLimitsMode(false);
    setSyncNotice(null);
    setDraft((p) => ({
      ...p,
      contextWindow: pricingInfo?.synced_limits?.context_window ?? null,
      maxInputTokens: pricingInfo?.synced_limits?.max_input_tokens ?? null,
      maxOutputTokens: pricingInfo?.synced_limits?.max_output_tokens ?? null,
      customTokenLimits: false,
    }));
  };

  const handleUseSyncedCaps = () => {
    setCustomCapsMode(false);
    setSyncNotice(null);
    if (!effectiveSyncedCaps) {
      setDraft((p) => ({ ...p, customCapabilities: false }));
      return;
    }
    setDraft((p) => ({
      ...p,
      types: { ...effectiveSyncedCaps.types },
      capabilities: { ...effectiveSyncedCaps.capabilities },
      modalities: { ...effectiveSyncedCaps.modalities },
      customCapabilities: false,
    }));
  };

  const handleUseSyncedPrice = () => {
    setCustomPricingMode(false);
    setSyncNotice(null);
    if (pricingInfo?.synced_rates) {
      setDraft((p) => ({
        ...p,
        currency: '$',
        pricingUnit: '1M',
        pricingTiers: ratesToPricingTiers(pricingInfo.synced_rates!),
      }));
      return;
    }
    setDraft((p) => ({
      ...p,
      pricingTiers: [{ minInputTokens: 0, input: '', output: '', cacheRead: '', cacheWrite: '' }],
    }));
  };

  const handleSave = () => {
    const saveCustom = usingCustomPricing && hasAnyTierRate(draft.pricingTiers);
    const saveCustomLimits =
      usingCustomLimits &&
      (draft.contextWindow != null ||
        draft.maxInputTokens != null ||
        draft.maxOutputTokens != null);
    const toSave: ModelProfileOverride = {
      ...draft,
      contextWindow: saveCustomLimits ? draft.contextWindow : null,
      maxInputTokens: saveCustomLimits ? draft.maxInputTokens : null,
      maxOutputTokens: saveCustomLimits ? draft.maxOutputTokens : null,
      customTokenLimits: saveCustomLimits,
      customCapabilities: usingCustomCaps,
      pricingTiers: saveCustom
        ? draft.pricingTiers
        : [{ minInputTokens: 0, input: '', output: '', cacheRead: '', cacheWrite: '' }],
    };
    const extraKey =
      pricingInfo?.user_override_key ?? pricingInfo?.user_limits_override_key ?? null;
    onSave(toSave, extraKey);
  };

  return {
    draft,
    setDraft,
    usingCustomPricing,
    usingCustomLimits,
    usingCustomCaps,
    pricingInfo,
    syncingPrice,
    syncNotice,
    effectiveSyncedCaps,
    effectiveSyncedCapsSource,
    setCustomPricingMode,
    setCustomLimitsMode,
    setCustomCapsMode,
    handleSyncPrice,
    handleUseSyncedLimits,
    handleUseSyncedCaps,
    handleUseSyncedPrice,
    handleSave,
  };
}
