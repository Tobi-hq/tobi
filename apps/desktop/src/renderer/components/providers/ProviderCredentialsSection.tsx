/**
 * ProviderCredentialsSection — active provider header, enable switch,
 * wire-format selector, API host, and masked API key save/check controls.
 */
import { memo } from 'react';
import { useI18n, type MsgKey } from '../../i18n';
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
import {
  WIRE_FORMATS,
  type ProviderEntry,
  type WireFormat,
} from './providerHelpers';

/** Credentials and connection check controls for the selected provider. */
export const ProviderCredentialsSection = memo(function ProviderCredentialsSection({
  active,
  activeKey,
  credentialBackend,
  providerProfiles,
  saving,
  checking,
  syncingModels,
  statusMsg,
  onOpenApiSettings,
  onSaveProvider,
  onRequestRemove,
  onPatchProvider,
  onToggleEnabled,
  onApiKeyChange,
  onCheckConnection,
}: {
  active: ProviderEntry;
  activeKey: string;
  credentialBackend?: string | null;
  providerProfiles: ProviderProfilesMap;
  saving: boolean;
  checking: boolean;
  syncingModels: boolean;
  statusMsg: string | null;
  onOpenApiSettings: () => void;
  onSaveProvider: (makeDefault: boolean) => void;
  onRequestRemove: () => void;
  onPatchProvider: (patch: Partial<ProviderEntry>) => void;
  onToggleEnabled: (next: boolean) => void;
  onApiKeyChange: (next: string) => void;
  onCheckConnection: () => void;
}) {
  const { t } = useI18n();
  const showSavingSpinner = useDelayedFlag(saving, 300, 500);
  const showCheckingSpinner = useDelayedFlag(checking, 300, 500);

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

  return (
    <>
                <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                  <div className="flex items-center gap-gutter-xs">
                    <ProviderAvatar
                      name={active.name}
                      displayName={resolveProviderDisplayName(
                        active.name,
                        active.label,
                        providerProfiles,
                      )}
                      fallbackIcon={active.icon}
                      avatar={resolveProviderAvatar(active.name, providerProfiles)}
                      size={24}
                      active
                    />
                    <h2 className="font-headline text-headline-md text-on-surface">
                      {resolveProviderDisplayName(active.name, active.label, providerProfiles)}
                    </h2>
                    {active.isDefault && <Tag tone="add">{t('onboarding.step2.default')}</Tag>}
                    <IconTipButton
                      icon="tune"
                      label={t('onboarding.step2.apiSettings')}
                      size={16}
                      onClick={onOpenApiSettings}
                    />
                  </div>
                  <div className="flex shrink-0 items-center gap-gutter-xs">
                    {!active.isDefault && (
                      <Button
                        variant="secondary"
                        loading={saving}
                        onClick={() => onSaveProvider(true)}
                      >
                        {t('providers.setDefault')}
                      </Button>
                    )}
                    <IconTipButton
                      icon="delete"
                      tone="danger"
                      label={t('providers.remove')}
                      onClick={onRequestRemove}
                      className="h-8 w-8"
                    />
                    <Switch
                      checked={active.enabled}
                      onChange={onToggleEnabled}
                      label={t('onboarding.step2.enable', { name: active.label })}
                    />
                  </div>
                </div>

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
                      options={WIRE_FORMATS.map((w) => ({ value: w, label: w }))}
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

    </>
  );
});
