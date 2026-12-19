/**
 * PluginsView — Federated Marketplace, Installed Plugins, Permissions Review,
 * Settings/Secrets Configuration, and Hot Reload.
 *
 * Pure JSON-RPC client (AGENTS.md Invariant #3, docs/PLUGINS.md §§6-8):
 * never uses `localStorage` for plugin state or Node `fs` for manifests.
 */
import { memo, useState, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import {
  Button,
  ConfirmDialog,
  Icon,
  IconButton,
  ScrollArea,
  Segmented,
  WindowControls,
  useDismiss,
  useFeedback,
} from '../ui';
import { InstalledMcpSection } from './InstalledMcpSection';
import { InstalledSkillsSection } from './InstalledSkillsSection';
import { MarketplaceTab } from './MarketplaceTab';
import { McpAddModal } from './McpAddModal';
import { PluginDetail } from './PluginDetailPanel';
import { InstallPermissionModal, MarketplaceSourcesModal } from './PluginModals';
import { AddPluginPopoverMenu, InstallCompletedModal } from './PluginsViewModals';
import { pluginDisplayId, type View } from './pluginsHelpers';
import { dispatchPluginReloaded } from './sandboxedWebviewHelpers';
import { usePluginsState, type PluginsInitialFocus } from './usePluginsState';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface PluginsViewProps {
  client: TobiRpcClient;
  threadId?: string | null;
  idleThreadIds?: string[];
  workspaceRoot?: string | null;
  initialFocus?: PluginsInitialFocus | null;
  ttlExpired?: boolean;
  railControls?: ReactNode;
  onPluginsChanged?: () => void;
  onOpenProviderSettings?: (providerId: string) => void;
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
// Primary Export
// ---------------------------------------------------------------------------

/** Top-level Plugins & MCP management view wrapped in `React.memo`. */
export const PluginsView = memo(function PluginsView({
  client,
  threadId,
  idleThreadIds,
  workspaceRoot,
  initialFocus,
  ttlExpired = false,
  railControls,
  onPluginsChanged,
  onOpenProviderSettings,
  onSelectThread,
  onThreadsReloaded,
}: PluginsViewProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [addMenuOpen, setAddMenuOpen] = useState(false);
  const addMenuRef = useDismiss(addMenuOpen, () => setAddMenuOpen(false));

  const state = usePluginsState({
    client,
    threadId,
    idleThreadIds,
    workspaceRoot,
    initialFocus,
    onPluginsChanged,
    onSelectThread,
    onThreadsReloaded,
  });

  return (
    <>
      {state.detailPlugin ? (
        (() => {
          const detail = state.detailPlugin;
          const id = detail.id;
          const matchedInstalled = state.installedById.get(id) ?? state.detailInstalled ?? null;
          const settingsView = state.settingsUiViews.find((v) => v.plugin_id === id) ?? null;
          return (
            <PluginDetail
              client={client}
              detail={detail}
              installed={matchedInstalled}
              settingsUiView={settingsView}
              tab={state.detailTab}
              onTab={state.setDetailTab}
              onBack={() => {
                state.setDetailPlugin(null);
                state.setDetailInstalled(null);
              }}
              railControls={railControls}
              onInstall={() => {
                state.setInstallTarget({
                  mode: 'marketplace',
                  plugin_id: detail.id,
                  source: detail.source_alias ?? detail.source,
                  version: detail.latest,
                  detail,
                });
              }}
              onToggleEnabled={() =>
                matchedInstalled && void state.handleToggleEnabled(matchedInstalled)
              }
              onUninstall={() => matchedInstalled && state.setPendingUninstall(matchedInstalled)}
              onConfigured={async () => {
                state.setRequiresNewThread(true);
                await state.refreshInstalled();
                onPluginsChanged?.();
              }}
              onOpenProviderSettings={onOpenProviderSettings}
            />
          );
        })()
      ) : (
        <main className="flex min-w-0 flex-1 flex-col bg-surface-container-lowest">
      <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-gutter-md border-b border-hairline px-gutter-md">
        <div className="flex items-center gap-gutter-xs">
          {railControls}
          <span className="font-title text-title-sm text-on-surface">{t('plugins.title')}</span>
        </div>
        <WindowControls />
      </header>

      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="min-h-0 flex-1"
      >
        <div className="mx-auto flex w-full max-w-5xl flex-col gap-gutter-lg px-gutter-xl py-gutter-lg">
          <div className="flex items-start justify-between gap-gutter-md">
            <div className="flex min-w-0 flex-1 flex-col gap-gutter-2xs">
              <h1 className="font-headline text-headline-lg text-on-surface">
                {t('plugins.title')}
              </h1>
              <p className="font-body text-body-md text-on-surface-variant">
                {state.view === 'marketplace'
                  ? t('plugins.subtitleMarketplace')
                  : t('plugins.subtitleInstalled')}
              </p>
            </div>

            <div ref={addMenuRef} className="relative flex shrink-0 items-center gap-gutter-xs">
              <Segmented<View>
                mode="tabs"
                label={t('plugins.title')}
                value={state.view}
                onChange={state.setView}
                options={[
                  { value: 'marketplace', label: t('plugins.tabMarketplace') },
                  {
                    value: 'installed',
                    label: t('plugins.tabInstalled'),
                    badge: state.installedPlugins.length,
                  },
                ]}
              />
              <IconButton
                icon="add"
                label={t('plugins.addMenuLabel')}
                active={addMenuOpen}
                onClick={() => setAddMenuOpen((v) => !v)}
                className="border border-hairline"
              />
              {addMenuOpen && (
                <AddPluginPopoverMenu
                  onInstallUrl={(target) => {
                    setAddMenuOpen(false);
                    state.setInstallTarget(target);
                  }}
                  onInstallLocal={(target) => {
                    setAddMenuOpen(false);
                    state.setInstallTarget(target);
                  }}
                  onManageSources={() => {
                    setAddMenuOpen(false);
                    state.setSourcesModalOpen(true);
                  }}
                />
              )}
            </div>
          </div>

          {(state.requiresNewThread || threadId) && (
            <div className="flex flex-wrap items-center justify-between gap-gutter-sm rounded-lg border border-hairline bg-surface-container-low px-gutter-md py-gutter-xs">
              <div className="flex min-w-0 flex-1 items-center gap-gutter-xs">
                <Icon name="lock_clock" size={15} className="shrink-0 text-on-surface-variant" />
                <span className="font-body text-body-sm text-on-surface-variant">
                  {state.requiresNewThread
                    ? t('plugins.frozenNoticeChanged')
                    : t('plugins.frozenNoticeDefault')}
                  {threadId && (
                    <span className="ml-1 text-on-surface">
                      {ttlExpired ? t('plugins.ttlExpiredHint') : t('plugins.ttlWarmHint')}
                    </span>
                  )}
                </span>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-gutter-xs">
                {threadId && onSelectThread && (
                  <Button
                    variant={state.requiresNewThread ? 'primary' : 'secondary'}
                    size="sm"
                    icon="replay"
                    disabled={state.applyingThread || state.applyingAllThreads}
                    onClick={() => void state.handleApplyToCurrentThread()}
                  >
                    {state.applyingThread ? t('plugins.applyingToThread') : t('plugins.applyToThread')}
                  </Button>
                )}
                <Button
                  variant={!threadId && state.requiresNewThread ? 'primary' : 'secondary'}
                  size="sm"
                  icon="sync"
                  disabled={
                    state.applyingThread ||
                    state.applyingAllThreads ||
                    (idleThreadIds !== undefined && idleThreadIds.length === 0)
                  }
                  onClick={() => void state.handleApplyToAllIdleThreads()}
                >
                  {state.applyingAllThreads
                    ? t('plugins.applyingToAllIdle')
                    : t('plugins.applyToAllIdle')}
                </Button>
              </div>
            </div>
          )}

          {state.bannerNotice && (
            <div className="flex items-center gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs">
              <Icon name="info" size={14} className="text-on-surface-variant" />
              <span className="flex-1 font-body text-body-sm text-on-surface">
                {state.bannerNotice}
              </span>
              <IconButton
                icon="close"
                label={t('pluginUi.dismissNotice')}
                size={14}
                onClick={() => state.setBannerNotice(null)}
              />
            </div>
          )}

          {state.view === 'marketplace' ? (
            <MarketplaceTab
              query={state.query}
              onQueryChange={state.setQuery}
              capabilityFilter={state.capabilityFilter}
              onCapabilityFilterChange={state.setCapabilityFilter}
              sources={state.sources}
              marketPlugins={state.marketPlugins}
              marketLoading={state.marketLoading}
              marketError={state.marketError}
              syncing={state.syncing}
              installedById={state.installedById}
              onOpenSourcesModal={() => state.setSourcesModalOpen(true)}
              onSyncMarketplace={() => void state.handleSyncMarketplace()}
              onInstallLocal={() => state.setInstallTarget({ mode: 'local', local_path: '' })}
              onOpenDetail={(c) => void state.openMarketplaceDetail(c)}
              onBeginInstall={(c) => void state.beginInstallFromMarketplace(c)}
              onConfigureInstalled={(item) => state.openInstalledDetail(item, 'configure')}
            />
          ) : (
            <div key="tab:installed" className="tobi-view-in flex flex-col gap-gutter-sm">
              <InstalledMcpSection
                query={state.query}
                setQuery={state.setQuery}
                installedLoading={state.installedLoading}
                refreshInstalled={state.refreshInstalled}
                reloadingPlugins={state.reloadingPlugins}
                handleHotReload={state.handleHotReload}
                threadId={threadId}
                onSelectThread={onSelectThread}
                requiresNewThread={state.requiresNewThread}
                applyingThread={state.applyingThread}
                handleApplyToCurrentThread={state.handleApplyToCurrentThread}
                expand={state.expand}
                setExpand={state.setExpand}
                filteredInstalled={state.filteredInstalled}
                railUiViews={state.railUiViews}
                setView={state.setView}
                setInstallTarget={state.setInstallTarget}
                openInstalledDetail={state.openInstalledDetail}
                onOpenProviderSettings={onOpenProviderSettings}
                setPendingUninstall={state.setPendingUninstall}
                handleToggleEnabled={state.handleToggleEnabled}
                mcpSectionRef={state.mcpSectionRef}
                serverMcp={state.filteredMcp}
                setMcpAddOpen={state.setMcpAddOpen}
                mcpBusyName={state.mcpBusyName}
                handleToggleMcp={state.handleToggleMcp}
                setPendingMcpRemove={state.setPendingMcpRemove}
              />
              <InstalledSkillsSection
                skills={state.filteredSkills}
                expanded={state.expand.skills}
                onToggle={() => state.setExpand((e) => ({ ...e, skills: !e.skills }))}
                onRequestRemove={state.setPendingSkillRemove}
              />
            </div>
          )}
        </div>
      </ScrollArea>
    </main>
      )}

      <InstallPermissionModal
        client={client}
        target={state.installTarget}
        onClose={() => state.setInstallTarget(null)}
        onInstalled={async (result) => {
          state.setInstallTarget(null);
          state.setRequiresNewThread(result.requires_new_thread);
          const firstProvId =
            result.providers?.find((p) => Boolean(p.provider_id))?.provider_id ?? null;
          state.setInstallDone({
            plugin_id: result.plugin_id,
            version: result.version,
            first_provider_id: firstProvId,
          });
          await state.refreshInstalled();
          if (state.view === 'marketplace') await state.refreshMarketplace();
          onPluginsChanged?.();
          if (result.plugin_id) dispatchPluginReloaded(result.plugin_id);
        }}
      />

      <InstallCompletedModal
        installDone={state.installDone}
        onClose={() => state.setInstallDone(null)}
        onConfigure={(id) => {
          const found = state.installedById.get(id);
          if (found) state.openInstalledDetail(found, 'configure');
          else state.setView('installed');
        }}
        onConfigureProvider={onOpenProviderSettings}
      />

      <MarketplaceSourcesModal
        open={state.sourcesModalOpen}
        client={client}
        sources={state.sources}
        onClose={() => state.setSourcesModalOpen(false)}
        onChanged={state.refreshMarketplace}
      />

      <ConfirmDialog
        open={state.pendingUninstall !== null}
        title={t('plugins.uninstallTitle')}
        description={
          state.pendingUninstall
            ? state.pendingUninstall.providers && state.pendingUninstall.providers.length > 0
              ? t('plugins.uninstallConfirmWithProviders', {
                  name: state.pendingUninstall.name ?? pluginDisplayId(state.pendingUninstall),
                })
              : t('plugins.uninstallConfirm', {
                  name: state.pendingUninstall.name ?? pluginDisplayId(state.pendingUninstall),
                })
            : ''
        }
        confirmLabel={t('plugins.uninstall')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={state.uninstallBusy}
        onCancel={() => state.setPendingUninstall(null)}
        onConfirm={() => {
          if (state.pendingUninstall) void state.executeUninstall(state.pendingUninstall);
        }}
      />

      <McpAddModal
        client={client}
        open={state.mcpAddOpen}
        workspaceRoot={workspaceRoot}
        onClose={() => state.setMcpAddOpen(false)}
        onAdded={(res) => {
          state.setMcpAddOpen(false);
          if (Array.isArray(res.servers)) state.setServerMcp(res.servers);
          if (res.requires_new_thread) state.setRequiresNewThread(true);
          toast(
            t('plugins.toggledNotice', { id: res.name, state: t('plugins.stateEnabled') }),
            { tone: 'success' },
          );
          onPluginsChanged?.();
        }}
      />

      <ConfirmDialog
        open={Boolean(state.pendingMcpRemove)}
        title={t('plugins.mcpRemoveTitle')}
        description={t('plugins.mcpRemoveConfirm', {
          name: state.pendingMcpRemove?.name ?? '',
        })}
        confirmLabel={t('plugins.mcpRemove')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={state.mcpRemoveBusy}
        onCancel={() => state.setPendingMcpRemove(null)}
        onConfirm={() => {
          if (state.pendingMcpRemove) void state.handleRemoveMcp(state.pendingMcpRemove);
        }}
      />

      <ConfirmDialog
        open={Boolean(state.pendingSkillRemove)}
        title={t('plugins.skillRemoveTitle')}
        description={t('plugins.skillRemoveConfirm', {
          name: state.pendingSkillRemove?.name ?? '',
        })}
        confirmLabel={t('plugins.skillRemove')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={state.skillRemoveBusy}
        onCancel={() => state.setPendingSkillRemove(null)}
        onConfirm={() => {
          if (state.pendingSkillRemove) void state.handleRemoveSkill(state.pendingSkillRemove);
        }}
      />
    </>
  );
});
