/**
 * PluginDetailPanel — shared `Accordion` container and `PluginDetail` view
 * displaying plugin metadata, capabilities, permissions, and configuration.
 */
import { memo, useMemo, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  MarketplacePluginDetail,
  PluginTier,
  PluginUiViewDescriptor,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  Button,
  ExpandChevron,
  Expandable,
  Icon,
  ScrollArea,
  Switch,
  Tag,
  WindowControls,
  cx,
} from '../ui';
import { PluginConfigurationPanel } from './PluginConfigurationPanel';
import { PluginLogo } from './PluginLogo';
import {
  CAPABILITY_META,
  describePermissions,
  tierLabel,
  trustLabel,
  trustTone,
} from './pluginsHelpers';

// ---------------------------------------------------------------------------
// Re-exports & Types
// ---------------------------------------------------------------------------

export {
  PluginConfigurationPanel,
  type PluginConfigurationPanelProps,
} from './PluginConfigurationPanel';

export type PluginDetailTab = 'overview' | 'permissions' | 'configure';

export interface PluginDetailProps {
  client: TobiRpcClient;
  detail: MarketplacePluginDetail;
  installed: InstalledPluginInfo | null;
  settingsUiView: PluginUiViewDescriptor | null;
  tab: PluginDetailTab;
  onTab: (t: PluginDetailTab) => void;
  onBack: () => void;
  railControls?: ReactNode;
  onInstall: () => void;
  onToggleEnabled: () => void;
  onUninstall: () => void;
  onConfigured: () => Promise<void>;
  onOpenProviderSettings?: (providerId: string) => void;
}

// ---------------------------------------------------------------------------
// Components
// ---------------------------------------------------------------------------

/** Collapsible section card with count pill and optional header action button. */
export function Accordion({
  title,
  count,
  expanded,
  onToggle,
  actionLabel,
  onAction,
  children,
}: {
  title: string;
  count: number;
  expanded: boolean;
  onToggle: () => void;
  actionLabel?: string;
  onAction?: () => void;
  children: ReactNode;
}) {
  return (
    <section className="overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest">
      <div
        className={cx(
          'flex items-center justify-between gap-gutter-sm bg-surface-container-low px-gutter-md py-gutter-sm',
          expanded && 'border-b border-hairline',
        )}
      >
        <button
          type="button"
          aria-expanded={expanded}
          onClick={onToggle}
          className="flex items-center gap-gutter-xs text-left"
        >
          <ExpandChevron open={expanded} size={16} className="text-on-surface-variant" />
          <span className="font-title text-title-sm text-on-surface">{title}</span>
          <span className="rounded-full bg-surface-container px-gutter-xs font-label text-label-sm text-on-surface-variant tabular-nums">
            {count}
          </span>
        </button>
        {actionLabel && onAction && (
          <button
            type="button"
            onClick={onAction}
            className="inline-flex items-center gap-gutter-2xs rounded px-gutter-xs py-gutter-2xs font-label text-label-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="add" size={14} />
            {actionLabel}
          </button>
        )}
      </div>
      <Expandable open={expanded}>
        <div className="divide-y divide-hairline">{children}</div>
      </Expandable>
    </section>
  );
}

