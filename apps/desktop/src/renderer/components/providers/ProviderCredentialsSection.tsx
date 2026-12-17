/**
 * ProviderCredentialsSection — active provider header, enable switch,
 * wire-format selector, API host, and masked API key save/check controls.
 */
import { memo, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ProviderAuthMode, ProviderProtocolOption } from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { PluginLogo } from '../plugins/PluginLogo';
import {
  ProviderAvatar,
  resolveProviderAvatar,
  resolveProviderDisplayName,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import {
  Button,
  Icon,
  IconTipButton,
  Select,
  Switch,
  Tag,
  Tooltip,
  useDelayedFlag,
} from '../ui';
import { ProviderOAuthSection } from './ProviderOAuthSection';
import {
  FALLBACK_PROTOCOLS,
  type ProviderEntry,
  type WireFormat,
} from './providerHelpers';

/** Credentials and connection check controls for the selected provider. */
export const ProviderCredentialsSection = memo(function ProviderCredentialsSection({
  client,
  active,
  activeKey,
  credentialBackend,
  providerProfiles,
  protocols = FALLBACK_PROTOCOLS,
  saving,
  checking,
  syncingModels,
  statusMsg,
  onOpenApiSettings,
  onSaveProvider,
  onRequestRemove,
  onOpenPluginDetail,
  onPatchProvider,
  onToggleEnabled,
  onApiKeyChange,
  onCheckConnection,
  onAuthUpdated,
}: {
  client: TobiRpcClient;
  active: ProviderEntry;
  activeKey: string;
  credentialBackend?: string | null;
  providerProfiles: ProviderProfilesMap;
  protocols?: ProviderProtocolOption[];
  saving: boolean;
  checking: boolean;
  syncingModels: boolean;
  statusMsg: string | null;
  onOpenApiSettings: () => void;
  onSaveProvider: (makeDefault: boolean) => void;
  onRequestRemove: () => void;
  onOpenPluginDetail?: (pluginId: string) => void;
  onPatchProvider: (patch: Partial<ProviderEntry>) => void;
  onToggleEnabled: (next: boolean) => void;
  onApiKeyChange: (next: string) => void;
  onCheckConnection: () => void;
  onAuthUpdated: (autoDiscover: boolean) => Promise<void>;
}) {
  const { t } = useI18n();
  const showSavingSpinner = useDelayedFlag(saving, 300, 500);
  const showCheckingSpinner = useDelayedFlag(checking, 300, 500);
  const isPluginProvider = active.source === 'plugin';
  const authModes = active.authModes ?? ['api_key'];
  const [selectedAuthMode, setSelectedAuthMode] = useState<ProviderAuthMode>(
    authModes[0] ?? 'oauth_pkce',
  );

  useEffect(() => {
    setSelectedAuthMode(active.authModes?.[0] ?? (isPluginProvider ? 'oauth_pkce' : 'api_key'));
  }, [active.authModes, active.name, isPluginProvider]);

  const protocolOptions = (() => {
    const base = protocols.length > 0 ? [...protocols] : [...FALLBACK_PROTOCOLS];
    if (!base.some((p) => p.id === active.wire)) {
      base.push({
        id: active.wire,
        label: active.wire,
        source: 'plugin',
      });
    }
    return base.map((p) => ({
      value: p.id,
      label:
        p.source === 'plugin'
          ? `${p.label || p.id} · ${t('providers.pluginSourceBadge')}`
          : p.label && p.label !== p.id
            ? `${p.id} (${p.label})`
            : p.id,
    }));
  })();

  const credBadge = (() => {
    if (!credentialBackend) return null;
    if (credentialBackend === 'windows_dpapi') {
      return { label: t('workbench.credBackendDpapi' as MsgKey), tone: 'add' as const };
    }
    if (credentialBackend === 'macos_keychain') {
      return { label: t('workbench.credBackendKeychain' as MsgKey), tone: 'add' as const };
    }
    if (credentialBackend === 'linux_secret_service') {
      return { label: t('workbench.credBackendSecretService' as MsgKey), tone: 'add' as const };
    }
    if (credentialBackend === 'file_0600') {
      return { label: t('workbench.credBackendFile0600' as MsgKey), tone: 'neutral' as const };
    }
    return { label: credentialBackend, tone: 'neutral' as const };
  })();

  const displayName = resolveProviderDisplayName(active.name, active.label, providerProfiles);
  const pluginLabel = active.pluginName || active.pluginId || '';
  const pluginMatchesTitle =
    pluginLabel.trim().toLowerCase() === displayName.trim().toLowerCase();
  const hasMetaBadges = Boolean(
    active.isDefault || active.billingMode === 'subscription' || (isPluginProvider && active.pluginId),
  );

  return (
    <>
                <div className="flex flex-col gap-gutter-xs">
                  <div className="flex items-center justify-between gap-gutter-sm">
                    <div className="flex min-w-0 items-center gap-gutter-xs">
                      <span className="shrink-0">
                        {active.pluginIcon ? (
                          <PluginLogo
                            icon={active.pluginIcon}
                            name={displayName}
                            size="sm"
                          />
                        ) : (
                          <ProviderAvatar
                            name={active.name}
                            displayName={displayName}
                            fallbackIcon={active.icon}
                            avatar={resolveProviderAvatar(active.name, providerProfiles)}
                            size={24}
                            active
                          />
                        )}
                      </span>
                      <h2
                        className="min-w-0 truncate font-headline text-headline-md text-on-surface"
                        title={displayName}
                      >
                        {displayName}
                      </h2>
                    </div>
                    <div className="flex shrink-0 items-center gap-gutter-xs">
                      {!active.isDefault && (
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={saving}
                          onClick={() => onSaveProvider(true)}
                        >
                          {t('providers.setDefault')}
                        </Button>
                      )}
                      <IconTipButton
                        icon="tune"
                        label={t('onboarding.step2.apiSettings')}
                        size={16}
                        onClick={onOpenApiSettings}
                        className="h-8 w-8"
                      />
                      {!isPluginProvider && (
                        <IconTipButton
                          icon="delete"
                          tone="danger"
                          label={t('providers.remove')}
                          onClick={onRequestRemove}
                          className="h-8 w-8"
                        />
                      )}
                      <Switch
                        checked={active.enabled}
                        onChange={onToggleEnabled}
                        label={t('onboarding.step2.enable', { name: active.label })}
                      />
                    </div>
                  </div>
                  {hasMetaBadges && (
                    <div className="flex flex-wrap items-center gap-gutter-xs">
                      {active.isDefault && <Tag tone="add">{t('onboarding.step2.default')}</Tag>}
                      {active.billingMode === 'subscription' && (
                        <Tag tone="running">{t('providers.subscriptionBadge')}</Tag>
                      )}
                      {isPluginProvider && active.pluginId && (
                        <button
                          type="button"
                          onClick={() => onOpenPluginDetail?.(active.pluginId!)}
                          className="inline-flex items-center gap-1 rounded border border-hairline bg-surface-container-low px-2 py-0 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                        >
                          <Icon name="extension" size={11} />
                          <span>
                            {pluginMatchesTitle
                              ? t('providers.managePlugin')
                              : t('providers.managedByPluginTag', { plugin: pluginLabel })}
                          </span>
                        </button>
                      )}
                    </div>
                  )}
                </div>

                {active.missingProtocolPlugin && (
                  <div className="flex flex-wrap items-center justify-between gap-gutter-xs rounded border border-hairline bg-diff-del-bg px-gutter-sm py-gutter-xs">
                    <div className="flex min-w-0 items-center gap-gutter-xs">
                      <Icon name="warning" size={16} className="shrink-0 text-diff-del" />
                      <span className="font-body text-body-sm text-diff-del">
                        {t('providers.missingProtocolPlugin', { protocol: active.wire })}
                      </span>
                    </div>
                  </div>
                )}

                {!isPluginProvider && (
                  <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-[200px_1fr]">
                    <div className="flex flex-col gap-gutter-2xs">
                      <label
                        htmlFor="pm-wire-select"
                        className="font-label text-label-md text-on-surface"
                      >
                        {t('onboarding.step2.wireFormat')}
                      </label>
                      <Select<WireFormat>
                        id="pm-wire-select"
                        label={t('onboarding.step2.wireFormat')}
                        value={active.wire}
                        onChange={(wire) => onPatchProvider({ wire })}
                        align="left"
                        buttonClassName="w-full max-w-none font-code text-code-sm"
                        options={protocolOptions}
                      />
                    </div>

                    <div className="flex flex-col gap-gutter-2xs">
                      <label
                        htmlFor="pm-api-host-input"
                        className="font-label text-label-md text-on-surface"
                      >
                        {t('onboarding.step2.apiHostLabel')}
                      </label>
                      <input
                        id="pm-api-host-input"
                        type="url"
                        value={active.host}
                        onChange={(e) => onPatchProvider({ host: e.target.value })}
                        placeholder={t('onboarding.step2.hostPlaceholder')}
                        className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                      />
                    </div>
                  </div>
                )}

                {isPluginProvider && (
                  <ProviderOAuthSection
                    client={client}
                    active={active}
                    selectedMode={selectedAuthMode}
                    onSelectMode={setSelectedAuthMode}
                    credentialBackend={credentialBackend}
                    checking={checking}
                    syncingModels={syncingModels}
                    onCheckConnection={onCheckConnection}
                    onAuthUpdated={onAuthUpdated}
                  />
                )}

                {(!isPluginProvider || selectedAuthMode === 'api_key') && (
                <div className="flex flex-col gap-gutter-2xs">
                  <label
                    htmlFor="pm-api-key-input"
                    className="font-label text-label-md text-on-surface"
                  >
                    {t('onboarding.step2.apiKey')}
                  </label>
                  <div className="flex items-center gap-gutter-xs">
                    <input
                      id="pm-api-key-input"
                      type="password"
                      value={activeKey}
                      onChange={(e) => onApiKeyChange(e.target.value)}
                      placeholder={active.keyMasked || 'sk-…'}
                      className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                    />
                    <Tooltip label={saving ? t('onboarding.step2.saving') : t('providers.save')}>
                      <button
                        type="button"
                        aria-label={saving ? t('onboarding.step2.saving') : t('providers.save')}
                        aria-busy={saving || undefined}
                        onClick={() => {
                          if (!saving) onSaveProvider(false);
                        }}
                        className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-primary text-on-primary transition-colors hover:bg-on-secondary-container"
                      >
                        <Icon
                          name={showSavingSpinner ? 'progress_activity' : 'save'}
                          size={18}
                          spin={showSavingSpinner}
                        />
                      </button>
                    </Tooltip>
                    <Tooltip
                      label={checking ? t('onboarding.step2.checking') : t('onboarding.step2.check')}
                    >
                      <button
                        type="button"
                        aria-label={
                          checking ? t('onboarding.step2.checking') : t('onboarding.step2.check')
                        }
                        aria-busy={checking || undefined}
                        disabled={syncingModels}
                        onClick={() => {
                          if (!checking) onCheckConnection();
                        }}
                        className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-hairline bg-surface-container-low text-on-surface transition-colors hover:bg-surface-container disabled:opacity-50"
                      >
                        <Icon
                          name={showCheckingSpinner ? 'progress_activity' : 'network_check'}
                          size={18}
                          spin={showCheckingSpinner}
                        />
                      </button>
                    </Tooltip>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-body text-body-sm text-on-surface-variant">
                      {credBadge && credBadge.tone === 'add'
                        ? active.hasKey
                          ? t('onboarding.step2.storedKeyOs', {
                              masked: active.keyMasked ?? '••••',
                              backend: credBadge.label,
                            })
                          : t('onboarding.step2.noKeyStoredOs', {
                              backend: credBadge.label,
                            })
                        : active.hasKey
                          ? t('onboarding.step2.storedKey', { masked: active.keyMasked ?? '••••' })
                          : t('onboarding.step2.noKeyStored')}
                    </span>
                    {credBadge && (
                      <Tag tone={credBadge.tone}>
                        <Icon name="verified_user" size={11} />
                        <span>{credBadge.label}</span>
                      </Tag>
                    )}
                  </div>
                  {statusMsg && (
                    <span className="font-body text-body-sm text-on-surface">{statusMsg}</span>
                  )}
                </div>
                )}
                {isPluginProvider && selectedAuthMode !== 'api_key' && statusMsg && (
                  <span className="font-body text-body-sm text-on-surface">{statusMsg}</span>
                )}

    </>
  );
});
