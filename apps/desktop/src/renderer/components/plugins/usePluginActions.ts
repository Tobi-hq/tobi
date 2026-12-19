/**
 * usePluginActions — marketplace sync/detail/install, plugin hot-reload,
 * enable/disable, uninstall, and thread-reload handlers shared with `usePluginsState`.
 */
import { useCallback, type Dispatch, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  MarketplacePluginDetail,
  MarketplacePluginSummary,
  McpServerRecord,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { useFeedback } from '../ui';
import { pluginDisplayId, type PendingInstallTarget, type View } from './pluginsHelpers';
import { dispatchPluginReloaded } from './sandboxedWebviewHelpers';
import { useMcpActions } from './useMcpActions';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface UsePluginActionsOptions {
  client: TobiRpcClient;
  threadId?: string | null;
  idleThreadIds?: string[];
  workspaceRoot?: string | null;
  view: View;
  applyingThread: boolean;
  applyingAllThreads: boolean;
  detailPlugin: MarketplacePluginDetail | null;
  installedById: Map<string, InstalledPluginInfo>;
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
  refreshInstalled: () => Promise<void>;
  refreshMarketplace: () => Promise<void>;
  setServerMcp: Dispatch<SetStateAction<McpServerRecord[]>>;
  setMcpBusyName: Dispatch<SetStateAction<string | null>>;
  setPendingMcpRemove: Dispatch<SetStateAction<McpServerRecord | null>>;
  setMcpRemoveBusy: Dispatch<SetStateAction<boolean>>;
  setRequiresNewThread: Dispatch<SetStateAction<boolean>>;
  setSyncing: Dispatch<SetStateAction<boolean>>;
  setMarketError: Dispatch<SetStateAction<string | null>>;
  setReloadingPlugins: Dispatch<SetStateAction<boolean>>;
  setApplyingThread: Dispatch<SetStateAction<boolean>>;
  setApplyingAllThreads: Dispatch<SetStateAction<boolean>>;
  setBannerNotice: Dispatch<SetStateAction<string | null>>;
  setDetailPlugin: Dispatch<SetStateAction<MarketplacePluginDetail | null>>;
  setDetailInstalled: Dispatch<SetStateAction<InstalledPluginInfo | null>>;
  setDetailTab: Dispatch<SetStateAction<'overview' | 'permissions' | 'configure'>>;
  setInstallTarget: Dispatch<SetStateAction<PendingInstallTarget | null>>;
  setPendingUninstall: Dispatch<SetStateAction<InstalledPluginInfo | null>>;
  setUninstallBusy: Dispatch<SetStateAction<boolean>>;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Returns memoized RPC action callbacks for plugin and MCP management. */
export function usePluginActions({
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
}: UsePluginActionsOptions) {
  const { t } = useI18n();
  const { toast, startToastProgress, completeToastProgress, failToastProgress } = useFeedback();

  const mcpActions = useMcpActions({
    client,
    workspaceRoot,
    onPluginsChanged,
    setServerMcp,
    setMcpBusyName,
    setPendingMcpRemove,
    setMcpRemoveBusy,
    setRequiresNewThread,
    setBannerNotice,
  });

  const handleSyncMarketplace = useCallback(
    async (alias?: string) => {
      setSyncing(true);
      setMarketError(null);
      const progId = startToastProgress({
        title: t('plugins.syncing'),
        icon: 'sync',
        escalateOnLeave: true,
      });
      try {
        const res = await client.call('marketplace.sync', alias ? { alias } : {});
        if (res.errors && res.errors.length > 0) {
          const errStr = res.errors.map((e) => `${e.alias}: ${e.error}`).join(' · ');
          failToastProgress(progId, {
            title: t('plugins.sync'),
            detail: errStr,
            onRetry: () => void handleSyncMarketplace(alias),
          });
        } else {
          completeToastProgress(progId, {
            title: t('plugins.syncedNotice', { count: res.synced.length }),
          });
        }
        await refreshMarketplace();
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        failToastProgress(progId, {
          title: t('plugins.sync'),
          detail: msg,
          onRetry: () => void handleSyncMarketplace(alias),
        });
      } finally {
        setSyncing(false);
      }
    },
    [
      client,
      completeToastProgress,
      failToastProgress,
      refreshMarketplace,
      setMarketError,
      setSyncing,
      startToastProgress,
      t,
    ],
  );

  const handleHotReload = useCallback(async () => {
    setReloadingPlugins(true);
    setBannerNotice(null);
    try {
      const res = await client.call('plugin.reload', {});
      await refreshInstalled();
      onPluginsChanged?.();
      if (res.requires_new_thread) setRequiresNewThread(true);
      const msg =
        res.errors.length > 0
          ? t('plugins.reloadedErrors', { count: res.count, errors: res.errors.length })
          : t('plugins.reloadedNotice', { count: res.count });
      toast(msg, { tone: res.errors.length > 0 ? 'info' : 'success' });
    } catch (e) {
      setBannerNotice(
        t('plugins.reloadFailed', { error: e instanceof Error ? e.message : String(e) }),
      );
    } finally {
      setReloadingPlugins(false);
    }
  }, [
    client,
    onPluginsChanged,
    refreshInstalled,
    setBannerNotice,
    setReloadingPlugins,
    setRequiresNewThread,
    t,
    toast,
  ]);

  const handleApplyToCurrentThread = useCallback(async () => {
    if (!threadId || applyingThread) return;
    setApplyingThread(true);
    setBannerNotice(null);
    try {
      const res = await client.call('thread.reload', {
        thread_id: threadId,
        reload_plugins: true,
        reload_static_prefix: true,
      });
      await refreshInstalled();
      onPluginsChanged?.();
      setRequiresNewThread(false);
      const kvNote = res.kv_penalty_free
        ? res.ttl_expired
          ? t('plugins.kvFreeTtl')
          : t('plugins.kvFreeUnchanged')
        : t('plugins.kvRefrozen');
      toast(t('plugins.appliedToThread', { kvNote }), { tone: 'success' });
      const archiveParent =
        res.archived_parent_thread_id === undefined ? threadId : res.archived_parent_thread_id;
      await onSelectThread?.(res.thread_id, archiveParent);
    } catch (e) {
      setBannerNotice(
        t('plugins.applyFailed', { error: e instanceof Error ? e.message : String(e) }),
      );
    } finally {
      setApplyingThread(false);
    }
  }, [
    applyingThread,
    client,
    onPluginsChanged,
    onSelectThread,
    refreshInstalled,
    setApplyingThread,
    setBannerNotice,
    setRequiresNewThread,
    t,
    threadId,
    toast,
  ]);

  const handleApplyToAllIdleThreads = useCallback(async () => {
    if (applyingThread || applyingAllThreads) return;
    setApplyingAllThreads(true);
    setBannerNotice(null);
    try {
      const res = await client.call('thread.reload_all', {
        thread_ids: idleThreadIds && idleThreadIds.length > 0 ? idleThreadIds : undefined,
        reload_plugins: true,
        reload_static_prefix: true,
      });
      await refreshInstalled();
      onPluginsChanged?.();
      setRequiresNewThread(false);
      if (res.reloaded.length > 0) {
        await onThreadsReloaded?.(res.reloaded);
        const skippedCount = res.skipped_running_ids.length;
        toast(
          skippedCount > 0
            ? t('plugins.appliedToAllIdleWithSkipped', {
                count: String(res.reloaded.length),
                skipped: String(skippedCount),
              })
            : t('plugins.appliedToAllIdle', { count: String(res.reloaded.length) }),
          { tone: 'success' },
        );
      } else {
        toast(t('plugins.noIdleThreadsToApply'), { tone: 'info' });
      }
      if (res.failed.length > 0) {
        setBannerNotice(
          t('plugins.applyFailed', { error: res.failed.map((f) => f.error).join('; ') }),
        );
      }
    } catch (e) {
      setBannerNotice(
        t('plugins.applyFailed', { error: e instanceof Error ? e.message : String(e) }),
      );
    } finally {
      setApplyingAllThreads(false);
    }
  }, [
    applyingAllThreads,
    applyingThread,
    client,
    idleThreadIds,
    onPluginsChanged,
    onThreadsReloaded,
    refreshInstalled,
    setApplyingAllThreads,
    setBannerNotice,
    setRequiresNewThread,
    t,
    toast,
  ]);

  const openMarketplaceDetail = useCallback(
    async (
      summary: MarketplacePluginSummary,
      initialTab: 'overview' | 'permissions' | 'configure' = 'overview',
    ) => {
      try {
        const full = await client.call('marketplace.detail', {
          plugin_id: summary.id,
          source: summary.source_alias ?? summary.source,
        });
        setDetailPlugin({ ...full, icon: full.icon ?? summary.icon });
        setDetailInstalled(installedById.get(summary.id) ?? null);
        setDetailTab(initialTab);
      } catch (e) {
        setBannerNotice(
          t('plugins.detailFailed', { error: e instanceof Error ? e.message : String(e) }),
        );
      }
    },
    [client, installedById, setBannerNotice, setDetailInstalled, setDetailPlugin, setDetailTab, t],
  );

  const openInstalledDetail = useCallback(
    (p: InstalledPluginInfo, initialTab: 'overview' | 'permissions' | 'configure' = 'configure') => {
      const id = pluginDisplayId(p);
      setDetailInstalled(p);
      setDetailPlugin({
        id,
        name: p.name ?? id,
        publisher: p.publisher ?? (id.includes('/') ? id.split('/')[0] : 'local'),
        summary: p.summary ?? p.description ?? '',
        description: p.description ?? p.summary,
        license: p.license,
        trust_tier: p.trust_tier ?? 'local',
        tier: p.tier,
        plugin_api: p.plugin_api,
        capabilities: p.capabilities ?? [],
        homepage: p.homepage,
        icon: p.icon,
        latest: p.version,
        version: p.version,
        permissions: p.permissions ?? {},
        providers: p.providers,
        settings: p.settings_schema,
        secrets: p.secrets_schema,
        installed: true,
        installed_version: p.version,
        enabled: p.enabled,
      });
      setDetailTab(initialTab);
    },
    [setDetailInstalled, setDetailPlugin, setDetailTab],
  );

  const beginInstallFromMarketplace = useCallback(
    async (summary: MarketplacePluginSummary) => {
      const summarySource = summary.source_alias ?? summary.source;
      try {
        const full = await client.call('marketplace.detail', {
          plugin_id: summary.id,
          source: summarySource,
        });
        setInstallTarget({
          mode: 'marketplace',
          plugin_id: summary.id,
          source: full.source_alias ?? full.source ?? summarySource,
          version: full.latest ?? summary.latest,
          detail: full,
          summary,
        });
      } catch {
        setInstallTarget({
          mode: 'marketplace',
          plugin_id: summary.id,
          source: summarySource,
          version: summary.latest,
          summary,
        });
      }
    },
    [client, setInstallTarget],
  );

  const handleToggleEnabled = useCallback(
    async (plugin: InstalledPluginInfo) => {
      const id = pluginDisplayId(plugin);
      try {
        const res = plugin.enabled
          ? await client.call('plugin.disable', { plugin_id: id })
          : await client.call('plugin.enable', { plugin_id: id });
        if (res.requires_new_thread) setRequiresNewThread(true);
        toast(
          t('plugins.toggledNotice', {
            id,
            state: res.enabled ? t('plugins.stateEnabled') : t('plugins.stateDisabled'),
          }),
          { tone: 'success' },
        );
        await refreshInstalled();
        onPluginsChanged?.();
        if (res.enabled) dispatchPluginReloaded(id);
      } catch (e) {
        setBannerNotice(e instanceof Error ? e.message : String(e));
      }
    },
    [client, onPluginsChanged, refreshInstalled, setBannerNotice, setRequiresNewThread, t, toast],
  );

  const executeUninstall = useCallback(
    async (plugin: InstalledPluginInfo) => {
      const id = pluginDisplayId(plugin);
      setUninstallBusy(true);
      const progId = startToastProgress({
        title: t('plugins.uninstall'),
        icon: 'delete',
        escalateOnLeave: true,
      });
      try {
        const res = await client.call('plugin.uninstall', { plugin_id: id });
        if (res.requires_new_thread !== false) setRequiresNewThread(true);
        completeToastProgress(progId, { title: t('plugins.uninstalledNotice', { id }) });
        setPendingUninstall(null);
        if (detailPlugin?.id === id) {
          setDetailPlugin(null);
          setDetailInstalled(null);
        }
        await refreshInstalled();
        if (view === 'marketplace') await refreshMarketplace();
        onPluginsChanged?.();
      } catch (e) {
        const msg = t('plugins.uninstallFailed', {
          error: e instanceof Error ? e.message : String(e),
        });
        failToastProgress(progId, { title: t('plugins.uninstall'), detail: msg });
      } finally {
        setUninstallBusy(false);
      }
    },
    [
      client,
      completeToastProgress,
      detailPlugin?.id,
      failToastProgress,
      onPluginsChanged,
      refreshInstalled,
      refreshMarketplace,
      setDetailInstalled,
      setDetailPlugin,
      setPendingUninstall,
      setRequiresNewThread,
      setUninstallBusy,
      startToastProgress,
      t,
      view,
    ],
  );

  return {
    ...mcpActions,
    handleSyncMarketplace,
    handleHotReload,
    handleApplyToCurrentThread,
    handleApplyToAllIdleThreads,
    openMarketplaceDetail,
    openInstalledDetail,
    beginInstallFromMarketplace,
    handleToggleEnabled,
    executeUninstall,
  };
}