/** Full-pane plugin detail view with Overview, Permissions, and Configure tabs. */
export const PluginDetail = memo(function PluginDetail({
  client,
  detail,
  installed,
  settingsUiView,
  tab,
  onTab,
  onBack,
  railControls,
  onInstall,
  onToggleEnabled,
  onUninstall,
  onConfigured,
  onOpenProviderSettings,
}: PluginDetailProps) {
  const { t } = useI18n();
  const detailProviders = installed?.providers ?? detail.providers ?? [];
  const permRows = useMemo(
    () => describePermissions(detail.permissions, t),
    [detail.permissions, t],
  );
  const version = installed?.version ?? detail.latest ?? detail.version ?? '1.0.0';
  const tier: PluginTier = installed?.tier ?? detail.tier ?? 'stable';
  const detailTabs: [PluginDetailTab, string][] = [
    ['overview', t('plugins.detail.tabOverview')],
    ['permissions', t('plugins.detail.tabPermissions')],
  ];
  if (installed) detailTabs.push(['configure', t('plugins.detail.tabConfigure')]);

  const metaRows: [string, string][] = [
    [t('plugins.detail.metaId'), detail.id],
    [t('plugins.detail.metaVersion'), `v${version}`],
    [t('plugins.detail.metaTier'), tierLabel(tier, t)],
    [
      t('plugins.detail.metaApi'),
      installed?.spec_format === 'agent-plugins'
        ? `Agent Plugins ${installed.spec_version ?? '1.1.0'}`
        : (detail.plugin_api ?? installed?.plugin_api ?? '1'),
    ],
    [t('plugins.detail.metaTrust'), trustLabel(detail.trust_tier, t)],
    [t('plugins.detail.metaLicense'), detail.license ?? t('plugins.detail.licenseUnspecified')],
  ];

  return (
    <main className="flex min-w-0 flex-1 flex-col bg-surface-container-lowest">
      <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-gutter-md border-b border-hairline px-gutter-lg">
        <div className="flex items-center gap-gutter-xs">
          {railControls}
          <nav aria-label="Breadcrumb" className="flex items-center gap-gutter-xs">
            <button
              type="button"
              onClick={onBack}
              className="app-no-drag inline-flex items-center gap-gutter-2xs font-label text-label-md text-on-surface-variant transition-colors hover:text-on-surface"
            >
              <Icon name="arrow_back" size={15} />
              {t('plugins.title')}
            </button>
            <span className="font-body text-body-sm text-on-surface-variant">/</span>
            <span className="font-title text-title-sm text-on-surface">{detail.name}</span>
          </nav>
        </div>
        <WindowControls />
      </header>

      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="min-h-0 flex-1"
      >
        <div className="tobi-view-in mx-auto flex w-full max-w-5xl flex-col gap-gutter-lg px-gutter-xl py-gutter-lg">
          <div className="flex items-start justify-between gap-gutter-md">
            <div className="flex min-w-0 flex-1 items-center gap-gutter-md">
              <PluginLogo icon={detail.icon ?? installed?.icon} name={detail.name} size="lg" />
              <div className="flex min-w-0 flex-1 flex-col gap-gutter-2xs">
                <div className="flex flex-wrap items-center gap-gutter-xs">
                  <h1 className="font-headline text-headline-lg text-on-surface">{detail.name}</h1>
                  <Tag tone={trustTone(detail.trust_tier)}>
                    {trustLabel(detail.trust_tier, t)}
                  </Tag>
                  <Tag tone={tier === 'kernel' ? 'del' : 'neutral'}>{tierLabel(tier, t)}</Tag>
                </div>
                <div className="flex flex-wrap items-center gap-gutter-xs text-on-surface-variant">
                  <span className="font-code text-code-sm">{detail.id}</span>
                  <span>·</span>
                  <span className="font-code text-code-sm">v{version}</span>
                  {detail.license && (
                    <>
                      <span>·</span>
                      <span className="font-label text-label-sm">{detail.license}</span>
                    </>
                  )}
                </div>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-gutter-xs">
              {installed ? (
                <>
                  <Switch
                    checked={Boolean(installed.enabled)}
                    onChange={onToggleEnabled}
                    label={t('plugins.toggleLabel', { name: detail.name })}
                  />
                  {detail.latest && installed.version !== detail.latest && (
                    <Button variant="primary" onClick={onInstall}>
                      {t('plugins.detail.updateTo', { version: detail.latest })}
                    </Button>
                  )}
                  <Button variant="danger" onClick={onUninstall}>
                    {t('plugins.uninstall')}
                  </Button>
                </>
              ) : (
                <Button variant="primary" size="md" onClick={onInstall}>
                  {t('plugins.install')}
                </Button>
              )}
            </div>
          </div>

          <div
            role="tablist"
            aria-label={t('plugins.details')}
            className="flex items-center gap-gutter-md border-b border-hairline"
          >
            {detailTabs.map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={tab === value}
                onClick={() => onTab(value)}
                className={cx(
                  'border-b-2 pb-gutter-xs font-label text-label-md transition-colors',
                  tab === value
                    ? 'border-primary text-on-surface'
                    : 'border-transparent text-on-surface-variant hover:text-on-surface',
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 items-start gap-gutter-lg lg:grid-cols-[1fr_280px]">
            <div className="flex flex-col gap-gutter-lg">
              {tab === 'overview' && (
                <>
                  <section className="flex flex-col gap-gutter-xs">
                    <h2 className="font-title text-title-md text-on-surface">
                      {t('plugins.detail.about')}
                    </h2>
                    <p className="whitespace-pre-wrap font-body text-body-md text-on-surface">
                      {detail.description || detail.summary || t('plugins.detail.noDescription')}
                    </p>
                  </section>

                  <section className="flex flex-col gap-gutter-sm">
                    <h2 className="font-title text-title-md text-on-surface">
                      {t('plugins.detail.capabilities')}
                    </h2>
                    <div className="flex flex-wrap gap-2">
                      {(detail.capabilities ?? []).map((cap) => (
                        <div
                          key={cap}
                          className="flex items-center gap-2 rounded border border-hairline bg-surface-container-low px-3 py-2"
                        >
                          <Icon
                            name={CAPABILITY_META[cap]?.icon ?? 'extension'}
                            size={16}
                            className="text-on-surface"
                          />
                          <span className="font-label text-label-md text-on-surface">
                            {CAPABILITY_META[cap] ? t(CAPABILITY_META[cap].labelKey) : cap}
                          </span>
                        </div>
                      ))}
                    </div>
                  </section>

                  {installed?.tools && installed.tools.length > 0 && (
                    <section className="flex flex-col gap-gutter-xs">
                      <h2 className="font-title text-title-md text-on-surface">
                        {t('plugins.detail.registeredTools')}
                      </h2>
                      <div className="flex flex-wrap gap-1">
                        {installed.tools.map((toolName) => (
                          <code
                            key={toolName}
                            className="rounded border border-hairline bg-surface-container-low px-2 py-0 font-code text-code-sm text-on-surface"
                          >
                            {toolName}
                          </code>
                        ))}
                      </div>
                    </section>
                  )}

                  {detailProviders.length > 0 && (
                    <section className="flex flex-col gap-gutter-xs">
                      <h2 className="font-title text-title-md text-on-surface">
                        {t('plugins.detail.registeredProviders')}
                      </h2>
                      <div className="divide-y divide-hairline rounded border border-hairline bg-surface-container-lowest">
                        {detailProviders.map((prov, idx) => {
                          const pid = prov.provider_id || prov.protocol_id || `prov-${idx}`;
                          const authSt = prov.provider_id
                            ? installed?.provider_auth_states?.[prov.provider_id]
                            : undefined;
                          return (
                            <div
                              key={pid}
                              className="flex flex-wrap items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm"
                            >
                              <div className="flex min-w-0 flex-col gap-1">
                                <div className="flex flex-wrap items-center gap-gutter-xs">
                                  <span className="font-title text-title-sm text-on-surface">
                                    {prov.label || prov.protocol_label || pid}
                                  </span>
                                  {prov.billing_mode === 'subscription' && (
                                    <Tag tone="running">{t('providers.subscriptionBadge')}</Tag>
                                  )}
                                  {prov.mode === 'custom_transport' && prov.register_wire_format && (
                                    <Tag tone="neutral">{t('plugins.providerWireBadge')}</Tag>
                                  )}
                                  {installed && prov.provider_id && (
                                    <Tag
                                      tone={
                                        authSt?.needs_reauth
                                          ? 'del'
                                          : authSt?.authenticated
                                            ? 'add'
                                            : 'neutral'
                                      }
                                    >
                                      {authSt?.needs_reauth
                                        ? t('providers.oauth.statusNeedsReauth')
                                        : authSt?.authenticated
                                          ? t('providers.oauth.statusAuthorized')
                                          : t('providers.oauth.statusSignedOut')}
                                    </Tag>
                                  )}
                                </div>
                                <span className="font-code text-code-sm text-on-surface-variant">
                                  {prov.provider_id ? `id=${prov.provider_id}` : ''}
                                  {prov.protocol_id
                                    ? ` · protocol_id=${prov.protocol_id}`
                                    : prov.protocol
                                      ? ` · ${prov.protocol}`
                                      : ''}
                                  {prov.auth_modes?.length
                                    ? ` · ${prov.auth_modes.join(', ')}`
                                    : ''}
                                </span>
                              </div>
                              {installed && prov.provider_id && onOpenProviderSettings && (
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => onOpenProviderSettings(prov.provider_id!)}
                                >
                                  {t('plugins.manageProviderModels')}
                                </Button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </section>
                  )}
                </>
              )}

              {tab === 'permissions' && (
                <section className="flex flex-col gap-gutter-xs">
                  <h2 className="font-title text-title-md text-on-surface">
                    {t('plugins.detail.declaredPermissions')}
                  </h2>
                  {permRows.length === 0 ? (
                    <p className="font-body text-body-sm text-on-surface-variant">
                      {t('plugins.detail.noElevatedPermissions')}
                    </p>
                  ) : (
                    <ul className="divide-y divide-hairline rounded border border-hairline bg-surface-container-lowest">
                      {permRows.map((p) => (
                        <li
                          key={p.label}
                          className="flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs"
                        >
                          <Icon
                            name={p.risky ? 'warning' : 'shield'}
                            size={15}
                            className={p.risky ? 'text-diff-del' : 'text-on-surface-variant'}
                          />
                          <span className="font-body text-body-sm text-on-surface">{p.label}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              )}

              {tab === 'configure' && installed && (
                <div className="flex flex-col gap-gutter-md">
                  {detailProviders.some((p) => Boolean(p.provider_id)) && onOpenProviderSettings && (
                    <div className="flex flex-wrap items-center justify-between gap-gutter-sm rounded-lg border border-hairline bg-surface-container-low p-gutter-md">
                      <div className="flex min-w-0 flex-col gap-1">
                        <span className="font-title text-title-sm text-on-surface">
                          {t('plugins.detail.providerAuthCardTitle')}
                        </span>
                        <span className="font-body text-body-sm text-on-surface-variant">
                          {t('plugins.detail.providerAuthCardDesc')}
                        </span>
                      </div>
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => {
                          const firstPid = detailProviders.find((p) => Boolean(p.provider_id))?.provider_id;
                          if (firstPid) onOpenProviderSettings(firstPid);
                        }}
                      >
                        {t('plugins.manageProviderModels')}
                      </Button>
                    </div>
                  )}
                  <PluginConfigurationPanel
                    client={client}
                    plugin={installed}
                    settingsSchema={detail.settings ?? installed.settings_schema}
                    secretsSchema={detail.secrets ?? installed.secrets_schema}
                    settingsUiView={settingsUiView}
                    onSaved={onConfigured}
                  />
                </div>
              )}
            </div>

            <aside className="flex flex-col gap-gutter-md">
              <div className="flex flex-col gap-gutter-sm rounded-md border border-hairline bg-surface-container-low p-gutter-md">
                <h2 className="font-title text-title-sm text-on-surface">
                  {t('plugins.detail.metaTitle')}
                </h2>
                <dl className="flex flex-col gap-gutter-xs">
                  {metaRows.map(([k, v]) => (
                    <div key={k} className="flex items-center justify-between gap-gutter-sm">
                      <dt className="font-body text-body-sm text-on-surface-variant">{k}</dt>
                      <dd className="truncate font-code text-code-sm text-on-surface">{v}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            </aside>
          </div>
        </div>
      </ScrollArea>
    </main>
  );
});
