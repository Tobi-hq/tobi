/**
 * AddProviderForm — inline form to register a custom OpenAI/Anthropic/Gemini
 * provider or restore a previously hidden built-in preset.
 */
import { memo } from 'react';
import type { ProviderPreset, ProviderProtocolOption } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, IconTipButton, Select } from '../ui';
import { FALLBACK_PROTOCOLS, type WireFormat } from './providerHelpers';

/** Inline form for creating a custom provider or restoring hidden presets. */
export const AddProviderForm = memo(function AddProviderForm({
  newName,
  onNewNameChange,
  newWire,
  onNewWireChange,
  newHost,
  onNewHostChange,
  newKey,
  onNewKeyChange,
  addError,
  savingProvider,
  hiddenPresetsList,
  protocols = FALLBACK_PROTOCOLS,
  onCancel,
  onSubmit,
  onRestorePreset,
}: {
  newName: string;
  onNewNameChange: (next: string) => void;
  newWire: WireFormat;
  onNewWireChange: (next: WireFormat) => void;
  newHost: string;
  onNewHostChange: (next: string) => void;
  newKey: string;
  onNewKeyChange: (next: string) => void;
  addError: string | null;
  savingProvider: boolean;
  hiddenPresetsList: ProviderPreset[];
  protocols?: ProviderProtocolOption[];
  onCancel: () => void;
  onSubmit: () => void;
  onRestorePreset: (preset: ProviderPreset) => void;
}) {
  const { t } = useI18n();
  const wireOptions = (protocols.length > 0 ? protocols : FALLBACK_PROTOCOLS).map((p) => ({
    value: p.id,
    label:
      p.source === 'plugin'
        ? `${p.label || p.id} · ${t('providers.pluginSourceBadge')}`
        : p.label && p.label !== p.id
          ? `${p.id} (${p.label})`
          : p.id,
  }));
  const selectedProto = protocols.find((p) => p.id === newWire);

  return (
    <>
      <div className="flex items-center justify-between">
        <h2 className="font-headline text-headline-md text-on-surface">
          {t('onboarding.step2.newProvider')}
        </h2>
        <IconTipButton
          icon="close"
          label={t('onboarding.step2.cancelAdding')}
          onClick={onCancel}
        />
      </div>

      <div className="flex flex-col gap-gutter-2xs">
        <label
          htmlFor="pm-new-provider-name"
          className="font-label text-label-md text-on-surface"
        >
          {t('onboarding.step2.name')}
        </label>
        <input
          id="pm-new-provider-name"
          type="text"
          value={newName}
          onChange={(e) => onNewNameChange(e.target.value)}
          placeholder={t('onboarding.step2.namePlaceholder')}
          className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-body text-body-md text-on-surface focus:border-primary focus:outline-none"
        />
      </div>

      <div className="flex flex-col gap-gutter-2xs">
        <label
          htmlFor="pm-new-provider-wire"
          className="font-label text-label-md text-on-surface"
        >
          {t('onboarding.step2.wireFormat')}
        </label>
        <Select<WireFormat>
          id="pm-new-provider-wire"
          label={t('onboarding.step2.wireFormat')}
          value={newWire}
          onChange={(nextWire) => {
            onNewWireChange(nextWire);
            const nextMeta = protocols.find((p) => p.id === nextWire);
            if (!newHost.trim() && nextMeta?.default_api_base) {
              onNewHostChange(nextMeta.default_api_base);
            }
          }}
          align="left"
          buttonClassName="w-full max-w-none font-code text-code-sm"
          options={wireOptions}
        />
      </div>

      <div className="flex flex-col gap-gutter-2xs">
        <label
          htmlFor="pm-new-provider-host"
          className="font-label text-label-md text-on-surface"
        >
          {t('onboarding.step2.apiHost')}
        </label>
        <input
          id="pm-new-provider-host"
          type="url"
          value={newHost}
          onChange={(e) => onNewHostChange(e.target.value)}
          placeholder={selectedProto?.default_api_base || 'https://api.example.com/v1'}
          className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
        />
      </div>

      <div className="flex flex-col gap-gutter-2xs">
        <label
          htmlFor="pm-new-provider-key"
          className="font-label text-label-md text-on-surface"
        >
          {t('onboarding.step2.apiKey')}
        </label>
        <input
          id="pm-new-provider-key"
          type="password"
          value={newKey}
          onChange={(e) => onNewKeyChange(e.target.value)}
          placeholder="sk-…"
          className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
        />
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('onboarding.step2.apiKeyHint')}
        </span>
      </div>

      {addError && <span className="font-body text-body-sm text-error">{addError}</span>}

      <div className="flex items-center justify-end gap-gutter-xs">
        <Button variant="secondary" size="md" onClick={onCancel}>
          {t('onboarding.step2.cancel')}
        </Button>
        <Button
          variant="primary"
          size="md"
          disabled={savingProvider}
          onClick={onSubmit}
        >
          {savingProvider ? t('onboarding.step2.adding') : t('onboarding.step2.add')}
        </Button>
      </div>

      {hiddenPresetsList.length > 0 && (
        <div className="mt-gutter-sm flex flex-col gap-gutter-xs border-t border-hairline pt-gutter-md">
          <span className="font-label text-label-md text-on-surface-variant">
            {t('providers.restorePresets')}
          </span>
          <div className="flex flex-wrap gap-gutter-xs">
            {hiddenPresetsList.map((preset) => (
              <button
                key={preset.name}
                type="button"
                onClick={() => onRestorePreset(preset)}
                className="inline-flex items-center gap-1 rounded-full border border-hairline bg-surface-container-low px-3 py-1 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container"
              >
                <Icon name="add" size={14} />
                <span>{preset.label}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
});
