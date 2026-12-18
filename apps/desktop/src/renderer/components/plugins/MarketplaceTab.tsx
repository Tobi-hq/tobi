/**
 * MarketplaceTab — marketplace search bar, capability filter pills, empty
 * state, and staggered grid of `MarketplacePluginSummary` cards.
 */
import type { InstalledPluginInfo, MarketplacePluginSummary, MarketplaceSource } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  Button,
  DelayedSkeleton,
  EmptyState,
  Icon,
  SearchField,
  SearchNoResultsWireframe,
  Tag,
  cx,
  friendlyErrorMessage,
  staggerStyle,
} from '../ui';
import { PluginLogo } from './PluginLogo';
import {
  CAPABILITY_META,
  tierLabel,
  trustLabel,
  trustTone,
  type CapabilityFilter,
} from './pluginsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface MarketplaceTabProps {
  query: string;
  onQueryChange: (q: string) => void;
  capabilityFilter: CapabilityFilter;
  onCapabilityFilterChange: (c: CapabilityFilter) => void;
  sources: MarketplaceSource[];
  marketPlugins: MarketplacePluginSummary[];
  marketLoading: boolean;
  marketError: string | null;
  syncing: boolean;
  installedById: Map<string, InstalledPluginInfo>;
  onOpenSourcesModal: () => void;
  onSyncMarketplace: () => void;
  onInstallLocal: () => void;
  onOpenDetail: (summary: MarketplacePluginSummary) => void;
  onBeginInstall: (summary: MarketplacePluginSummary) => void;
  onConfigureInstalled: (installed: InstalledPluginInfo) => void;
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function MarketplacePluginCard({
  plugin,
  index,
  installedItem,
  onOpenDetail,
  onBeginInstall,
  onConfigureInstalled,
}: {
  plugin: MarketplacePluginSummary;
  index: number;
  installedItem: InstalledPluginInfo | undefined;
  onOpenDetail: (summary: MarketplacePluginSummary) => void;
  onBeginInstall: (summary: MarketplacePluginSummary) => void;
  onConfigureInstalled: (installed: InstalledPluginInfo) => void;
}) {
  const { t } = useI18n();
  const isInstalled = Boolean(installedItem || plugin.installed);
  const installedVer = installedItem?.version ?? plugin.installed_version;
  const hasUpgrade = Boolean(
    isInstalled && installedVer && plugin.latest && installedVer !== plugin.latest,
  );

  return (
    <article
      style={staggerStyle(index)}
      className="tobi-stagger-item flex h-full flex-col justify-between gap-gutter-md rounded-md border border-hairline bg-surface-container-lowest p-gutter-md transition-colors duration-state-change ease-state-change hover:border-outline-variant"
    >
      <div className="flex flex-col gap-gutter-sm">
        <div className="flex items-start justify-between gap-gutter-sm">
          <div className="flex min-w-0 items-center gap-gutter-sm">
            <PluginLogo icon={plugin.icon} name={plugin.name} size="md" />
            <div className="flex min-w-0 flex-col">
              <h2 className="truncate font-title text-title-md text-on-surface">{plugin.name}</h2>
              <span className="truncate font-body text-body-sm text-on-surface-variant">
                {plugin.publisher} ·{' '}
                <span className="font-code text-code-sm">v{plugin.latest}</span>
              </span>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-1">
            <Tag tone={trustTone(plugin.trust_tier)}>{trustLabel(plugin.trust_tier, t)}</Tag>
            {plugin.tier === 'kernel' && <Tag tone="del">{tierLabel('kernel', t)}</Tag>}
            {isInstalled && <Tag tone="add">{t('plugins.installedBadge')}</Tag>}
          </div>
        </div>

        <p className="font-body text-body-md text-on-surface">{plugin.summary}</p>

        <div className="flex flex-wrap items-center gap-1">
          {(plugin.capabilities ?? []).map((cap) => (
            <span
              key={cap}
              className="inline-flex items-center gap-1 rounded border border-hairline bg-surface-container-low px-2 py-0 font-label text-label-sm text-on-surface-variant"
            >
              <Icon name={CAPABILITY_META[cap]?.icon ?? 'extension'} size={12} />
              {CAPABILITY_META[cap] ? t(CAPABILITY_META[cap].labelKey) : cap}
            </span>
          ))}
        </div>

        {plugin.providers && plugin.providers.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            {plugin.providers.map((prov, idx) => (
              <span
                key={prov.provider_id || prov.protocol_id || idx}
                className="inline-flex items-center gap-1 rounded border border-hairline bg-surface-container px-2 py-0 font-code text-code-sm text-on-surface-variant"
              >
                <span>{prov.label || prov.protocol_label || prov.provider_id || prov.protocol_id}</span>
                {prov.mode === 'custom_transport' && prov.register_wire_format && (
                  <span>· {t('plugins.providerWireBadge')}</span>
                )}
              </span>
            ))}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between border-t border-hairline pt-gutter-xs">
        <div className="flex items-center gap-gutter-xs text-on-surface-variant">
          <span className="font-code text-code-sm">
            {plugin.source_alias ?? plugin.source ?? 'marketplace'}
          </span>
          {plugin.license && <span className="font-label text-label-sm">· {plugin.license}</span>}
        </div>
        <div className="flex items-center gap-gutter-xs">
          <Button variant="ghost" onClick={() => onOpenDetail(plugin)}>
            {t('plugins.details')}
          </Button>
          {hasUpgrade ? (
            <Button variant="primary" onClick={() => onBeginInstall(plugin)}>
              {t('plugins.update')}
            </Button>
          ) : !isInstalled ? (
            <Button variant="primary" onClick={() => onBeginInstall(plugin)}>
              {t('plugins.install')}
            </Button>
          ) : (
            <Button
              variant="secondary"
              onClick={() => installedItem && onConfigureInstalled(installedItem)}
            >
              {t('plugins.configure')}
            </Button>
          )}
        </div>
      </div>
    </article>
  );
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Federated plugin marketplace tab with search, capability pills, and cards. */
export function MarketplaceTab({
  query,
  onQueryChange,
  capabilityFilter,
  onCapabilityFilterChange,
  sources,
  marketPlugins,
  marketLoading,
  marketError,
  syncing,
  installedById,
  onOpenSourcesModal,
  onSyncMarketplace,
  onInstallLocal,
  onOpenDetail,
  onBeginInstall,
  onConfigureInstalled,
}: MarketplaceTabProps) {
  const { t } = useI18n();
  const capabilityTabs: [CapabilityFilter, string][] = [
    ['all', t('plugins.capAll')],
    ['providers', t('plugins.capProviders')],
    ['backend', t('plugins.capBackend')],
    ['sandbox', t('plugins.capSandbox')],
    ['frontend', t('plugins.capFrontend')],
    ['themes', t('plugins.capThemes')],
    ['skills', t('plugins.capSkills')],
  ];

  return (
    <div key="tab:marketplace" className="tobi-view-in flex flex-col gap-gutter-lg">
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
        <div className="min-w-[240px] flex-1">
          <SearchField
            label={t('plugins.searchMarketplace')}
            placeholder={t('plugins.searchMarketplacePlaceholder')}
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
          />
        </div>
        <div className="flex flex-wrap items-center gap-gutter-xs">
          <Button variant="secondary" icon="hub" onClick={onOpenSourcesModal}>
            {t('plugins.sourcesCount', { count: sources.length })}
          </Button>
          <Button
            variant="secondary"
            icon="sync"
            spinIcon
            loading={syncing}
            onClick={onSyncMarketplace}
          >
            {t('plugins.sync')}
          </Button>
        </div>
      </div>

      <div
        className="flex flex-wrap items-center gap-gutter-2xs"
        role="group"
        aria-label={t('plugins.searchMarketplace')}
      >
        {capabilityTabs.map(([value, label]) => (
          <button
            key={value}
            type="button"
            onClick={() => onCapabilityFilterChange(value)}
            className={cx(
              'rounded-full px-gutter-sm py-gutter-2xs font-label text-label-md',
              'transition-colors duration-state-change ease-state-change',
              capabilityFilter === value
                ? 'bg-primary text-on-primary'
                : 'border border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {marketError && marketPlugins.length > 0 && (
        <div className="rounded-lg bg-diff-del-bg px-gutter-md py-gutter-xs font-body text-body-sm text-diff-del">
          {marketError}
        </div>
      )}

      {marketLoading && marketPlugins.length === 0 ? (
        <DelayedSkeleton loading rows={6} variant="cards" />
      ) : marketError && marketPlugins.length === 0 ? (
        (() => {
          const friendly = friendlyErrorMessage(marketError, {
            loadFailedTitle: t('common.loadFailedTitle'),
            connectionLostDesc: t('common.connectionLostDesc'),
            timeoutDesc: t('common.timeoutDesc'),
            genericDesc: t('common.genericLoadErrorDesc'),
          });
          return (
            <EmptyState
              icon="cloud_off"
              title={friendly.title}
              description={friendly.description}
              details={friendly.details}
              detailsLabel={t('stream.details')}
              action={
                <Button
                  variant="secondary"
                  icon="refresh"
                  spinIcon
                  loading={syncing}
                  onClick={onSyncMarketplace}
                >
                  {t('common.retry')}
                </Button>
              }
            />
          );
        })()
      ) : marketPlugins.length === 0 ? (
        query.trim() || capabilityFilter !== 'all' ? (
          <EmptyState
            live
            illustration={<SearchNoResultsWireframe />}
            title={t('plugins.noMatchTitle')}
            description={t('plugins.noMatchSearchDesc')}
            action={
              <Button
                variant="secondary"
                onClick={() => {
                  onQueryChange('');
                  onCapabilityFilterChange('all');
                }}
              >
                {t('common.clearFilters')}
              </Button>
            }
          />
        ) : (
        <EmptyState
          icon={sources.length === 0 ? 'cloud_off' : 'extension'}
          title={sources.length === 0 ? t('plugins.noSourcesTitle') : t('plugins.noMatchTitle')}
          description={
            sources.length === 0
              ? t('plugins.noSourcesDesc')
              : t('plugins.noMatchUnsyncedDesc')
          }
          action={
            <div className="flex flex-wrap items-center justify-center gap-gutter-xs">
              <Button
                variant="primary"
                icon="sync"
                spinIcon
                loading={syncing}
                onClick={onSyncMarketplace}
              >
                {t('plugins.syncMarketplace')}
              </Button>
              <Button variant="secondary" icon="hub" onClick={onOpenSourcesModal}>
                {t('plugins.manageSources')}
              </Button>
              <Button variant="secondary" icon="folder_open" onClick={onInstallLocal}>
                {t('plugins.installFromLocal')}
              </Button>
            </div>
          }
        />
        )
      ) : (
        <section
          aria-label={t('plugins.tabMarketplace')}
          className="grid grid-cols-1 gap-gutter-md md:grid-cols-2"
        >
          {marketPlugins.map((c, idx) => (
            <MarketplacePluginCard
              key={`${c.source_alias ?? c.source ?? 'src'}:${c.id}`}
              plugin={c}
              index={idx}
              installedItem={installedById.get(c.id)}
              onOpenDetail={onOpenDetail}
              onBeginInstall={onBeginInstall}
              onConfigureInstalled={onConfigureInstalled}
            />
          ))}
        </section>
      )}
    </div>
  );
}
