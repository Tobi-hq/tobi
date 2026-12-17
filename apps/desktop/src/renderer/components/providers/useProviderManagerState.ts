/**
 * useProviderManagerState — manages RPC provider loading, user config hydration,
 * capability lookup, and derived family/search filtering for `ProviderManager`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ProviderPreset, ProviderProtocolOption } from '../../../rpc/protocol';
import {
  loadLocalProviderProfiles,
  resolveProviderAvatar,
  resolveProviderDisplayName,
  type ProviderAvatarSpec,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import {
  loadLocalHiddenModels,
  loadLocalModelProfiles,
  loadLocalSyncedModels,
  modelProfileKey,
  type HiddenModelsMap,
  type ModelProfilesMap,
  type SyncedCapabilitiesMap,
  type SyncedModelsMap,
} from '../ModelEditModal';
import { fetchAndMergeProviderConfigs } from './providerConfigHydration';
import {
  FALLBACK_PRESETS,
  FALLBACK_PROTOCOLS,
  buildEntries,
  loadLocalDisabledProviders,
  loadLocalHiddenProviders,
  slug,
  type ModelGroup,
  type ProviderEntry,
  type WireFormat,
} from './providerHelpers';

/** Complete state container and derived views for `ProviderManager`. */
export function useProviderManagerState(
  client: TobiRpcClient,
  refreshToken: number,
  initialProviderName?: string | null,
) {
  const [presets, setPresets] = useState<ProviderPreset[]>(FALLBACK_PRESETS);
  const [protocols, setProtocols] = useState<ProviderProtocolOption[]>(FALLBACK_PROTOCOLS);
  const [providers, setProviders] = useState<ProviderEntry[]>([]);
  const [hiddenProviders, setHiddenProviders] = useState<string[]>(() => loadLocalHiddenProviders());
  const [disabledProviders, setDisabledProviders] = useState<string[]>(() =>
    loadLocalDisabledProviders(),
  );
  const [providersError, setProvidersError] = useState<string | null>(null);
  const [credentialBackend, setCredentialBackend] = useState<string | null>(null);
  const [selectedName, setSelectedName] = useState('');
  const [syncedModels, setSyncedModels] = useState<SyncedModelsMap>(() => loadLocalSyncedModels());
  const [hiddenByProvider, setHiddenByProvider] = useState<HiddenModelsMap>(() =>
    loadLocalHiddenModels(),
  );
  const [modelsError, setModelsError] = useState<Record<string, string>>({});
  const [syncingModels, setSyncingModels] = useState(false);
  const [apiKeys, setApiKeys] = useState<Record<string, string>>({});
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterOpen, setFilterOpen] = useState(false);
  const [familyFilter, setFamilyFilter] = useState<string | null>(null);
  const [collapsedFamilies, setCollapsedFamilies] = useState<Record<string, boolean>>({});
  const [addModelOpen, setAddModelOpen] = useState(false);
  const [newModelId, setNewModelId] = useState('');
  const [docsOpen, setDocsOpen] = useState(false);

  const [apiSettingsOpen, setApiSettingsOpen] = useState(false);
  const [cacheTokenThreshold, setCacheTokenThreshold] = useState(1024);
  const [cacheTtl, setCacheTtl] = useState('5');
  const [cacheLastN, setCacheLastN] = useState(2);
  const [cacheSystem, setCacheSystem] = useState(true);
  const [savingApiSettings, setSavingApiSettings] = useState(false);

  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState('');
  const [newWire, setNewWire] = useState<WireFormat>('openai_chat');
  const [newHost, setNewHost] = useState('');
  const [newKey, setNewKey] = useState('');
  const [addError, setAddError] = useState<string | null>(null);
  const [savingProvider, setSavingProvider] = useState(false);
  const [pendingRemove, setPendingRemove] = useState<ProviderEntry | null>(null);

  const [modelProfiles, setModelProfiles] = useState<ModelProfilesMap>(() =>
    loadLocalModelProfiles(),
  );
  const [syncedCaps, setSyncedCaps] = useState<SyncedCapabilitiesMap>({});
  const [providerProfiles, setProviderProfiles] = useState<ProviderProfilesMap>(() =>
    loadLocalProviderProfiles(),
  );
  const [editingModelId, setEditingModelId] = useState<string | null>(null);
  const [draftDisplayName, setDraftDisplayName] = useState('');
  const [draftAvatar, setDraftAvatar] = useState<ProviderAvatarSpec | null>(null);
  const [builtinAvatarOpen, setBuiltinAvatarOpen] = useState(false);
  const [avatarUploadError, setAvatarUploadError] = useState<string | null>(null);
  const avatarFileInputRef = useRef<HTMLInputElement>(null);

  const loadProviders = useCallback(
    async (preferredName?: string) => {
      try {
        const res = await client.call('provider.list', {});
        const nextPresets =
          res.presets && res.presets.length > 0 ? res.presets : FALLBACK_PRESETS;
        setPresets(nextPresets);
        const nextProtocols =
          res.protocols && res.protocols.length > 0 ? res.protocols : FALLBACK_PROTOCOLS;
        setProtocols(nextProtocols);
        const rawCredBackend = (res as { credential_backend?: unknown }).credential_backend;
        if (typeof rawCredBackend === 'string' && rawCredBackend.trim()) {
          setCredentialBackend(rawCredBackend.trim());
        }
        const entries = buildEntries(nextPresets, res.providers);
        setProviders(entries);
        setSelectedName((cur) => {
          const target = preferredName || initialProviderName || cur || res.default_provider || '';
          if (target && entries.some((e) => e.name === target)) return target;
          return entries[0]?.name || '';
        });
        setProvidersError(null);
      } catch (e) {
        setProvidersError(e instanceof Error ? e.message : String(e));
      }
    },
    [client, initialProviderName],
  );

  useEffect(() => {
    void loadProviders();
  }, [loadProviders]);

  useEffect(() => {
    if (refreshToken > 0) void loadProviders(initialProviderName ?? undefined);
  }, [initialProviderName, loadProviders, refreshToken]);

  useEffect(() => {
    if (!initialProviderName) return;
    setAdding(false);
    setSelectedName(initialProviderName);
  }, [initialProviderName]);

  useEffect(() => {
    let alive = true;
    void fetchAndMergeProviderConfigs(client).then((res) => {
      if (!alive) return;
      if (res.syncedModels) setSyncedModels(res.syncedModels);
      if (res.hiddenByProvider) setHiddenByProvider(res.hiddenByProvider);
      if (res.hiddenProviders) setHiddenProviders(res.hiddenProviders);
      if (res.disabledProviders) setDisabledProviders(res.disabledProviders);
      if (res.modelProfiles) setModelProfiles(res.modelProfiles);
      if (res.providerProfiles) setProviderProfiles(res.providerProfiles);
    });
    return () => {
      alive = false;
    };
  }, [client]);

  const hiddenProviderSet = useMemo(() => new Set(hiddenProviders), [hiddenProviders]);
  const disabledProviderSet = useMemo(() => new Set(disabledProviders), [disabledProviders]);
  const visibleProviders = useMemo(
    () =>
      providers
        .filter((p) => p.custom || p.source === 'plugin' || !hiddenProviderSet.has(p.name))
        .map((p) => ({
          ...p,
          enabled: p.source === 'plugin' ? p.enabled && !disabledProviderSet.has(p.name) : p.enabled && !disabledProviderSet.has(p.name),
        })),
    [disabledProviderSet, hiddenProviderSet, providers],
  );
  const hiddenPresetsList = useMemo(
    () => presets.filter((p) => hiddenProviderSet.has(p.name)),
    [hiddenProviderSet, presets],
  );
  const active =
    visibleProviders.find((p) => p.name === selectedName) ?? visibleProviders[0] ?? null;
  const activeKey = active ? (apiKeys[active.name] ?? '') : '';
  const activeHiddenList = useMemo(
    () => (active ? (hiddenByProvider[active.name] ?? []) : []),
    [active, hiddenByProvider],
  );
  const activeSyncedIds = active ? (syncedModels[active.name] ?? []) : [];

  useEffect(() => {
    if (!active || activeSyncedIds.length === 0) return undefined;
    let cancelled = false;
    void client
      .call('pricing.capabilities', {
        provider: active.name,
        models: activeSyncedIds,
        auto_fetch: true,
      })
      .then((res) => {
        if (cancelled || !res?.capabilities) return;
        setSyncedCaps((prev) => {
          const next = { ...prev };
          for (const [mid, item] of Object.entries(res.capabilities)) {
            if (item?.spec) {
              next[modelProfileKey(active.name, mid)] = {
                spec: item.spec,
                source: item.source ?? null,
              };
            }
          }
          return next;
        });
      })
      .catch(() => {
        /* non-fatal if older backend lacks pricing.capabilities */
      });
    return () => {
      cancelled = true;
    };
  }, [active?.name, activeSyncedIds, client]);

  const families = useMemo<ModelGroup[]>(() => {
    if (!active) return [];
    const ids = syncedModels[active.name] ?? [];
    const grouped = new Map<string, { name: string; icon: string }[]>();
    for (const id of ids) {
      const defaultFamily = id.includes('/') ? id.split('/')[0] : active.name;
      const prof = modelProfiles[modelProfileKey(active.name, id)];
      const groupName = prof?.groupName?.trim() || defaultFamily;
      const list = grouped.get(groupName) ?? [];
      list.push({ name: id, icon: active.icon });
      grouped.set(groupName, list);
    }
    return Array.from(grouped.entries()).map(([family, models]) => ({ family, models }));
  }, [active, modelProfiles, syncedModels]);

  const totalModelCount = useMemo(
    () =>
      families.reduce(
        (acc, g) => acc + g.models.filter((m) => !activeHiddenList.includes(m.name)).length,
        0,
      ),
    [activeHiddenList, families],
  );

  useEffect(() => {
    if (totalModelCount > 8) setSearchOpen(true);
  }, [active?.name, totalModelCount]);

  const visibleGroups = useMemo(() => {
    if (!active) return [];
    const q = searchQuery.trim().toLowerCase();
    return families
      .filter((g) => !familyFilter || g.family === familyFilter)
      .map((g) => ({
        ...g,
        models: g.models.filter((m) => {
          if (activeHiddenList.includes(m.name)) return false;
          if (!q) return true;
          const prof = modelProfiles[modelProfileKey(active.name, m.name)];
          const display = prof?.displayName?.toLowerCase() ?? '';
          return m.name.toLowerCase().includes(q) || display.includes(q);
        }),
      }))
      .filter((g) => g.models.length > 0);
  }, [active, activeHiddenList, families, familyFilter, modelProfiles, searchQuery]);

  const patchProvider = useCallback((name: string, patch: Partial<ProviderEntry>) => {
    setProviders((prev) => prev.map((p) => (p.name === name ? { ...p, ...patch } : p)));
  }, []);

  const openActiveApiSettings = useCallback(() => {
    if (!active) return;
    const id = slug(active.name);
    setDraftDisplayName(resolveProviderDisplayName(active.name, active.label, providerProfiles));
    setDraftAvatar(resolveProviderAvatar(active.name, providerProfiles));
    setBuiltinAvatarOpen(false);
    setAvatarUploadError(null);
    setCacheTokenThreshold(1024);
    setCacheTtl('5');
    setCacheLastN(2);
    setCacheSystem(true);
    setApiSettingsOpen(true);
    void Promise.all([
      client.call('config.get', { key: `providers.${id}.cache_token_threshold`, scope: 'user' }).catch(() => null),
      client.call('config.get', { key: `providers.${id}.cache_ttl_minutes`, scope: 'user' }).catch(() => null),
      client.call('config.get', { key: `providers.${id}.cache_last_n_messages`, scope: 'user' }).catch(() => null),
      client.call('config.get', { key: `providers.${id}.cache_system_messages`, scope: 'user' }).catch(() => null),
    ]).then(([tRes, ttlRes, lastRes, sysRes]) => {
      if (typeof tRes?.value === 'number' && Number.isFinite(tRes.value)) {
        setCacheTokenThreshold(tRes.value);
      }
      if (typeof ttlRes?.value === 'number' && Number.isFinite(ttlRes.value)) {
        setCacheTtl(String(ttlRes.value));
      }
      if (typeof lastRes?.value === 'number' && Number.isFinite(lastRes.value)) {
        setCacheLastN(lastRes.value);
      }
      if (typeof sysRes?.value === 'boolean') {
        setCacheSystem(sysRes.value);
      }
    });
  }, [active, client, providerProfiles]);

  return {
    providers,
    protocols,
    hiddenProviders,
    setHiddenProviders,
    disabledProviders,
    setDisabledProviders,
    providersError,
    credentialBackend,
    setSelectedName,
    syncedModels,
    setSyncedModels,
    hiddenByProvider,
    setHiddenByProvider,
    modelsError,
    setModelsError,
    syncingModels,
    setSyncingModels,
    apiKeys,
    setApiKeys,
    checking,
    setChecking,
    saving,
    setSaving,
    statusMsg,
    setStatusMsg,
    searchOpen,
    setSearchOpen,
    searchQuery,
    setSearchQuery,
    filterOpen,
    setFilterOpen,
    familyFilter,
    setFamilyFilter,
    collapsedFamilies,
    setCollapsedFamilies,
    addModelOpen,
    setAddModelOpen,
    newModelId,
    setNewModelId,
    docsOpen,
    setDocsOpen,
    apiSettingsOpen,
    setApiSettingsOpen,
    cacheTokenThreshold,
    setCacheTokenThreshold,
    cacheTtl,
    setCacheTtl,
    cacheLastN,
    setCacheLastN,
    cacheSystem,
    setCacheSystem,
    savingApiSettings,
    setSavingApiSettings,
    adding,
    setAdding,
    newName,
    setNewName,
    newWire,
    setNewWire,
    newHost,
    setNewHost,
    newKey,
    setNewKey,
    addError,
    setAddError,
    savingProvider,
    setSavingProvider,
    pendingRemove,
    setPendingRemove,
    modelProfiles,
    setModelProfiles,
    syncedCaps,
    setSyncedCaps,
    providerProfiles,
    setProviderProfiles,
    editingModelId,
    setEditingModelId,
    draftDisplayName,
    setDraftDisplayName,
    draftAvatar,
    setDraftAvatar,
    builtinAvatarOpen,
    setBuiltinAvatarOpen,
    avatarUploadError,
    setAvatarUploadError,
    avatarFileInputRef,
    hiddenProviderSet,
    visibleProviders,
    hiddenPresetsList,
    active,
    activeKey,
    families,
    totalModelCount,
    visibleGroups,
    loadProviders,
    patchProvider,
    openActiveApiSettings,
  };
}
