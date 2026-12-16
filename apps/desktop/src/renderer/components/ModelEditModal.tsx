/**
 * ModelEditModal — per-model settings editor (display name, group, model types,
 * capabilities, input modalities, context/input/output token limits, reasoning
 * effort, streaming toggle, and tiered pricing synced to CostModel overrides).
 */
import { memo, useState } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import { Button, Icon, IconTipButton, Modal } from './ui';
import type { ModelProfileOverride, SyncedCapabilitiesEntry } from './modelProfileStore';
import { ModelCapabilitiesCard } from './modals/ModelCapabilitiesCard';
import { ModelLimitsCard } from './modals/ModelLimitsCard';
import { ModelPricingCard } from './modals/ModelPricingCard';
import { useModelEditState } from './modals/useModelEditState';

export {
  buildBackendPricingEntry,
  defaultModelProfile,
  hasCustomTokenLimits,
  loadLocalHiddenModels,
  loadLocalModelProfiles,
  loadLocalSyncedModels,
  mergeModelProfile,
  modelProfileKey,
  normalizeStringListMap,
  persistLocalHiddenModels,
  persistLocalModelProfiles,
  persistLocalSyncedModels,
  prettyDisplayName,
  resolveModelDisplayName,
  type HiddenModelsMap,
  type ModelProfileOverride,
  type ModelProfilesMap,
  type PricingTier,
  type SyncedCapabilitiesEntry,
  type SyncedCapabilitiesMap,
  type SyncedModelsMap,
} from './modelProfileStore';

/** Modal dialog for editing a single model's capabilities, limits, and pricing. */
export const ModelEditModal = memo(function ModelEditModal({
  open,
  client,
  providerName,
  modelId,
  initialProfile,
  syncedCapabilities,
  onClose,
  onSave,
  onReset,
}: {
  open: boolean;
  client: TobiRpcClient;
  providerName: string;
  modelId: string;
  initialProfile: ModelProfileOverride;
  syncedCapabilities?: SyncedCapabilitiesEntry | null;
  onClose: () => void;
  onSave: (next: ModelProfileOverride, extraOverrideKeyToClear?: string | null) => void;
  onReset: (extraOverrideKeyToClear?: string | null) => void;
}) {
  const { t } = useI18n();
  const [moreOpen, setMoreOpen] = useState(true);
  const [copiedId, setCopiedId] = useState(false);

  const edit = useModelEditState({
    open,
    client,
    providerName,
    modelId,
    initialProfile,
    syncedCapabilities,
    onSave,
  });

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('modelEdit.title')}
      subtitle={modelId}
      icon="tune"
      width="max-w-lg"
      variant="preview"
    >
      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <span className="font-label text-label-md text-on-surface">{t('modelEdit.modelId')}</span>
          <div className="flex items-center gap-1">
            <input
              type="text"
              readOnly
              value={modelId}
              aria-label={t('modelEdit.modelId')}
              className="min-w-0 flex-1 rounded-md border border-hairline bg-surface-container-low px-3 py-2 font-code text-code-sm text-on-surface-variant focus:outline-none"
            />
            <IconTipButton
              icon={copiedId ? 'check' : 'content_copy'}
              label={copiedId ? t('modelEdit.copied') : t('modelEdit.copyId')}
              className="h-9 w-9 border border-hairline"
              onClick={() => {
                void navigator.clipboard?.writeText(modelId);
                setCopiedId(true);
                window.setTimeout(() => setCopiedId(false), 1200);
              }}
            />
          </div>
        </div>

        <div className="flex flex-col gap-1">
          <label htmlFor="me-display-name" className="font-label text-label-md text-on-surface">
            {t('modelEdit.displayName')}
          </label>
          <input
            id="me-display-name"
            type="text"
            value={edit.draft.displayName}
            onChange={(e) => edit.setDraft((p) => ({ ...p, displayName: e.target.value }))}
            className="w-full rounded-md border border-hairline bg-surface-container-lowest px-3 py-2 font-body text-body-md text-on-surface focus:border-primary focus:outline-none"
          />
        </div>

        <div className="flex flex-col gap-1">
          <label htmlFor="me-group-name" className="font-label text-label-md text-on-surface">
            {t('modelEdit.groupName')}
          </label>
          <input
            id="me-group-name"
            type="text"
            value={edit.draft.groupName}
            placeholder={providerName}
            onChange={(e) => edit.setDraft((p) => ({ ...p, groupName: e.target.value }))}
            className="w-full rounded-md border border-hairline bg-surface-container-lowest px-3 py-2 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
          />
        </div>
      </div>

      <button
        type="button"
        onClick={() => setMoreOpen((v) => !v)}
        className="inline-flex items-center gap-1 self-start font-label text-label-md text-on-surface-variant hover:text-on-surface"
      >
        <span>{t('modelEdit.moreSettings')}</span>
        <Icon name={moreOpen ? 'expand_less' : 'expand_more'} size={16} />
      </button>

      {moreOpen && (
        <div className="flex flex-col gap-4">
          <ModelCapabilitiesCard
            draft={edit.draft}
            setDraft={edit.setDraft}
            usingCustomCaps={edit.usingCustomCaps}
            effectiveSyncedCaps={edit.effectiveSyncedCaps}
            effectiveSyncedCapsSource={edit.effectiveSyncedCapsSource}
            syncingPrice={edit.syncingPrice}
            onMarkCustom={() => edit.setCustomCapsMode(true)}
            onUseSyncedCaps={edit.handleUseSyncedCaps}
            onSync={() => void edit.handleSyncPrice()}
          />
          <ModelLimitsCard
            draft={edit.draft}
            setDraft={edit.setDraft}
            usingCustomLimits={edit.usingCustomLimits}
            pricingInfo={edit.pricingInfo}
            syncingPrice={edit.syncingPrice}
            onMarkCustomLimits={() => edit.setCustomLimitsMode(true)}
            onUseSyncedLimits={edit.handleUseSyncedLimits}
            onSync={() => void edit.handleSyncPrice()}
          />
          <ModelPricingCard
            draft={edit.draft}
            setDraft={edit.setDraft}
            usingCustomPricing={edit.usingCustomPricing}
            pricingInfo={edit.pricingInfo}
            syncingPrice={edit.syncingPrice}
            syncNotice={edit.syncNotice}
            onMarkCustomPricing={() => edit.setCustomPricingMode(true)}
            onUseSyncedPrice={edit.handleUseSyncedPrice}
            onSync={() => void edit.handleSyncPrice()}
          />
        </div>
      )}

      <div className="flex items-center justify-between gap-2 border-t border-hairline pt-3">
        <Button
          variant="ghost"
          onClick={() =>
            onReset(
              edit.pricingInfo?.user_override_key ??
                edit.pricingInfo?.user_limits_override_key ??
                null,
            )
          }
        >
          {t('modelEdit.resetDefaults')}
        </Button>
        <div className="flex items-center gap-2">
          <Button variant="secondary" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={edit.handleSave}>
            {t('providers.save')}
          </Button>
        </div>
      </div>
    </Modal>
  );
});
