/**
 * usePluginsState — manages marketplace search/sync, installed plugins & MCP
 * server state, and detail navigation for `PluginsView`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  InstalledSkillRecord,
  MarketplacePluginDetail,
  MarketplacePluginSummary,
  MarketplaceSource,
  McpServerRecord,
  PluginUiViewDescriptor,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { useFeedback } from '../ui';
import {
  pluginDisplayId,
  type CapabilityFilter,
  type PendingInstallTarget,
  type View,
} from './pluginsHelpers';
import { usePluginActions } from './usePluginActions';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface PluginsInitialFocus {
  tab?: 'marketplace' | 'installed';
  section?: 'mcp';
  capabilityFilter?: CapabilityFilter;
  pluginId?: string;
  query?: string;
  autoSelectQuery?: boolean;
  nonce: number;
}

export interface UsePluginsStateOptions {
  client: TobiRpcClient;
  threadId?: string | null;
  idleThreadIds?: string[];
  workspaceRoot?: string | null;
  initialFocus?: PluginsInitialFocus | null;
  onPluginsChanged?: () => void;
  onSelectThread?: (
    threadId: string,
    archiveParentId?: string | null,
  ) => void | Promise<void>;
  onThreadsReloaded?: (
    reloaded: Array<{
      old_thread_id: string;
      new_thread_id: string;
      archived_parent_thread_id?: string | null;
    }>,
  ) => void | Promise<void>;
}

// ---------------------------------------------------------------------------
// Session Memory (persists across PluginsView unmount/remount within a session)
// ---------------------------------------------------------------------------

const rememberedPluginsUiState: {
  view: View;
  capabilityFilter: CapabilityFilter;
  query: string;
  lastConsumedFocusNonce: number;
} = {
  view: 'marketplace',
  capabilityFilter: 'all',
  query: '',
  lastConsumedFocusNonce: 0,
};

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Encapsulates all RPC state and actions for `PluginsView`. */
export function usePluginsState({
  client,
  threadId,
  idleThreadIds,
  workspaceRoot,
  initialFocus,
  onPluginsChanged,
  onSelectThread,
  onThreadsReloaded,
}: UsePluginsStateOptions) {
  const hasFreshInitialFocus = Boolean(
    initialFocus && initialFocus.nonce !== rememberedPluginsUiState.lastConsumedFocusNonce,
  );
  const [view, setView] = useState<View>(() =>
    hasFreshInitialFocus
      ? initialFocus?.section === 'mcp'
        ? 'installed'
        : (initialFocus?.tab ?? rememberedPluginsUiState.view)
      : rememberedPluginsUiState.view,
  );
  const [capabilityFilter, setCapabilityFilter] = useState<CapabilityFilter>(() =>
    hasFreshInitialFocus
      ? (initialFocus?.capabilityFilter ?? rememberedPluginsUiState.capabilityFilter)
      : rememberedPluginsUiState.capabilityFilter,
  );
  const [query, setQuery] = useState(() =>
    hasFreshInitialFocus
      ? (initialFocus?.query ?? '')
      : rememberedPluginsUiState.query,
  );
  const mcpSectionRef = useRef<HTMLDivElement>(null);
  const lastFocusNonceRef = useRef(rememberedPluginsUiState.lastConsumedFocusNonce);
  const pendingAutoSelectQueryRef = useRef<string | null>(
    hasFreshInitialFocus && initialFocus?.autoSelectQuery && initialFocus.query
      ? initialFocus.query
      : null,
  );
  const [installedLoaded, setInstalledLoaded] = useState(false);

  const [sources, setSources] = useState<MarketplaceSource[]>([]);
  const [marketPlugins, setMarketPlugins] = useState<MarketplacePluginSummary[]>([]);
  const [marketLoading, setMarketLoading] = useState(false);
  const [marketError, setMarketError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [sourcesModalOpen, setSourcesModalOpen] = useState(false);

  const [installedPlugins, setInstalledPlugins] = useState<InstalledPluginInfo[]>([]);
  const [serverMcp, setServerMcp] = useState<McpServerRecord[]>([]);
  const [installedSkills, setInstalledSkills] = useState<InstalledSkillRecord[]>([]);
  const [mcpAddOpen, setMcpAddOpen] = useState(false);
  const [mcpBusyName, setMcpBusyName] = useState<string | null>(null);
  const [pendingMcpRemove, setPendingMcpRemove] = useState<McpServerRecord | null>(null);
  const [mcpRemoveBusy, setMcpRemoveBusy] = useState(false);
  const [pendingSkillRemove, setPendingSkillRemove] = useState<InstalledSkillRecord | null>(null);
  const [skillRemoveBusy, setSkillRemoveBusy] = useState(false);
  const [requiresNewThread, setRequiresNewThread] = useState(false);
  const [installedLoading, setInstalledLoading] = useState(false);
  const [reloadingPlugins, setReloadingPlugins] = useState(false);
  const [applyingThread, setApplyingThread] = useState(false);
  const [applyingAllThreads, setApplyingAllThreads] = useState(false);
  const [bannerNotice, setBannerNotice] = useState<string | null>(null);

  const [detailPlugin, setDetailPlugin] = useState<MarketplacePluginDetail | null>(null);
  const [detailInstalled, setDetailInstalled] = useState<InstalledPluginInfo | null>(null);
  const [detailTab, setDetailTab] = useState<'overview' | 'permissions' | 'configure'>('overview');
  const [settingsUiViews, setSettingsUiViews] = useState<PluginUiViewDescriptor[]>([]);
  const [railUiViews, setRailUiViews] = useState<PluginUiViewDescriptor[]>([]);

  const [installTarget, setInstallTarget] = useState<PendingInstallTarget | null>(null);
  const [installDone, setInstallDone] = useState<{
    plugin_id: string;
    version: string;
    first_provider_id?: string | null;
  } | null>(null);
  const [pendingUninstall, setPendingUninstall] = useState<InstalledPluginInfo | null>(null);
  const [uninstallBusy, setUninstallBusy] = useState(false);
  const [expand, setExpand] = useState<{ plugins: boolean; mcp: boolean; skills: boolean }>({
    plugins: true,
    mcp: true,
    skills: true,
  });

  const { t } = useI18n();
  const { toast } = useFeedback();

  const refreshInstalled = useCallback(async () => {
    setInstalledLoading(true);
    try {
      const [pRes, mRes, sRes, uiRes, railRes] = await Promise.all([
        client.call('plugin.list', threadId ? { thread_id: threadId } : {}),
        client.call('mcp.list', threadId ? { thread_id: threadId } : {}),
        client
          .call('skills.list', {
            ...(threadId ? { thread_id: threadId } : {}),
            ...(workspaceRoot ? { workspace_root: workspaceRoot } : {}),
          })
          .catch(() => ({ skills: [] as InstalledSkillRecord[] })),
        client.call('plugin.ui.list', { slot: 'settings_panel' }).catch(() => ({ views: [] })),
        client.call('plugin.ui.list', { slot: 'left_rail_view' }).catch(() => ({ views: [] })),
      ]);
      const pList = Array.isArray(pRes) ? pRes : (pRes.plugins ?? []);
      const mList = Array.isArray(mRes) ? mRes : (mRes.servers ?? []);
      const sList = Array.isArray(sRes?.skills) ? sRes.skills : [];
      const needNew = !Array.isArray(pRes) && Boolean(pRes.requires_new_thread);
      setInstalledPlugins(pList);
      setServerMcp(mList as McpServerRecord[]);
      setInstalledSkills(sList);
      setSettingsUiViews(Array.isArray(uiRes.views) ? uiRes.views : []);
      setRailUiViews(Array.isArray(railRes.views) ? railRes.views : []);
      if (needNew) setRequiresNewThread(true);
    } catch (e) {
      setBannerNotice(e instanceof Error ? e.message : String(e));
    } finally {
      setInstalledLoaded(true);
      setInstalledLoading(false);
    }
  }, [client, threadId, workspaceRoot]);

  const refreshMarketplace = useCallback(async () => {
    setMarketLoading(true);
    setMarketError(null);
    try {
      const [srcRes, searchRes] = await Promise.all([
        client.call('marketplace.source.list', {}),
        client.call('marketplace.search', {
          query: query.trim() || undefined,
          capability: capabilityFilter === 'all' ? undefined : capabilityFilter,
          limit: 60,
        }),
      ]);
      setSources(Array.isArray(srcRes.sources) ? srcRes.sources : []);
      setMarketPlugins(Array.isArray(searchRes.plugins) ? searchRes.plugins : []);
    } catch (e) {
      setMarketError(e instanceof Error ? e.message : String(e));
      setMarketPlugins([]);
    } finally {
      setMarketLoading(false);
    }
  }, [capabilityFilter, client, query]);

  useEffect(() => {
    void refreshInstalled();
  }, [refreshInstalled]);

  useEffect(() => {
    if (view === 'marketplace') void refreshMarketplace();
  }, [refreshMarketplace, view]);

  useEffect(() => {
    rememberedPluginsUiState.view = view;
    rememberedPluginsUiState.capabilityFilter = capabilityFilter;
    rememberedPluginsUiState.query = query;
  }, [capabilityFilter, query, view]);

  useEffect(() => {
    if (!initialFocus || initialFocus.nonce === lastFocusNonceRef.current) return;
    lastFocusNonceRef.current = initialFocus.nonce;
    rememberedPluginsUiState.lastConsumedFocusNonce = initialFocus.nonce;
    setDetailPlugin(null);
    setDetailInstalled(null);
    if (initialFocus.section === 'mcp') {
      setView('installed');
      setExpand((e) => ({ ...e, mcp: true }));
      requestAnimationFrame(() => {
        mcpSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    } else if (initialFocus.tab) {
      setView(initialFocus.tab);
    }
    if (initialFocus.capabilityFilter) {
      setCapabilityFilter(initialFocus.capabilityFilter);
    }
    if (initialFocus.query !== undefined) {
      setQuery(initialFocus.query);
    }
    pendingAutoSelectQueryRef.current =
      initialFocus.autoSelectQuery && initialFocus.query ? initialFocus.query : null;
  }, [initialFocus]);

  useEffect(() => {
    const q = (pendingAutoSelectQueryRef.current || '').trim().toLowerCase();
    if (!q || !installedLoaded || installedLoading) return;
    pendingAutoSelectQueryRef.current = null;
    const match = installedPlugins.find((p) => {
      const id = pluginDisplayId(p).toLowerCase();
      if (id.includes(q)) return true;
      if ((p.name ?? '').toLowerCase().includes(q)) return true;
      if ((p.summary ?? p.description ?? '').toLowerCase().includes(q)) return true;
      return (p.providers ?? []).some(
        (pr) =>
          (pr.provider_id ?? '').toLowerCase().includes(q) ||
          (pr.label ?? '').toLowerCase().includes(q),
      );
    });
    if (match) {
      setView('installed');
      setDetailInstalled(match);
      setDetailPlugin({
        id: pluginDisplayId(match),
        name: match.name ?? pluginDisplayId(match),
        publisher:
          match.publisher ??
          (pluginDisplayId(match).includes('/') ? pluginDisplayId(match).split('/')[0] : 'local'),
        summary: match.summary ?? match.description ?? '',
        description: match.description ?? match.summary,
        license: match.license,
        trust_tier: match.trust_tier ?? 'local',
        tier: match.tier,
        plugin_api: match.plugin_api,
        capabilities: match.capabilities ?? [],
        homepage: match.homepage,
        icon: match.icon,
        latest: match.version,
        version: match.version,
        permissions: match.permissions ?? {},
        providers: match.providers,
        settings: match.settings_schema,
        secrets: match.secrets_schema,
        installed: true,
        installed_version: match.version,
        enabled: match.enabled,
      });
      setDetailTab('overview');
    }
  }, [initialFocus?.nonce, installedLoaded, installedLoading, installedPlugins]);

  useEffect(() => {
    if (!initialFocus?.pluginId || installedPlugins.length === 0) return;
    const match = installedPlugins.find((p) => pluginDisplayId(p) === initialFocus.pluginId);
    if (match) {
      setDetailInstalled(match);
      setDetailPlugin({
        id: pluginDisplayId(match),
        name: match.name ?? pluginDisplayId(match),
        publisher:
          match.publisher ??
          (pluginDisplayId(match).includes('/') ? pluginDisplayId(match).split('/')[0] : 'local'),
        summary: match.summary ?? match.description ?? '',
        description: match.description ?? match.summary,
        license: match.license,
        trust_tier: match.trust_tier ?? 'local',
        tier: match.tier,
        plugin_api: match.plugin_api,
        capabilities: match.capabilities ?? [],
        homepage: match.homepage,
        icon: match.icon,
        latest: match.version,
        version: match.version,
        permissions: match.permissions ?? {},
        providers: match.providers,
        settings: match.settings_schema,
        secrets: match.secrets_schema,
        installed: true,
        installed_version: match.version,
        enabled: match.enabled,
      });
      setDetailTab('overview');
    }
  }, [initialFocus?.nonce, initialFocus?.pluginId, installedPlugins]);

  const installedById = useMemo(() => {
    const map = new Map<string, InstalledPluginInfo>();
    for (const p of installedPlugins) map.set(pluginDisplayId(p), p);
    return map;
  }, [installedPlugins]);

  const filteredInstalled = useMemo(() => {
    const q = query.trim().toLowerCase();
    return installedPlugins.filter((p) => {
      if (!q) return true;
      const id = pluginDisplayId(p).toLowerCase();
      return (
        id.includes(q) ||
        (p.name ?? '').toLowerCase().includes(q) ||
        (p.summary ?? p.description ?? '').toLowerCase().includes(q)
      );
    });
  }, [installedPlugins, query]);

  const filteredMcp = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return serverMcp;
    return serverMcp.filter((s) =>
      [s.name, s.command, s.url, s.scope, ...(s.args ?? [])]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q)),
    );
  }, [query, serverMcp]);

  const filteredSkills = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return installedSkills;
    return installedSkills.filter((sk) =>
      [sk.name, sk.description, sk.scope, sk.path]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q)),
    );
  }, [installedSkills, query]);

  const handleRemoveSkill = useCallback(
    async (skill: InstalledSkillRecord) => {
      setSkillRemoveBusy(true);
      setBannerNotice(null);
      try {
        const res = await client.call('skills.remove', {
          name: skill.name,
          ...(threadId ? { thread_id: threadId } : {}),
          ...(workspaceRoot ? { workspace_root: workspaceRoot } : {}),
        });
        if (Array.isArray(res.skills)) setInstalledSkills(res.skills);
        if (res.requires_new_thread) setRequiresNewThread(true);
        setPendingSkillRemove(null);
        toast(t('plugins.skillRemovedNotice', { name: skill.name }), { tone: 'success' });
        onPluginsChanged?.();
      } catch (e) {
        setBannerNotice(e instanceof Error ? e.message : String(e));
      } finally {
        setSkillRemoveBusy(false);
      }
    },
    [client, onPluginsChanged, t, threadId, toast, workspaceRoot],
  );

  const actions = usePluginActions({
    client,
    threadId,
    idleThreadIds,
    workspaceRoot,
    view,
    applyingThread,
    applyingAllThreads,
    detailPlugin,
    installedById,
    onPluginsChanged,
    onSelectThread,
    onThreadsReloaded,
    refreshInstalled,
    refreshMarketplace,
    setServerMcp,
    setMcpBusyName,
    setPendingMcpRemove,
    setMcpRemoveBusy,
    setRequiresNewThread,
    setSyncing,
    setMarketError,
    setReloadingPlugins,
    setApplyingThread,
    setApplyingAllThreads,
    setBannerNotice,
    setDetailPlugin,
    setDetailInstalled,
    setDetailTab,
    setInstallTarget,
    setPendingUninstall,
    setUninstallBusy,
  });

  return {
    view,
    setView,
    capabilityFilter,
    setCapabilityFilter,
    query,
    setQuery,
    mcpSectionRef,
    sources,
    marketPlugins,
    marketLoading,
    marketError,
    syncing,
    sourcesModalOpen,
    setSourcesModalOpen,
    installedPlugins,
    installedById,
    filteredInstalled,
    serverMcp,
    filteredMcp,
    setServerMcp,
    installedSkills,
    filteredSkills,
    mcpAddOpen,
    setMcpAddOpen,
    mcpBusyName,
    pendingMcpRemove,
    setPendingMcpRemove,
    mcpRemoveBusy,
    pendingSkillRemove,
    setPendingSkillRemove,
    skillRemoveBusy,
    handleRemoveSkill,
    requiresNewThread,
    setRequiresNewThread,
    installedLoading,
    reloadingPlugins,
    applyingThread,
    applyingAllThreads,
    bannerNotice,
    setBannerNotice,
    detailPlugin,
    setDetailPlugin,
    detailInstalled,
    setDetailInstalled,
    detailTab,
    setDetailTab,
    settingsUiViews,
    railUiViews,
    installTarget,
    setInstallTarget,
    installDone,
    setInstallDone,
    pendingUninstall,
    setPendingUninstall,
    uninstallBusy,
    expand,
    setExpand,
    refreshInstalled,
    refreshMarketplace,
    ...actions,
  };
}
