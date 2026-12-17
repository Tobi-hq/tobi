/**
 * ProviderApiSettingsModal — modal dialog for customizing a provider's avatar,
 * display name, and prompt-caching thresholds (`cache_token_threshold`,
 * `cache_ttl_minutes`, `cache_last_n_messages`, `cache_system_messages`).
 */
import type { RefObject } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import {
  AVATAR_BG_COLORS,
  BUILTIN_AVATAR_ICONS,
  ProviderAvatar,
  imageFileToAvatarDataUrl,
  persistLocalProviderProfiles,
  resolveProviderDisplayName,
  type ProviderAvatarSpec,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import { Button, Checkbox, Icon, Modal, Segmented, cx } from '../ui';
import { slug, type ProviderEntry } from './providerHelpers';

export interface ProviderApiSettingsModalProps {
  client: TobiRpcClient;
  active: ProviderEntry;
  open: boolean;
  onClose: () => void;
  draftDisplayName: string;
  setDraftDisplayName: (v: string) => void;
  draftAvatar: ProviderAvatarSpec | null;
  setDraftAvatar: (v: ProviderAvatarSpec | null) => void;
  builtinAvatarOpen: boolean;
  setBuiltinAvatarOpen: (v: boolean | ((prev: boolean) => boolean)) => void;
  avatarUploadError: string | null;
  setAvatarUploadError: (v: string | null) => void;
  avatarFileInputRef: RefObject<HTMLInputElement>;
  cacheTokenThreshold: number;
  setCacheTokenThreshold: (v: number) => void;
  cacheTtl: string;
  setCacheTtl: (v: string) => void;
  cacheLastN: number;
  setCacheLastN: (v: number) => void;
  cacheSystem: boolean;
  setCacheSystem: (v: boolean) => void;
  savingApiSettings: boolean;
  setSavingApiSettings: (v: boolean) => void;
  providerProfiles: ProviderProfilesMap;
  setProviderProfiles: (v: ProviderProfilesMap) => void;
  onProvidersChanged?: () => void;
}

/** Modal editor for provider appearance and prompt-cache configuration. */
export function ProviderApiSettingsModal({
  client,
  active,
  open,
  onClose,
  draftDisplayName,
  setDraftDisplayName,
  draftAvatar,
  setDraftAvatar,
  builtinAvatarOpen,
  setBuiltinAvatarOpen,
  avatarUploadError,
  setAvatarUploadError,
  avatarFileInputRef,
  cacheTokenThreshold,
  setCacheTokenThreshold,
  cacheTtl,
  setCacheTtl,
  cacheLastN,
  setCacheLastN,
  cacheSystem,
  setCacheSystem,
  savingApiSettings,
  setSavingApiSettings,
  providerProfiles,
  setProviderProfiles,
  onProvidersChanged,
}: ProviderApiSettingsModalProps) {
  const { t } = useI18n();

  const handleSave = async () => {
    setSavingApiSettings(true);
    const id = slug(active.name);
    const cleanDisplay = draftDisplayName.trim();
    const nextProfiles: ProviderProfilesMap = { ...providerProfiles };
    if (cleanDisplay === active.label && !draftAvatar) {
      delete nextProfiles[active.name];
    } else {
      nextProfiles[active.name] = {
        ...(cleanDisplay && cleanDisplay !== active.label ? { displayName: cleanDisplay } : {}),
        ...(draftAvatar ? { avatar: draftAvatar } : {}),
      };
    }
    setProviderProfiles(nextProfiles);
    persistLocalProviderProfiles(nextProfiles);
    try {
      await client.call('config.set', {
        key: 'provider_profiles_json',
        value: JSON.stringify(nextProfiles),
        scope: 'user',
      });
      await client.call('config.set', {
        key: `providers.${id}.cache_token_threshold`,
        value: cacheTokenThreshold,
        scope: 'user',
      });
      await client.call('config.set', {
        key: `providers.${id}.cache_ttl_minutes`,
        value: Number(cacheTtl),
        scope: 'user',
      });
      await client.call('config.set', {
        key: `providers.${id}.cache_last_n_messages`,
        value: cacheLastN,
        scope: 'user',
      });
      await client.call('config.set', {
        key: `providers.${id}.cache_system_messages`,
        value: cacheSystem,
        scope: 'user',
      });
    } catch {
      /* ignore non-fatal config errors */
    }
    onProvidersChanged?.();
    setSavingApiSettings(false);
    onClose();
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('onboarding.apiSettings.title')}
      subtitle={resolveProviderDisplayName(active.name, active.label, providerProfiles)}
      icon="tune"
      width="max-w-md"
      variant="preview"
    >
      <div className="flex flex-col items-center gap-3 pb-1">
        <ProviderAvatar
          name={active.name}
          displayName={draftDisplayName.trim() || active.label}
          fallbackIcon={active.icon}
          avatar={draftAvatar}
          size={64}
          active
        />
        <input
          ref={avatarFileInputRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (!file) return;
            setAvatarUploadError(null);
            void imageFileToAvatarDataUrl(file)
              .then((dataUrl) => {
                setDraftAvatar({ kind: 'image', dataUrl });
                setBuiltinAvatarOpen(false);
              })
              .catch(() => {
                setAvatarUploadError(t('onboarding.apiSettings.avatarUploadError'));
              });
          }}
        />
        <div className="flex flex-wrap items-center justify-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            icon="add_photo_alternate"
            onClick={() => avatarFileInputRef.current?.click()}
          >
            {t('onboarding.apiSettings.uploadAvatar')}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            icon="face"
            onClick={() => setBuiltinAvatarOpen((v) => !v)}
          >
            {t('onboarding.apiSettings.builtinAvatar')}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            icon="refresh"
            disabled={!draftAvatar}
            onClick={() => {
              setDraftAvatar(null);
              setBuiltinAvatarOpen(false);
            }}
          >
            {t('onboarding.apiSettings.resetAvatar')}
          </Button>
        </div>
        {avatarUploadError && (
          <p className="font-body text-body-sm text-error">{avatarUploadError}</p>
        )}

        {builtinAvatarOpen && (
          <div className="flex w-full flex-col gap-2 rounded-lg border border-hairline bg-surface-container-low/60 p-1">
            <div className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('onboarding.apiSettings.avatarColors')}
              </span>
              <div className="flex flex-wrap gap-2">
                {AVATAR_BG_COLORS.map((bg) => {
                  const selected = draftAvatar?.kind === 'letter' && draftAvatar.bg === bg;
                  return (
                    <button
                      key={bg}
                      type="button"
                      onClick={() => setDraftAvatar({ kind: 'letter', bg })}
                      className={cx(
                        'rounded-full p-0 transition-transform hover:scale-105',
                        selected &&
                          'ring-2 ring-primary ring-offset-2 ring-offset-surface-container-lowest',
                      )}
                    >
                      <ProviderAvatar
                        name={active.name}
                        displayName={draftDisplayName.trim() || active.label}
                        avatar={{ kind: 'letter', bg }}
                        size={28}
                      />
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('onboarding.apiSettings.avatarIcons')}
              </span>
              <div className="flex flex-wrap gap-1">
                {BUILTIN_AVATAR_ICONS.map((iconName) => {
                  const selected = draftAvatar?.kind === 'icon' && draftAvatar.icon === iconName;
                  return (
                    <button
                      key={iconName}
                      type="button"
                      onClick={() => setDraftAvatar({ kind: 'icon', icon: iconName })}
                      className={cx(
                        'inline-flex h-8 w-8 items-center justify-center rounded-full border transition-colors',
                        selected
                          ? 'border-primary bg-primary text-on-primary'
                          : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                      )}
                    >
                      <Icon name={iconName} size={16} />
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="flex flex-col gap-1">
        <label htmlFor="pm-provider-display-name" className="font-label text-label-md text-on-surface">
          {t('onboarding.apiSettings.providerName')} <span className="text-error">*</span>
        </label>
        <input
          id="pm-provider-display-name"
          type="text"
          value={draftDisplayName}
          onChange={(e) => setDraftDisplayName(e.target.value)}
          placeholder={t('onboarding.apiSettings.providerNamePlaceholder')}
          className="h-9 w-full rounded-md border border-hairline bg-surface-container-lowest px-3 font-body text-body-md text-on-surface focus:border-primary focus:outline-none"
        />
      </div>

      {active.source === 'plugin' && (
        <div className="flex flex-col gap-1 rounded-lg border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('providers.pluginTransportSummary')}
          </span>
          <div className="flex flex-wrap items-center justify-between gap-2 font-code text-code-sm text-on-surface">
            <span>{active.mode || 'native_adapter'}</span>
            <span>{active.wire}</span>
          </div>
          {active.host && (
            <span className="truncate font-code text-code-sm text-on-surface-variant">
              {active.host}
            </span>
          )}
        </div>
      )}

      <div className="border-t border-hairline pt-3">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('onboarding.apiSettings.cacheSection')}
        </span>
      </div>

      <div className="flex items-center justify-between gap-gutter-md">
        <label htmlFor="pm-cache-token-threshold" className="font-body text-body-md text-on-surface">
          {t('onboarding.apiSettings.cacheThreshold')}
        </label>
        <input
          id="pm-cache-token-threshold"
          type="number"
          min={0}
          value={cacheTokenThreshold}
          onChange={(e) => setCacheTokenThreshold(Number(e.target.value) || 0)}
          className="h-9 w-36 rounded border border-hairline bg-surface-container-low px-gutter-sm text-right font-body text-body-md tabular-nums text-on-surface focus:border-primary focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
        />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-gutter-md">
        <span className="font-body text-body-md text-on-surface">
          {t('onboarding.apiSettings.cacheTtl')}
        </span>
        <Segmented<'0' | '5' | '15' | '60'>
          label={t('onboarding.apiSettings.cacheTtl')}
          value={
            cacheTtl === '0' || cacheTtl === '5' || cacheTtl === '15' || cacheTtl === '60'
              ? cacheTtl
              : '5'
          }
          onChange={setCacheTtl}
          options={[
            { value: '0', label: t('onboarding.apiSettings.ttlOff') },
            { value: '5', label: t('onboarding.apiSettings.ttl5m') },
            { value: '15', label: t('onboarding.apiSettings.ttl15m') },
            { value: '60', label: t('onboarding.apiSettings.ttl1h') },
          ]}
        />
      </div>

      <div className="flex items-center justify-between gap-gutter-md">
        <label htmlFor="pm-cache-last-n" className="font-body text-body-md text-on-surface">
          {t('onboarding.apiSettings.cacheLastN')}
        </label>
        <input
          id="pm-cache-last-n"
          type="number"
          min={0}
          value={cacheLastN}
          onChange={(e) => setCacheLastN(Number(e.target.value) || 0)}
          className="h-9 w-36 rounded border border-hairline bg-surface-container-low px-gutter-sm text-right font-body text-body-md tabular-nums text-on-surface focus:border-primary focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
        />
      </div>

      <div className="py-1">
        <Checkbox
          checked={cacheSystem}
          onChange={setCacheSystem}
          label={t('onboarding.apiSettings.cacheSystem')}
        />
      </div>

      <div className="flex items-center justify-end gap-gutter-xs border-t border-hairline pt-gutter-xs">
        <Button variant="secondary" size="md" onClick={onClose}>
          {t('onboarding.step2.cancel')}
        </Button>
        <Button
          variant="primary"
          size="md"
          disabled={savingApiSettings || !draftDisplayName.trim()}
          onClick={() => void handleSave()}
        >
          {savingApiSettings ? t('onboarding.apiSettings.saving') : t('onboarding.apiSettings.save')}
        </Button>
      </div>
    </Modal>
  );
}
