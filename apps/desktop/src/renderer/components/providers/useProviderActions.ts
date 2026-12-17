/**
 * useProviderActions — encapsulates RPC mutation handlers for `ProviderManager`:
 * discovering models, saving/removing/toggling providers, restoring presets,
 * and delegating model-level actions to `useProviderModelActions`.
 */
import type { TobiRpcClient } from '../../../rpc/client';
import type { ProviderPreset } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  persistLocalProviderProfiles,
  resolveProviderDisplayName,
} from '../ProviderAvatar';
import { useFeedback } from '../ui';
import {
  modelProfileKey,
  persistLocalModelProfiles,
  type ModelProfilesMap,
} from '../ModelEditModal';
import {
  persistLocalDisabledProviders,
  persistLocalHiddenProviders,
  slug,
  type ProviderEntry,
} from './providerHelpers';
import type { useProviderManagerState } from './useProviderManagerState';
import { useProviderModelActions } from './useProviderModelActions';

type ProviderManagerState = ReturnType<typeof useProviderManagerState>;

/** Build all provider and model mutation handlers for `ProviderManager`. */
export function useProviderActions(
  client: TobiRpcClient,
  state: ProviderManagerState,
  onProvidersChanged?: () => void,
) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const modelActions = useProviderModelActions(client, state, onProvidersChanged);

  const persistHiddenProvidersList = async (next: string[]) => {
    state.setHiddenProviders(next);
    persistLocalHiddenProviders(next);
    try {
      await client.call('config.set', { key: 'hidden_providers', value: next, scope: 'user' });
    } catch {
      /* local copy preserved */
    }
  };

  const discoverModels = async (p: ProviderEntry, announce = false) => {
    state.setSyncingModels(true);
    state.setModelsError((prev) => ({ ...prev, [p.name]: '' }));
    try {
      const res = await client.call('provider.models', {
        provider: p.name,
        protocol: p.wire,
        api_base: p.host.trim() || undefined,
        api_key: state.apiKeys[p.name]?.trim() || undefined,
      });
      const discovered = res.models ?? [];
      const ids = Array.from(
        new Set(discovered.map((m) => String(m.id ?? m.name ?? '').trim()).filter(Boolean)),
      );
      if (discovered.length > 0) {
        state.setSyncedCaps((prev) => {
          const next = { ...prev };
          for (const m of discovered) {
            const id = String(m.id ?? m.name ?? '').trim();
            if (id && m.capabilities_spec) {
              next[modelProfileKey(p.name, id)] = {
                spec: m.capabilities_spec,
                source: m.capabilities_source ?? null,
              };
            }
          }
          return next;
        });
      }
      if (!res.error || ids.length > 0) {
        modelActions.persistSyncedMap({ ...state.syncedModels, [p.name]: ids });
        onProvidersChanged?.();
      }
      state.setModelsError((prev) => ({ ...prev, [p.name]: res.error ?? '' }));
      if (ids.length > 8) state.setSearchOpen(true);
      if (announce) {
        state.setStatusMsg(res.error ? res.error : t('providers.connectedModels', { count: ids.length }));
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      state.setModelsError((prev) => ({ ...prev, [p.name]: msg }));
      if (announce) state.setStatusMsg(msg);
    } finally {
      state.setSyncingModels(false);
    }
  };

  const checkConnection = async () => {
    if (!state.active) return;
    state.setChecking(true);
    state.setStatusMsg(null);
    try {
      await discoverModels(state.active, true);
    } finally {
      state.setChecking(false);
    }
  };

  const saveProvider = async (setDefault = false) => {
    if (!state.active) return;
    state.setSaving(true);
    state.setStatusMsg(null);
    try {
      await client.call('provider.set', {
        name: state.active.name,
        protocol: state.active.wire,
        api_base: state.active.host.trim() || undefined,
        default_model: state.active.defaultModel.trim() || undefined,
        api_key: state.activeKey.trim() || undefined,
        set_default: setDefault || undefined,
        scope: 'user',
      });
      state.setApiKeys((prev) => ({ ...prev, [state.active!.name]: '' }));
      await state.loadProviders(state.active.name);
      onProvidersChanged?.();
      toast(
        setDefault
          ? t('providers.savedDefault', { name: state.active.label })
          : t('providers.saved', { name: state.active.label }),
        { tone: 'success' },
      );
    } catch (e) {
      state.setStatusMsg(e instanceof Error ? e.message : String(e));
    } finally {
      state.setSaving(false);
    }
  };

  const applyDefaultModel = async (modelName: string) => {
    if (!state.active) return;
    const nextModel = state.active.defaultModel === modelName ? '' : modelName;
    state.patchProvider(state.active.name, { defaultModel: nextModel });
    if (!nextModel) return;
    try {
      await client.call('provider.set', {
        name: state.active.name,
        protocol: state.active.wire,
        api_base: state.active.host.trim() || undefined,
        default_model: nextModel,
        scope: 'user',
      });
      await state.loadProviders(state.active.name);
      onProvidersChanged?.();
      toast(t('providers.defaultModelUpdated', { model: nextModel }), { tone: 'success' });
    } catch (e) {
      state.setStatusMsg(e instanceof Error ? e.message : String(e));
    }
  };

  const toggleProviderEnabled = async (nextEnabled: boolean) => {
    if (!state.active) return;
    const prevDisabled = state.disabledProviders;
    const nextDisabled = nextEnabled
      ? prevDisabled.filter((n) => n !== state.active!.name)
      : Array.from(new Set([...prevDisabled, state.active.name]));
    state.setDisabledProviders(nextDisabled);
    persistLocalDisabledProviders(nextDisabled);
    state.patchProvider(state.active.name, { enabled: nextEnabled });
    try {
      await client.call('config.set', {
        key: 'disabled_providers',
        value: nextDisabled,
        scope: 'user',
      });
      if (nextEnabled && !state.active.configured && state.active.host.trim()) {
        await client.call('provider.set', {
          name: state.active.name,
          protocol: state.active.wire,
          api_base: state.active.host.trim(),
          default_model: state.active.defaultModel.trim() || undefined,
          api_key: state.activeKey.trim() || undefined,
          scope: 'user',
        });
        state.setApiKeys((prev) => ({ ...prev, [state.active!.name]: '' }));
        await state.loadProviders(state.active.name);
      }
      onProvidersChanged?.();
      toast(
        t('plugins.toggledNotice', {
          id: resolveProviderDisplayName(
            state.active.name,
            state.active.label,
            state.providerProfiles,
          ),
          state: nextEnabled ? t('plugins.stateEnabled') : t('plugins.stateDisabled'),
        }),
        { tone: 'success' },
      );
    } catch (e) {
      state.setDisabledProviders(prevDisabled);
      persistLocalDisabledProviders(prevDisabled);
      state.patchProvider(state.active.name, { enabled: !nextEnabled });
      state.setStatusMsg(e instanceof Error ? e.message : String(e));
    }
  };

  const restorePreset = async (preset: ProviderPreset) => {
    await persistHiddenProvidersList(state.hiddenProviders.filter((n) => n !== preset.name));
    state.setAdding(false);
    state.setSelectedName(preset.name);
    toast(t('providers.restored', { name: preset.label }), { tone: 'success' });
    onProvidersChanged?.();
  };

  const clearProviderProfileEntry = (providerName: string) => {
    if (!(providerName in state.providerProfiles)) return;
    const nextProvProfiles = { ...state.providerProfiles };
    delete nextProvProfiles[providerName];
    state.setProviderProfiles(nextProvProfiles);
    persistLocalProviderProfiles(nextProvProfiles);
    void client
      .call('config.set', {
        key: 'provider_profiles_json',
        value: JSON.stringify(nextProvProfiles),
        scope: 'user',
      })
      .catch(() => {});
  };

  const confirmRemoveProvider = async () => {
    const target = state.pendingRemove;
    if (!target) return;
    state.setSaving(true);
    state.setStatusMsg(null);
    const nextFallback = state.visibleProviders.find((p) => p.name !== target.name)?.name ?? '';
    try {
      if (target.configured || target.hasKey || target.custom) {
        await client.call('provider.remove', {
          name: target.name,
          remove_credential: true,
          scope: 'all',
        });
      }
      if (!target.custom && !state.hiddenProviders.includes(target.name)) {
        await persistHiddenProvidersList([...state.hiddenProviders, target.name]);
      }
      state.setApiKeys((prev) => {
        if (!(target.name in prev)) return prev;
        const next = { ...prev };
        delete next[target.name];
        return next;
      });
      if (target.name in state.syncedModels) {
        const nextSynced = { ...state.syncedModels };
        delete nextSynced[target.name];
        modelActions.persistSyncedMap(nextSynced);
      }
      if (target.name in state.hiddenByProvider) {
        const nextHiddenModels = { ...state.hiddenByProvider };
        delete nextHiddenModels[target.name];
        modelActions.persistHiddenMap(nextHiddenModels);
      }
      const prefix = `${target.name}::`;
      if (Object.keys(state.modelProfiles).some((k) => k.startsWith(prefix))) {
        const nextProfiles: ModelProfilesMap = {};
        for (const [k, v] of Object.entries(state.modelProfiles)) {
          if (!k.startsWith(prefix)) nextProfiles[k] = v;
        }
        state.setModelProfiles(nextProfiles);
        persistLocalModelProfiles(nextProfiles);
        void client
          .call('config.set', {
            key: 'model_profiles_json',
            value: JSON.stringify(nextProfiles),
            scope: 'user',
          })
          .catch(() => {});
      }
      clearProviderProfileEntry(target.name);
      state.setPendingRemove(null);
      await state.loadProviders(nextFallback);
      onProvidersChanged?.();
      toast(t('providers.removed', { name: target.label }), { tone: 'success' });
    } catch (e) {
      clearProviderProfileEntry(target.name);
      state.setPendingRemove(null);
      state.setStatusMsg(e instanceof Error ? e.message : String(e));
    } finally {
      state.setSaving(false);
    }
  };

  const submitNewProvider = async () => {
    const name = state.newName.trim();
    if (!name) {
      state.setAddError(t('onboarding.error.nameRequired'));
      return;
    }
    const id = slug(name);
    if (state.visibleProviders.some((p) => p.name.toLowerCase() === id)) {
      state.setAddError(t('onboarding.error.duplicate'));
      return;
    }
    const selectedProto = state.protocols.find((p) => p.id === state.newWire);
    if (!state.newHost.trim() && selectedProto?.source !== 'plugin') {
      state.setAddError(t('onboarding.error.hostRequired'));
      return;
    }
    state.setAddError(null);
    state.setSavingProvider(true);
    try {
      if (state.hiddenProviderSet.has(id)) {
        await persistHiddenProvidersList(state.hiddenProviders.filter((n) => n !== id));
      }
      await client.call('provider.set', {
        name: id,
        protocol: state.newWire,
        api_base: state.newHost.trim() || undefined,
        api_key: state.newKey.trim() || undefined,
        scope: 'user',
      });
      await state.loadProviders(id);
      onProvidersChanged?.();
      state.setNewName('');
      state.setNewHost('');
      state.setNewKey('');
      state.setAdding(false);
    } catch (e) {
      state.setAddError(e instanceof Error ? e.message : String(e));
    } finally {
      state.setSavingProvider(false);
    }
  };

  return {
    discoverModels,
    checkConnection,
    saveProvider,
    applyDefaultModel,
    toggleProviderEnabled,
    restorePreset,
    confirmRemoveProvider,
    submitNewProvider,
    addCustomModel: modelActions.addCustomModel,
    hideModel: modelActions.hideModel,
    saveModelProfile: modelActions.saveModelProfile,
    resetModelProfile: modelActions.resetModelProfile,
  };
}
