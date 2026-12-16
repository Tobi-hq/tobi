/**
 * useComposerModels — loads and syncs provider/model catalogs and display
 * profiles for the Composer model selector popover.
 */
import { useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ProviderSummary } from '../../../rpc/protocol';
import {
  loadLocalHiddenModels,
  loadLocalModelProfiles,
  loadLocalSyncedModels,
  normalizeStringListMap,
  persistLocalHiddenModels,
  persistLocalModelProfiles,
  persistLocalSyncedModels,
  resolveModelDisplayName,
  type HiddenModelsMap,
  type ModelProfilesMap,
  type SyncedModelsMap,
} from '../modelProfileStore';
import {
  loadLocalProviderProfiles,
  parseProviderProfilesJson,
  persistLocalProviderProfiles,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import type { ProviderModelItem } from './ComposerModelPopover';

/** Manage provider & model catalog state, RPC config sync, and filtered views. */
export function useComposerModels({
  client,
  providers,
  provider,
  model,
  modelOpen,
  panelProvider,
  modelQuery,
}: {
  client?: TobiRpcClient;
  providers: ProviderSummary[];
  provider?: string | null;
  model?: string;
  modelOpen: boolean;
  panelProvider: string;
  modelQuery: string;
}) {
  const [syncedModels, setSyncedModels] = useState<SyncedModelsMap>(() => loadLocalSyncedModels());
  const [hiddenByProvider, setHiddenByProvider] = useState<HiddenModelsMap>(() =>
    loadLocalHiddenModels(),
  );
  const [modelProfiles, setModelProfiles] = useState<ModelProfilesMap>(() =>
    loadLocalModelProfiles(),
  );
  const [providerProfiles, setProviderProfiles] = useState<ProviderProfilesMap>(() =>
    loadLocalProviderProfiles(),
  );

  useEffect(() => {
    setSyncedModels(loadLocalSyncedModels());
    setHiddenByProvider(loadLocalHiddenModels());
    setModelProfiles(loadLocalModelProfiles());
    setProviderProfiles(loadLocalProviderProfiles());
  }, [modelOpen, providers]);

  useEffect(() => {
    if (!client) return;
    let alive = true;
    void Promise.all([
      client.call('config.get', { key: 'provider_models', scope: 'user' }).catch(() => null),
      client.call('config.get', { key: 'hidden_models', scope: 'user' }).catch(() => null),
      client.call('config.get', { key: 'model_profiles_json', scope: 'user' }).catch(() => null),
      client.call('config.get', { key: 'provider_profiles_json', scope: 'user' }).catch(() => null),
    ]).then(([pmRes, hmRes, mpRes, ppRes]) => {
      if (!alive) return;

      const remoteModels = normalizeStringListMap(pmRes?.value);
      if (Object.keys(remoteModels).length > 0) {
        const mergedModels = { ...loadLocalSyncedModels(), ...remoteModels };
        setSyncedModels(mergedModels);
        persistLocalSyncedModels(mergedModels);
      }

      const remoteHidden = normalizeStringListMap(hmRes?.value);
      if (Object.keys(remoteHidden).length > 0) {
        const mergedHidden = { ...loadLocalHiddenModels(), ...remoteHidden };
        setHiddenByProvider(mergedHidden);
        persistLocalHiddenModels(mergedHidden);
      }

      const rawProfiles = mpRes?.value;
      if (typeof rawProfiles === 'string' && rawProfiles.trim()) {
        try {
          const parsed = JSON.parse(rawProfiles);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            const mergedProfiles = {
              ...loadLocalModelProfiles(),
              ...(parsed as ModelProfilesMap),
            };
            setModelProfiles(mergedProfiles);
            persistLocalModelProfiles(mergedProfiles);
          }
        } catch {
          /* ignore malformed stored JSON */
        }
      }

      const remoteProvProfiles = parseProviderProfilesJson(ppRes?.value);
      if (Object.keys(remoteProvProfiles).length > 0) {
        const mergedProvProfiles = {
          ...loadLocalProviderProfiles(),
          ...remoteProvProfiles,
        };
        setProviderProfiles(mergedProvProfiles);
        persistLocalProviderProfiles(mergedProvProfiles);
      }
    });
    return () => {
      alive = false;
    };
  }, [client, modelOpen]);

  const sortedProviders = useMemo(
    () =>
      [...providers].sort((a, b) => Number(Boolean(b.is_default)) - Number(Boolean(a.is_default))),
    [providers],
  );

  const defaultProv = useMemo(
    () => providers.find((p) => p.is_default) ?? providers[0] ?? null,
    [providers],
  );
  const activeProviderName = provider || defaultProv?.name || '';
  const activeModelId = model?.trim() || defaultProv?.default_model || '';

  const modelsByProvider = useMemo(() => {
    const map = new Map<string, ProviderModelItem[]>();
    for (const p of sortedProviders) {
      const hiddenSet = new Set(hiddenByProvider[p.name] ?? []);
      const ids = Array.from(
        new Set(
          [p.default_model, ...(syncedModels[p.name] ?? [])].filter(
            (id): id is string => Boolean(id && id.trim()),
          ),
        ),
      );
      const list: ProviderModelItem[] = [];
      for (const id of ids) {
        if (hiddenSet.has(id) && id !== p.default_model) continue;
        list.push({
          modelId: id,
          displayName: resolveModelDisplayName(p.name, id, modelProfiles),
          isDefault: id === p.default_model,
        });
      }
      map.set(p.name, list);
    }
    return map;
  }, [hiddenByProvider, modelProfiles, sortedProviders, syncedModels]);

  const activePanelProv =
    sortedProviders.find((p) => p.name === panelProvider) ?? sortedProviders[0] ?? null;

  const panelModels = useMemo(
    () => (activePanelProv ? (modelsByProvider.get(activePanelProv.name) ?? []) : []),
    [activePanelProv, modelsByProvider],
  );

  const filteredPanelModels = useMemo(() => {
    const q = modelQuery.trim().toLowerCase();
    if (!q) return panelModels;
    return panelModels.filter(
      (m) => m.displayName.toLowerCase().includes(q) || m.modelId.toLowerCase().includes(q),
    );
  }, [modelQuery, panelModels]);

  return {
    providerProfiles,
    modelProfiles,
    sortedProviders,
    activeProviderName,
    activeModelId,
    modelsByProvider,
    activePanelProv,
    panelModels,
    filteredPanelModels,
  };
}
