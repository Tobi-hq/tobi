/**
 * useSettingsState — encapsulates RPC loading, optimistic local persistence,
 * provider/model option synchronization, and derived search state for `SettingsView`.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  PluginThemeDefinition,
  PluginUiEntry,
  PluginUiViewDescriptor,
  ProjectSummary,
  ProviderSummary,
  SlotConflict,
} from '../../../rpc/protocol';
import { resolveLocaleFromSetting, useI18n } from '../../i18n';
import {
  loadLocalHiddenModels,
  loadLocalSyncedModels,
  normalizeStringListMap,
} from '../ModelEditModal';
import { resolveSlotEntries } from '../plugins/PluginSlotHost';
import { applyPluginThemeById, loadThemeSnapshot } from '../../state/theme';
import {
  loadLocalSettings,
  persistLocalSettings,
  pullSettings,
  pushSetting,
  searchSettings,
  type SettingDef,
  type SettingValue,
  type SettingsCategory,
  type SettingsScope,
} from './model';
import {
  buildLocalizedSearchMap,
  buildModelOptionsFromProviders,
  buildSidebarProjects,
  findPluginSearchHits,
  findProjectSearchHits,
  findSectionSearchHits,
  groupCategorySettings,
} from './settingsSearchHelpers';
import { useSettingsMaintenance } from './useSettingsMaintenance';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface UseSettingsStateOptions {
  client: TobiRpcClient;
  activeProject: string;
  managedProjects: ProjectSummary[];
  workspaceFolders: string[];
  initialProjectKey?: string | null;
  initialScope?: SettingsScope;
  initialCategory?: SettingsCategory | null;
  propSlotEntries?: PluginUiViewDescriptor[];
  onProjectsChanged?: () => Promise<void> | void;
  onThemeChange: (next: 'system' | 'light' | 'dark') => void;
  onSettingsChange?: (values: Record<string, SettingValue>) => void;
  onProvidersChanged?: () => void;
  onThemeApplied?: () => void;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Manages SettingsView state, RPC synchronization, and derived search results. */
