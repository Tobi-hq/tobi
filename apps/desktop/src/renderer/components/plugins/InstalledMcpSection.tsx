/**
 * InstalledMcpSection — Installed Plugins accordion and MCP Servers accordion
 * inside `PluginsView` with search, hot reload, enable toggles, and removal.
 */
import type { Dispatch, RefObject, SetStateAction } from 'react';
import type {
  InstalledPluginInfo,
  McpServerRecord,
  PluginUiViewDescriptor,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { pluginRailViewKey, usePinnedPluginViews } from '../rail/usePinnedPluginViews';
import {
  Button,
  DelayedSkeleton,
  EmptyState,
  Icon,
  IconButton,
  PluginsWireframe,
  SearchField,
  Switch,
  Tag,
  cx,
  useFeedback,
} from '../ui';
import { Accordion } from './PluginDetailPanel';
import {
  formatPluginHealth,
  pluginDisplayId,
  tierLabel,
  trustLabel,
  trustTone,
  type PendingInstallTarget,
  type View,
} from './pluginsHelpers';
import { PluginLogo } from './PluginLogo';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface InstalledMcpSectionProps {
  query: string;
  setQuery: (q: string) => void;
  installedLoading: boolean;
  refreshInstalled: () => Promise<void>;
  reloadingPlugins: boolean;
  handleHotReload: () => Promise<void>;
  threadId?: string | null;
  onSelectThread?: (threadId: string) => void;
  requiresNewThread: boolean;
  applyingThread: boolean;
  handleApplyToCurrentThread: () => Promise<void>;
  expand: { plugins: boolean; mcp: boolean; skills: boolean };
  setExpand: Dispatch<SetStateAction<{ plugins: boolean; mcp: boolean; skills: boolean }>>;
  filteredInstalled: InstalledPluginInfo[];
  railUiViews?: PluginUiViewDescriptor[];
  setView: (v: View) => void;
  setInstallTarget: (t: PendingInstallTarget | null) => void;
  openInstalledDetail: (
    p: InstalledPluginInfo,
    tab: 'overview' | 'permissions' | 'configure',
  ) => void;
  onOpenProviderSettings?: (providerId: string) => void;
  setPendingUninstall: (p: InstalledPluginInfo | null) => void;
  handleToggleEnabled: (p: InstalledPluginInfo) => Promise<void>;
  mcpSectionRef: RefObject<HTMLDivElement>;
  serverMcp: McpServerRecord[];
  setMcpAddOpen: (open: boolean) => void;
  mcpBusyName: string | null;
  handleToggleMcp: (s: McpServerRecord) => Promise<void>;
  setPendingMcpRemove: (s: McpServerRecord | null) => void;
}

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

function resolveMcpStatus(
  s: McpServerRecord,
  t: ReturnType<typeof useI18n>['t'],
): { statusText: string; tagTone: 'add' | 'del' | 'neutral' } {
  if (s.status === 'disabled') {
    return { statusText: t('plugins.mcpStatusDisabled'), tagTone: 'neutral' };
  }
  if (s.status === 'configured') {
    return {
      statusText: t('plugins.mcpStatusConfigured'),
      tagTone: s.connected === false ? 'del' : 'add',
    };
  }
  if (s.connected === false) {
    return { statusText: t('plugins.mcpDisconnected'), tagTone: 'del' };
  }
  return { statusText: s.status ?? t('plugins.mcpConnected'), tagTone: 'add' };
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the Installed Plugins & MCP Servers management tab body. */
export function InstalledMcpSection({
  query,
  setQuery,
  installedLoading,
  refreshInstalled,
  reloadingPlugins,
  handleHotReload,
  threadId,
  onSelectThread,
  requiresNewThread,
  applyingThread,
  handleApplyToCurrentThread,
  expand,
  setExpand,
  filteredInstalled,
  railUiViews = [],
  setView,
  setInstallTarget,
  openInstalledDetail,
  onOpenProviderSettings,
  setPendingUninstall,
  handleToggleEnabled,
  mcpSectionRef,
  serverMcp,
  setMcpAddOpen,
  mcpBusyName,
  handleToggleMcp,
  setPendingMcpRemove,
}: InstalledMcpSectionProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const { pinnedKeySet, togglePin } = usePinnedPluginViews(railUiViews);

  return (
    <div className="flex flex-col gap-gutter-sm">
      <div className="flex flex-wrap items-center gap-gutter-sm">
        <div className="min-w-[220px] flex-1">
          <SearchField
            label={t('plugins.filterInstalled')}
            placeholder={t('plugins.filterInstalledPlaceholder')}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <Button
          variant="secondary"
          icon="refresh"
          spinIcon
          loading={installedLoading}
          onClick={() => void refreshInstalled().then(() => toast(t('common.refreshed')))}
        >
          {t('plugins.refresh')}
        </Button>
        <Button
          variant="secondary"
          icon="sync"
          spinIcon
          loading={reloadingPlugins}
          onClick={() => void handleHotReload()}
        >
          {t('plugins.hotReload')}
        </Button>
        {threadId && onSelectThread && (
          <Button
            variant={requiresNewThread ? 'primary' : 'secondary'}
            icon="replay"
            loading={applyingThread}
            onClick={() => void handleApplyToCurrentThread()}
          >
            {t('plugins.applyToThread')}
          </Button>
        )}
      </div>

      <Accordion
        title={t('plugins.installedSection')}
        count={filteredInstalled.length}
        expanded={expand.plugins}
        onToggle={() => setExpand((e) => ({ ...e, plugins: !e.plugins }))}
        actionLabel={t('plugins.installPathOrUrl')}
        onAction={() => setInstallTarget({ mode: 'local', local_path: '' })}
      >
        {installedLoading && filteredInstalled.length === 0 ? (
          <DelayedSkeleton loading rows={4} variant="list" />
        ) : filteredInstalled.length === 0 ? (
          <div className="px-gutter-md py-gutter-md">
            <EmptyState
              illustration={<PluginsWireframe />}
              title={t('plugins.noInstalledTitle')}
              description={t('plugins.noInstalledDesc')}
              action={
                <Button variant="primary" onClick={() => setView('marketplace')}>
                  {t('plugins.browseMarketplace')}
                </Button>
              }
              secondaryAction={
                <Button
                  variant="secondary"
                  onClick={() => setInstallTarget({ mode: 'local', local_path: '' })}
                >
                  {t('plugins.installFromLocal')}
                </Button>
              }
            />
          </div>
        ) : (
          filteredInstalled.map((p) => {
            const id = pluginDisplayId(p);
            return (
              <div
                key={id}
                className="flex flex-wrap items-center justify-between gap-gutter-md px-gutter-md py-gutter-sm"
              >
                <div className="flex min-w-0 items-center gap-gutter-sm">
                  <PluginLogo icon={p.icon} name={p.name ?? id} size="sm" />
                  <div className="flex min-w-0 flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-gutter-xs">
                      <span className="font-title text-title-sm text-on-surface">
                        {p.name ?? id}
                      </span>
                      <span className="font-code text-code-sm text-on-surface-variant">
                        v{p.version}
                      </span>
                      <Tag tone={trustTone(p.trust_tier)}>{trustLabel(p.trust_tier, t)}</Tag>
                      <Tag tone={p.tier === 'kernel' ? 'del' : 'neutral'}>
                        {tierLabel(p.tier, t)}
                      </Tag>
                      {p.spec_format === 'agent-plugins' && (
                        <Tag tone="running">
                          {t('plugins.agentPluginsBadge', { version: p.spec_version || '1.1' })}
                        </Tag>
                      )}
                      {(() => {
                        const h = formatPluginHealth(p.health, p.enabled);
                        return h ? <Tag tone={h.tone}>{h.label}</Tag> : null;
                      })()}
                    </div>
                    <div className="flex flex-wrap items-center gap-1 font-body text-body-sm text-on-surface-variant">
                      <span className="font-code text-code-sm">{id}</span>
                      {p.summary && <span>· {p.summary}</span>}
                    </div>
                    {p.providers && p.providers.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1">
                        {p.providers.map((prov, idx) => {
                          const provId = prov.provider_id || prov.protocol_id || '';
                          const st = prov.provider_id ? p.provider_auth_states?.[prov.provider_id] : undefined;
                          const pillTone = st?.needs_reauth
                            ? 'del'
                            : st?.authenticated
                              ? 'add'
                              : 'neutral';
                          const pillLabel = st?.needs_reauth
                            ? t('providers.oauth.statusNeedsReauth')
                            : st?.authenticated
                              ? t('providers.oauth.statusAuthorized')
                              : prov.mode === 'custom_transport' && prov.register_wire_format
                                ? t('plugins.providerWireBadge')
                                : t('providers.oauth.statusSignedOut');
                          return (
                            <span
                              key={provId || idx}
                              className="inline-flex items-center gap-1 rounded border border-hairline bg-surface-container-low px-2 py-0 font-body text-body-sm text-on-surface-variant"
                            >
                              <Icon name="hub" size={12} />
                              <span>{prov.label || prov.protocol_label || provId}</span>
                              <Tag tone={pillTone}>{pillLabel}</Tag>
                            </span>
                          );
                        })}
                      </div>
                    )}
                    {p.error && (
                      <span className="font-body text-body-sm text-diff-del">{p.error}</span>
                    )}
                    {(() => {
                      const pluginViews = railUiViews.filter((v) => v.plugin_id === id);
                      if (pluginViews.length === 0) return null;
                      return (
                        <div className="flex flex-wrap items-center gap-1 pt-1">
                          {pluginViews.map((pv) => {
                            const key = pluginRailViewKey(pv);
                            const pinned = pinnedKeySet.has(key);
                            return (
                              <button
                                key={key}
                                type="button"
                                onClick={() => togglePin(key)}
                                className={cx(
                                  'inline-flex items-center gap-1 rounded-md px-2 py-0 leading-5 font-label text-label-sm transition-colors',
                                  pinned
                                    ? 'bg-primary/12 text-primary hover:bg-primary/20'
                                    : 'bg-surface-container text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface',
                                )}
                              >
                                <Icon name="push_pin" size={12} />
                                <span>
                                  {pinned
                                    ? t('plugins.pinnedToSidebar', { title: pv.title })
                                    : t('plugins.pinToSidebar', { title: pv.title })}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      );
                    })()}
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-gutter-xs">
                  {p.providers?.some((prov) => Boolean(prov.provider_id)) && onOpenProviderSettings && (
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => {
                        const firstPid = p.providers?.find((prov) => Boolean(prov.provider_id))?.provider_id;
                        if (firstPid) onOpenProviderSettings(firstPid);
                      }}
                    >
                      {t('plugins.manageProviderModels')}
                    </Button>
                  )}
                  <Button variant="secondary" onClick={() => openInstalledDetail(p, 'configure')}>
                    {t('plugins.configure')}
                  </Button>
                  <Button variant="ghost" onClick={() => openInstalledDetail(p, 'overview')}>
                    {t('plugins.details')}
                  </Button>
                  <IconButton
                    icon="delete"
                    label={t('plugins.uninstallLabel', { name: p.name ?? id })}
                    onClick={() => setPendingUninstall(p)}
                  />
                  <Switch
                    checked={Boolean(p.enabled)}
                    onChange={() => void handleToggleEnabled(p)}
                    label={t('plugins.toggleLabel', { name: p.name ?? id })}
                  />
                </div>
              </div>
            );
          })
        )}
      </Accordion>

      <div ref={mcpSectionRef}>
        <Accordion
          title={t('plugins.mcpSection')}
          count={serverMcp.length}
          expanded={expand.mcp}
          onToggle={() => setExpand((e) => ({ ...e, mcp: !e.mcp }))}
          actionLabel={t('plugins.mcpAdd')}
          onAction={() => setMcpAddOpen(true)}
        >
          {serverMcp.length === 0 ? (
            <div className="px-gutter-md py-gutter-sm">
              <span className="font-body text-body-sm text-on-surface-variant">
                {t('plugins.noMcp')}
              </span>
            </div>
          ) : (
            serverMcp.map((s, idx) => {
              const name = s.name || `server-${idx}`;
              const isRuntimeOnly = s.source === 'runtime';
              const enabled = s.enabled ?? s.status !== 'disabled';
              const cmdLine = s.command
                ? [s.command, ...(s.args ?? [])].join(' ')
                : s.url || s.transport || 'mcp';
              const { statusText, tagTone } = resolveMcpStatus(s, t);
              return (
                <div
                  key={`${name}-${s.scope ?? idx}`}
                  className="flex items-center justify-between gap-gutter-md px-gutter-md py-gutter-sm"
                >
                  <div className="flex min-w-0 items-center gap-gutter-sm">
                    <Icon name="dns" size={16} className="shrink-0 text-on-surface-variant" />
                    <div className="flex min-w-0 flex-col">
                      <div className="flex min-w-0 items-center gap-1">
                        <span className="truncate font-title text-title-sm text-on-surface">
                          {name}
                        </span>
                        {s.transport && <Tag tone="neutral">{s.transport}</Tag>}
                        {s.scope && <Tag tone="neutral">{s.scope}</Tag>}
                      </div>
                      <span className="truncate font-code text-code-sm text-on-surface-variant">
                        {cmdLine}
                      </span>
                      {s.env_keys && s.env_keys.length > 0 && (
                        <span className="truncate font-code text-[11px] text-on-surface-variant">
                          {t('plugins.mcpEnvKeys', { keys: s.env_keys.join(', ') })}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <Tag tone={tagTone}>{statusText}</Tag>
                    {isRuntimeOnly ? (
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {t('plugins.mcpRuntimeOnlyHint')}
                      </span>
                    ) : (
                      <>
                        <Switch
                          checked={enabled}
                          disabled={mcpBusyName === name}
                          onChange={() => void handleToggleMcp(s)}
                          label={t('plugins.mcpToggleLabel', { name })}
                        />
                        <IconButton
                          icon="delete_outline"
                          label={t('plugins.mcpRemove')}
                          onClick={() => setPendingMcpRemove(s)}
                          size={16}
                        />
                      </>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </Accordion>
      </div>
    </div>
  );
}
