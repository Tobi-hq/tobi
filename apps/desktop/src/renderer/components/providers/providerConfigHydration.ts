/**
 * providerConfigHydration — fetches user-scoped provider/model configuration keys
 * from `tobi-app-server` and merges them cleanly with localStorage caches.
 */
import type { TobiRpcClient } from '../../../rpc/client';
import {
  loadLocalProviderProfiles,
  parseProviderProfilesJson,
  persistLocalProviderProfiles,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import {
  loadLocalHiddenModels,
  loadLocalModelProfiles,
  loadLocalSyncedModels,
  normalizeStringListMap,
  persistLocalHiddenModels,
  persistLocalModelProfiles,
  persistLocalSyncedModels,
  type HiddenModelsMap,
  type ModelProfilesMap,
  type SyncedModelsMap,
} from '../ModelEditModal';
import {
  normalizeProviderNameList,
  persistLocalDisabledProviders,
  persistLocalHiddenProviders,
} from './providerHelpers';

export interface HydratedProviderConfigs {
  syncedModels?: SyncedModelsMap;
  hiddenByProvider?: HiddenModelsMap;
  hiddenProviders?: string[];
  disabledProviders?: string[];
  modelProfiles?: ModelProfilesMap;
  providerProfiles?: ProviderProfilesMap;
}

/** Fetch user-scoped provider/model config entries and merge with localStorage. */
export async function fetchAndMergeProviderConfigs(
  client: TobiRpcClient,
): Promise<HydratedProviderConfigs> {
  const [pmRes, hmRes, mpRes, hpRes, dpRes, ppRes] = await Promise.all([
    client.call('config.get', { key: 'provider_models', scope: 'user' }).catch(() => null),
    client.call('config.get', { key: 'hidden_models', scope: 'user' }).catch(() => null),
    client.call('config.get', { key: 'model_profiles_json', scope: 'user' }).catch(() => null),
    client.call('config.get', { key: 'hidden_providers', scope: 'user' }).catch(() => null),
    client.call('config.get', { key: 'disabled_providers', scope: 'user' }).catch(() => null),
    client.call('config.get', { key: 'provider_profiles_json', scope: 'user' }).catch(() => null),
  ]);

  const out: HydratedProviderConfigs = {};

  const remoteModels = normalizeStringListMap(pmRes?.value);
  if (Object.keys(remoteModels).length > 0) {
    const merged = { ...loadLocalSyncedModels(), ...remoteModels };
    persistLocalSyncedModels(merged);
    out.syncedModels = merged;
  }

  const remoteHidden = normalizeStringListMap(hmRes?.value);
  if (Object.keys(remoteHidden).length > 0) {
    const merged = { ...loadLocalHiddenModels(), ...remoteHidden };
    persistLocalHiddenModels(merged);
    out.hiddenByProvider = merged;
  }

  if (Array.isArray(hpRes?.value)) {
    const nextHidden = normalizeProviderNameList(hpRes.value);
    persistLocalHiddenProviders(nextHidden);
    out.hiddenProviders = nextHidden;
  }

  if (Array.isArray(dpRes?.value)) {
    const nextDisabled = normalizeProviderNameList(dpRes.value);
    persistLocalDisabledProviders(nextDisabled);
    out.disabledProviders = nextDisabled;
  }

  const rawProfiles = mpRes?.value;
  if (typeof rawProfiles === 'string' && rawProfiles.trim()) {
    try {
      const parsed = JSON.parse(rawProfiles);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const merged = { ...loadLocalModelProfiles(), ...(parsed as ModelProfilesMap) };
        persistLocalModelProfiles(merged);
        out.modelProfiles = merged;
      }
    } catch {
      /* ignore malformed stored JSON */
    }
  }

  const remoteProvProfiles = parseProviderProfilesJson(ppRes?.value);
  if (Object.keys(remoteProvProfiles).length > 0) {
    const mergedProv: ProviderProfilesMap = {
      ...loadLocalProviderProfiles(),
      ...remoteProvProfiles,
    };
    persistLocalProviderProfiles(mergedProv);
    out.providerProfiles = mergedProv;
  }

  return out;
}
