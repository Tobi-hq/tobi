/**
 * useProviderModelActions — per-model add, hide, profile save/reset, and
 * backend CostModel pricing synchronization handlers for `ProviderManager`.
 */
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import {
  buildBackendPricingEntry,
  modelProfileKey,
  persistLocalHiddenModels,
  persistLocalModelProfiles,
  persistLocalSyncedModels,
  type HiddenModelsMap,
  type ModelProfileOverride,
  type ModelProfilesMap,
  type SyncedModelsMap,
} from '../ModelEditModal';
import { useFeedback } from '../ui';
import type { useProviderManagerState } from './useProviderManagerState';

type ProviderManagerState = ReturnType<typeof useProviderManagerState>;

/** Build per-model catalog and pricing mutation callbacks. */
export function useProviderModelActions(
  client: TobiRpcClient,
  state: ProviderManagerState,
  onProvidersChanged?: () => void,
) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const persistSyncedMap = (next: SyncedModelsMap) => {
    state.setSyncedModels(next);
    persistLocalSyncedModels(next);
    void client.call('config.set', { key: 'provider_models', value: next, scope: 'user' }).catch(() => {});
  };

  const persistHiddenMap = (next: HiddenModelsMap) => {
    state.setHiddenByProvider(next);
    persistLocalHiddenModels(next);
    void client.call('config.set', { key: 'hidden_models', value: next, scope: 'user' }).catch(() => {});
  };

  const addCustomModel = () => {
    if (!state.active) return;
    const id = state.newModelId.trim();
    if (!id) return;
    const existing = state.syncedModels[state.active.name] ?? [];
    const nextIds = existing.includes(id) ? existing : [id, ...existing];
    persistSyncedMap({ ...state.syncedModels, [state.active.name]: nextIds });
    const curHidden = state.hiddenByProvider[state.active.name] ?? [];
    if (curHidden.includes(id)) {
      persistHiddenMap({
        ...state.hiddenByProvider,
        [state.active.name]: curHidden.filter((m) => m !== id),
      });
    }
    state.patchProvider(state.active.name, { defaultModel: id });
    onProvidersChanged?.();
    state.setNewModelId('');
    state.setAddModelOpen(false);
  };

  const hideModel = (providerName: string, modelId: string) => {
    const curHidden = state.hiddenByProvider[providerName] ?? [];
    if (curHidden.includes(modelId)) return;
    persistHiddenMap({ ...state.hiddenByProvider, [providerName]: [...curHidden, modelId] });
    onProvidersChanged?.();
  };

  const syncBackendPricing = async (
    modelId: string,
    pricingEntry: Record<string, number> | null,
    extraKeyToClear?: string | null,
  ) => {
    try {
      const existing = await client
        .call('config.get', { key: 'pricing', scope: 'user' })
        .catch(() => ({ value: undefined }) as Record<string, unknown>);
      const rawPricing =
        existing?.value && typeof existing.value === 'object' && !Array.isArray(existing.value)
          ? ({ ...(existing.value as Record<string, unknown>) } as Record<string, unknown>)
          : {};
      if (extraKeyToClear && extraKeyToClear !== modelId) delete rawPricing[extraKeyToClear];
      if (pricingEntry) rawPricing[modelId] = pricingEntry;
      else delete rawPricing[modelId];
      await client.call('config.set', { key: 'pricing', value: rawPricing, scope: 'user' });
    } catch {
      /* non-fatal if backend pricing sync is unavailable */
    }
  };

  const saveModelProfile = async (
    providerName: string,
    modelId: string,
    nextProfile: ModelProfileOverride,
    extraOverrideKeyToClear?: string | null,
  ) => {
    const nextMap: ModelProfilesMap = {
      ...state.modelProfiles,
      [modelProfileKey(providerName, modelId)]: nextProfile,
    };
    state.setModelProfiles(nextMap);
    persistLocalModelProfiles(nextMap);
    state.setEditingModelId(null);
    toast(t('modelEdit.saved', { model: nextProfile.displayName || modelId }), { tone: 'success' });
    try {
      await client.call('config.set', {
        key: 'model_profiles_json',
        value: JSON.stringify(nextMap),
        scope: 'user',
      });
    } catch {
      /* local copy preserved */
    }
    await syncBackendPricing(modelId, buildBackendPricingEntry(nextProfile), extraOverrideKeyToClear);
  };

  const resetModelProfile = async (
    providerName: string,
    modelId: string,
    extraOverrideKeyToClear?: string | null,
  ) => {
    const nextMap: ModelProfilesMap = { ...state.modelProfiles };
    delete nextMap[modelProfileKey(providerName, modelId)];
    state.setModelProfiles(nextMap);
    persistLocalModelProfiles(nextMap);
    state.setEditingModelId(null);
    try {
      await client.call('config.set', {
        key: 'model_profiles_json',
        value: JSON.stringify(nextMap),
        scope: 'user',
      });
    } catch {
      /* local copy preserved */
    }
    await syncBackendPricing(modelId, null, extraOverrideKeyToClear);
  };

  return {
    persistSyncedMap,
    persistHiddenMap,
    addCustomModel,
    hideModel,
    saveModelProfile,
    resetModelProfile,
  };
}
