/**
 * useModelSelectorData — loads configured providers, live discovered models,
 * synced/hidden model lists, and profile metadata for `ModelSelectorPopover`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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
} from '../ModelEditModal';
import {
  loadLocalProviderProfiles,
  parseProviderProfilesJson,
  persistLocalProviderProfiles,
  resolveProviderDisplayName,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import type { SelectorModelOption } from './ModelSelectorSearchResults';

/** Provider/model catalog state, live discovery, and search filtering for `ModelSelectorPopover`. */
export function useModelSelectorData({
  client,
  open,
  refreshToken,
  panelProvider,
  modelQuery,
}: {
  client: TobiRpcClient;
  open: boolean;
  refreshToken: number;
  panelProvider: string;
  modelQuery: string;
}) {
  const [providers, setProviders] = useState<ProviderSummary[]>([]);
  const [syncedModels, setSyncedModels] = useState<SyncedModelsMap>(() => loadLocalSyncedModels());
  const [liveModels, setLiveModels] = useState<Record<string, string[]>>({});
  const [fetchingProvider, setFetchingProvider] = useState<string | null>(null);
  const [hiddenByProvider, setHiddenByProvider] = useState<HiddenModelsMap>(() =>
    loadLocalHiddenModels(),
  );
  const [modelProfiles, setModelProfiles] = useState<ModelProfilesMap>(() =>
    loadLocalModelProfiles(),
  );
  const [providerProfiles, setProviderProfiles] = useState<ProviderProfilesMap>(() =>
    loadLocalProviderProfiles(),
  );
  const fetchedSetRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    setSyncedModels(loadLocalSyncedModels());
    setHiddenByProvider(loadLocalHiddenModels());
    setModelProfiles(loadLocalModelProfiles());
    setProviderProfiles(loadLocalProviderProfiles());
    let alive = true;
    void Promise.all([
      client.call('provider.list', {}).catch(() => null),
      client.call('config.get', { key: 'provider_models', scope: 'user' }).catch(() => null),
      client.call('config.get', { key: 'hidden_models', scope: 'user' }).catch(() => null),
      client.call('config.get', { key: 'model_profiles_json', scope: 'user' }).catch(() => null),
      client.call('config.get', { key: 'provider_profiles_json', scope: 'user' }).catch(() => null),
    ]).then(([listRes, pmRes, hmRes, mpRes, ppRes]) => {
      if (!alive) return;
      if (listRes && Array.isArray(listRes.providers)) setProviders(listRes.providers);
      const remoteModels = normalizeStringListMap(pmRes?.value);
      if (Object.keys(remoteModels).length > 0) {
        const merged = { ...loadLocalSyncedModels(), ...remoteModels };
        setSyncedModels(merged);
        persistLocalSyncedModels(merged);
      }
      const remoteHidden = normalizeStringListMap(hmRes?.value);
      if (Object.keys(remoteHidden).length > 0) {
        const merged = { ...loadLocalHiddenModels(), ...remoteHidden };
        setHiddenByProvider(merged);
        persistLocalHiddenModels(merged);
      }
      const rawProfiles = mpRes?.value;
      if (typeof rawProfiles === 'string' && rawProfiles.trim()) {
        try {
          const parsed = JSON.parse(rawProfiles);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            const merged = { ...loadLocalModelProfiles(), ...(parsed as ModelProfilesMap) };
            setModelProfiles(merged);
            persistLocalModelProfiles(merged);
          }
        } catch {
          /* ignore malformed stored JSON */
        }
      }
      const remoteProvProfiles = parseProviderProfilesJson(ppRes?.value);
      if (Object.keys(remoteProvProfiles).length > 0) {
        const mergedProvProfiles = { ...loadLocalProviderProfiles(), ...remoteProvProfiles };
        setProviderProfiles(mergedProvProfiles);
        persistLocalProviderProfiles(mergedProvProfiles);
      }
    });
    return () => {
      alive = false;
    };
  }, [client, open, refreshToken]);

  const sortedProviders = useMemo(
    () =>
      [...providers].sort((a, b) => Number(Boolean(b.is_default)) - Number(Boolean(a.is_default))),
    [providers],
  );

  const fetchLiveModelsForProvider = useCallback(
    async (prov: ProviderSummary, force = false) => {
      if (!force && fetchedSetRef.current.has(prov.name)) return;
      fetchedSetRef.current.add(prov.name);
      setFetchingProvider(prov.name);
      try {
        const res = await client.call('provider.models', {
          provider: prov.name,
          protocol: prov.protocol,
          api_base: prov.api_base || undefined,
        });
        const ids = (res.models ?? []).map((m) => (m.id ?? m.name ?? '').trim()).filter(Boolean);
        if (ids.length > 0) setLiveModels((prev) => ({ ...prev, [prov.name]: ids }));
      } catch {
        /* ignore offline / unconfigured provider probe failures */
      } finally {
        setFetchingProvider((cur) => (cur === prov.name ? null : cur));
      }
    },
    [client],
  );

  const activePanelProv =
    sortedProviders.find((p) => p.name === panelProvider) ?? sortedProviders[0] ?? null;

  useEffect(() => {
    if (!open || !activePanelProv) return;
    if (activePanelProv.has_key || activePanelProv.protocol === 'ollama') {
      void fetchLiveModelsForProvider(activePanelProv, false);
    }
  }, [activePanelProv, fetchLiveModelsForProvider, open]);

  const modelsByProvider = useMemo(() => {
    const map = new Map<string, SelectorModelOption[]>();
    for (const p of sortedProviders) {
      const hiddenSet = new Set(hiddenByProvider[p.name] ?? []);
      const ids = Array.from(
        new Set(
          [
            p.default_model,
            ...(syncedModels[p.name] ?? []),
            ...(liveModels[p.name] ?? []),
          ].filter((id): id is string => Boolean(id && id.trim())),
        ),
      );
      const list: SelectorModelOption[] = [];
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
  }, [hiddenByProvider, liveModels, modelProfiles, sortedProviders, syncedModels]);

  const panelModels = useMemo(
    () => (activePanelProv ? (modelsByProvider.get(activePanelProv.name) ?? []) : []),
    [activePanelProv, modelsByProvider],
  );

  const groupedSearchResults = useMemo(() => {
    const q = modelQuery.trim().toLowerCase();
    if (!q) return null;
    const groups: { provider: ProviderSummary; models: SelectorModelOption[] }[] = [];
    for (const p of sortedProviders) {
      const all = modelsByProvider.get(p.name) ?? [];
      const provDisplay = resolveProviderDisplayName(p.name, p.name, providerProfiles);
      const provMatch = p.name.toLowerCase().includes(q) || provDisplay.toLowerCase().includes(q);
      const matches = provMatch
        ? all
        : all.filter(
            (m) => m.displayName.toLowerCase().includes(q) || m.modelId.toLowerCase().includes(q),
          );
      if (matches.length > 0) groups.push({ provider: p, models: matches });
    }
    return groups;
  }, [modelQuery, modelsByProvider, providerProfiles, sortedProviders]);

  return {
    sortedProviders,
    activePanelProv,
    fetchingProvider,
    fetchLiveModelsForProvider,
    modelsByProvider,
    panelModels,
    groupedSearchResults,
    modelProfiles,
    providerProfiles,
  };
}