export function useSettingsState({
  client,
  activeProject,
  managedProjects,
  workspaceFolders,
  initialProjectKey = null,
  initialScope,
  initialCategory = null,
  propSlotEntries,
  onProjectsChanged,
  onThemeChange,
  onSettingsChange,
  onProvidersChanged,
  onThemeApplied,
}: UseSettingsStateOptions) {
  const { locale, setLocale, t } = useI18n();

  const [category, setCategory] = useState<SettingsCategory>(initialCategory ?? 'general');
  const [selectedProjectKey, setSelectedProjectKey] = useState<string | null>(initialProjectKey);
  const [scope, setScope] = useState<SettingsScope>(initialScope ?? 'user');
  const [query, setQuery] = useState('');
  const [values, setValues] = useState<Record<string, SettingValue>>(() => loadLocalSettings());
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeNeedsRestart, setNoticeNeedsRestart] = useState(false);
  const [pluginThemes, setPluginThemes] = useState<PluginThemeDefinition[]>([]);
  const [selectedThemeId, setSelectedThemeId] = useState<string>(
    () => loadThemeSnapshot()?.themeId ?? '',
  );
  const [installedPlugins, setInstalledPlugins] = useState<InstalledPluginInfo[]>([]);
  const [fetchedSlotEntries, setFetchedSlotEntries] = useState<PluginUiViewDescriptor[]>([]);
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [configuredProviders, setConfiguredProviders] = useState<ProviderSummary[]>([]);
  const [providerRefreshToken, setProviderRefreshToken] = useState(0);
  const [modelPickerRefreshToken, setModelPickerRefreshToken] = useState(0);

  const slotEntries = propSlotEntries ?? fetchedSlotEntries;

  useEffect(() => {
    if (initialProjectKey !== undefined) setSelectedProjectKey(initialProjectKey);
  }, [initialProjectKey]);

  useEffect(() => {
    if (initialScope) setScope(initialScope);
  }, [initialScope, activeProject]);

  useEffect(() => {
    if (!initialCategory) return;
    setCategory(initialCategory);
    setSelectedProjectKey(null);
    setScope('user');
  }, [initialCategory]);

  const loadModelOptions = useCallback(async () => {
    try {
      const [res, pmRes, hmRes] = await Promise.all([
        client.call('provider.list', {}),
        client.call('config.get', { key: 'provider_models', scope: 'user' }).catch(() => null),
        client.call('config.get', { key: 'hidden_models', scope: 'user' }).catch(() => null),
      ]);
      const synced = { ...loadLocalSyncedModels(), ...normalizeStringListMap(pmRes?.value) };
      const hidden = { ...loadLocalHiddenModels(), ...normalizeStringListMap(hmRes?.value) };
      const { options, defOption, seen } = buildModelOptionsFromProviders(
        res.providers,
        res.default_provider ?? undefined,
        res.default_model ?? undefined,
        synced,
        hidden,
      );
      setConfiguredProviders(res.providers);
      setModelOptions(options);
      setValues((prev) => {
        const curDefault = typeof prev['models.default'] === 'string' ? prev['models.default'] : '';
        const nextDefault =
          defOption || (curDefault && seen.has(curDefault) ? curDefault : (options[0] ?? ''));
        const curSub =
          typeof prev['models.subagent'] === 'string' ? prev['models.subagent'] : 'Inherit default';
        const nextSub =
          curSub === 'Inherit default' || seen.has(curSub) ? curSub : 'Inherit default';
        const curApprover =
          typeof prev['models.approver'] === 'string' ? prev['models.approver'] : 'Inherit default';
        const nextApprover =
          curApprover === 'Inherit default' || seen.has(curApprover) ? curApprover : 'Inherit default';
        const curTitle =
          typeof prev['models.title'] === 'string' ? prev['models.title'] : 'Inherit default';
        const nextTitle =
          curTitle === 'Inherit default' || seen.has(curTitle) ? curTitle : 'Inherit default';
        if (
          nextDefault === curDefault &&
          nextSub === curSub &&
          nextApprover === curApprover &&
          nextTitle === curTitle
        ) {
          return prev;
        }
        const updated = {
          ...prev,
          'models.default': nextDefault,
          'models.subagent': nextSub,
          'models.approver': nextApprover,
          'models.title': nextTitle,
        };
        persistLocalSettings(updated);
        return updated;
      });
    } catch {
      /* keep existing options if provider.list fails */
    }
  }, [client]);

  const refreshPluginThemes = useCallback(async () => {
    try {
      const themesRes = await client.call('theme.list', {});
      setPluginThemes(Array.isArray(themesRes.themes) ? themesRes.themes : []);
    } catch {
      /* ignore transient refresh failure */
    }
  }, [client]);

  useEffect(() => {
    let active = true;
    void (async () => {
      const [pulled, themesRes, pluginsRes, uiRes] = await Promise.all([
        pullSettings(client, scope),
        client.call('theme.list', {}).catch(() => ({ themes: [] as PluginThemeDefinition[] })),
        client.call('plugin.list', {}).catch(() => ({ plugins: [] as InstalledPluginInfo[] })),
        propSlotEntries
          ? Promise.resolve(null)
          : client.call('plugin.ui.list', {}).catch(() => ({
              views: [] as PluginUiViewDescriptor[],
              entries: [] as PluginUiEntry[],
              conflicts: [] as SlotConflict[],
            })),
      ]);
      if (!active) return;
      setValues(pulled);
      setPluginThemes(Array.isArray(themesRes.themes) ? themesRes.themes : []);
      setInstalledPlugins(Array.isArray(pluginsRes) ? pluginsRes : (pluginsRes.plugins ?? []));
      if (uiRes) {
        const raw =
          Array.isArray(uiRes.entries) && uiRes.entries.length > 0
            ? uiRes.entries
            : (uiRes.views ?? []);
        setFetchedSlotEntries(raw);
      }
      if (typeof pulled['ui.theme_id'] === 'string') setSelectedThemeId(pulled['ui.theme_id']);
      await loadModelOptions();
    })();
    return () => {
      active = false;
    };
  }, [client, loadModelOptions, propSlotEntries, scope]);

  const setValue = useCallback(
    (def: SettingDef, next: SettingValue) => {
      setValues((prev) => {
        const updated = { ...prev, [def.key]: next };
        persistLocalSettings(updated);
        onSettingsChange?.(updated);
        return updated;
      });
      if (def.key === 'ui.theme') {
        setSelectedThemeId('');
        const mode = next === 'Dark' ? 'dark' : next === 'Light' ? 'light' : 'system';
        void applyPluginThemeById(client, mode, onThemeChange).then(() => onThemeApplied?.());
        void pushSetting(client, 'ui.theme_id', '', scope);
      }
      if (def.key === 'ui.language') setLocale(resolveLocaleFromSetting(next));
      if (def.key === 'models.default' && typeof next === 'string' && next.includes(' / ')) {
        const sepIdx = next.indexOf(' / ');
        const provName = next.slice(0, sepIdx).trim();
        const modelId = next.slice(sepIdx + 3).trim();
        if (provName && modelId) {
          const prov = configuredProviders.find((p) => p.name === provName);
          void client
            .call('provider.set', {
              name: provName,
              protocol: prov?.protocol,
              api_base: prov?.api_base,
              default_model: modelId,
              set_default: true,
              scope: scope === 'user' ? 'user' : 'workspace',
            })
            .then(() => {
              void loadModelOptions();
              setProviderRefreshToken((n) => n + 1);
              setModelPickerRefreshToken((n) => n + 1);
              onProvidersChanged?.();
            })
            .catch(() => {});
        }
      }
      void pushSetting(client, def.key, next, scope).then((res) => {
        if (!res.ok) {
          const errMsg = res.error ?? 'unknown error';
          const base = t('settings.savedLocallyRejected', { error: errMsg });
          const isPerm = /PermissionError|Errno 13|readonly/i.test(errMsg);
          setNoticeNeedsRestart(false);
          setNotice(isPerm ? `${base} — ${t('settings.lowMicHint')}` : base);
          return;
        }
        if (def.applies === 'restart') {
          setNoticeNeedsRestart(true);
          setNotice(
            locale === 'zh' ? '已保存，重启服务后生效。' : 'Saved. Restart the server to apply.',
          );
          return;
        }
        if (def.applies === 'newThread' || res.requiresNewThread) {
          setNoticeNeedsRestart(false);
          setNotice(
            locale === 'zh' ? '已保存，将在新建会话后生效。' : 'Saved. Applies to new threads.',
          );
          return;
        }
        setNoticeNeedsRestart(false);
        setNotice(null);
      });
    },
    [
      client,
      configuredProviders,
      loadModelOptions,
      locale,
      onProvidersChanged,
      onSettingsChange,
      onThemeApplied,
      onThemeChange,
      scope,
      setLocale,
      t,
    ],
  );

  const resolveSettingOptions = useCallback(
    (def: SettingDef): string[] => {
      if (def.key === 'models.default') {
        const cur = typeof values['models.default'] === 'string' ? values['models.default'].trim() : '';
        if (cur && cur !== 'opencode-go / deepseek-v4-pro' && !modelOptions.includes(cur)) {
          return [cur, ...modelOptions];
        }
        return modelOptions;
      }
      if (def.key === 'models.subagent' || def.key === 'models.approver' || def.key === 'models.title') {
        return ['Inherit default', ...modelOptions];
      }
      return def.control.type === 'select' ? def.control.options : [];
    },
    [modelOptions, values],
  );

  const maintenance = useSettingsMaintenance({
    client,
    scope,
    activeProject,
    values,
    setValues,
    setQuery,
    setSelectedProjectKey,
    setCategory,
    onProjectsChanged,
    onSettingsChange,
    onThemeChange,
  });

  const localizedSearchMap = useMemo(() => buildLocalizedSearchMap(), []);
  const results = useMemo(() => searchSettings(query, localizedSearchMap), [localizedSearchMap, query]);
  const sectionSearchHits = useMemo(() => findSectionSearchHits(query, t as never), [query, t]);
  const pluginSearchHits = useMemo(
    () => findPluginSearchHits(installedPlugins, query),
    [installedPlugins, query],
  );
  const settingsSectionEntries = useMemo(
    () => resolveSlotEntries(slotEntries, 'settings.section', 'list'),
    [slotEntries],
  );
  const sidebarProjects = useMemo(
    () => buildSidebarProjects(managedProjects, workspaceFolders),
    [managedProjects, workspaceFolders],
  );
  const projectSearchHits = useMemo(
    () => findProjectSearchHits(sidebarProjects, query),
    [query, sidebarProjects],
  );
  const selectedProject = useMemo(
    () => sidebarProjects.find((p) => p.key === selectedProjectKey) ?? null,
    [selectedProjectKey, sidebarProjects],
  );
  const grouped = useMemo(() => groupCategorySettings(category), [category]);

  return {
    category,
    setCategory,
    selectedProjectKey,
    setSelectedProjectKey,
    scope,
    setScope,
    query,
    setQuery,
    values,
    notice,
    setNotice,
    noticeNeedsRestart,
    setNoticeNeedsRestart,
    pluginThemes,
    refreshPluginThemes,
    selectedThemeId,
    setSelectedThemeId,
    installedPlugins,
    setInstalledPlugins,
    slotEntries,
    settingsSectionEntries,
    sidebarProjects,
    selectedProject,
    results,
    sectionSearchHits,
    projectSearchHits,
    pluginSearchHits,
    grouped,
    providerRefreshToken,
    setProviderRefreshToken,
    modelPickerRefreshToken,
    setModelPickerRefreshToken,
    loadModelOptions,
    setValue,
    resolveSettingOptions,
    ...maintenance,
  };
}
