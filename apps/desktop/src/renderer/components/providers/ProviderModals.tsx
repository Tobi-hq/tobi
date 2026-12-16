/**
 * ProviderModals — composes `ProviderApiSettingsModal`, `ProviderDocsModal`,
 * `ModelEditModal`, and the provider removal `ConfirmDialog`.
 */
import type { RefObject } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import type { ProviderAvatarSpec, ProviderProfilesMap } from '../ProviderAvatar';
import {
  ModelEditModal,
  mergeModelProfile,
  modelProfileKey,
  type ModelProfileOverride,
  type ModelProfilesMap,
  type SyncedCapabilitiesMap,
} from '../ModelEditModal';
import { ConfirmDialog } from '../ui';
import { ProviderApiSettingsModal } from './ProviderApiSettingsModal';
import { ProviderDocsModal } from './ProviderDocsModal';
import type { ModelGroup, ProviderEntry } from './providerHelpers';

/** Orchestrates all secondary dialogs triggered from `ProviderManager`. */
export function ProviderModals({
  client,
  active,
  apiSettingsOpen,
  setApiSettingsOpen,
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
  docsOpen,
  setDocsOpen,
  families,
  editingModelId,
  setEditingModelId,
  modelProfiles,
  syncedCaps,
  onSaveModelProfile,
  onResetModelProfile,
  pendingRemove,
  setPendingRemove,
  saving,
  onConfirmRemove,
}: {
  client: TobiRpcClient;
  active: ProviderEntry | null;
  apiSettingsOpen: boolean;
  setApiSettingsOpen: (v: boolean) => void;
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
  docsOpen: boolean;
  setDocsOpen: (v: boolean) => void;
  families: ModelGroup[];
  editingModelId: string | null;
  setEditingModelId: (v: string | null) => void;
  modelProfiles: ModelProfilesMap;
  syncedCaps?: SyncedCapabilitiesMap;
  onSaveModelProfile: (
    providerName: string,
    modelId: string,
    nextProfile: ModelProfileOverride,
    clearKey?: string | null,
  ) => void;
  onResetModelProfile: (
    providerName: string,
    modelId: string,
    clearKey?: string | null,
  ) => void;
  pendingRemove: ProviderEntry | null;
  setPendingRemove: (v: ProviderEntry | null) => void;
  saving: boolean;
  onConfirmRemove: () => void;
}) {
  const { t } = useI18n();

  const editingKey = active && editingModelId ? modelProfileKey(active.name, editingModelId) : null;
  const editingSyncedCap = editingKey ? (syncedCaps?.[editingKey] ?? null) : null;

  const removeDescription = pendingRemove
    ? !pendingRemove.custom
      ? pendingRemove.configured || pendingRemove.hasKey
        ? t('providers.removePresetConfiguredConfirm', { name: pendingRemove.label })
        : t('providers.removePresetConfirm', { name: pendingRemove.label })
      : t('providers.removeConfirm', { name: pendingRemove.label })
    : '';

  return (
    <>
      {active && (
        <ProviderApiSettingsModal
          client={client}
          active={active}
          open={apiSettingsOpen}
          onClose={() => setApiSettingsOpen(false)}
          draftDisplayName={draftDisplayName}
          setDraftDisplayName={setDraftDisplayName}
          draftAvatar={draftAvatar}
          setDraftAvatar={setDraftAvatar}
          builtinAvatarOpen={builtinAvatarOpen}
          setBuiltinAvatarOpen={setBuiltinAvatarOpen}
          avatarUploadError={avatarUploadError}
          setAvatarUploadError={setAvatarUploadError}
          avatarFileInputRef={avatarFileInputRef}
          cacheTokenThreshold={cacheTokenThreshold}
          setCacheTokenThreshold={setCacheTokenThreshold}
          cacheTtl={cacheTtl}
          setCacheTtl={setCacheTtl}
          cacheLastN={cacheLastN}
          setCacheLastN={setCacheLastN}
          cacheSystem={cacheSystem}
          setCacheSystem={setCacheSystem}
          savingApiSettings={savingApiSettings}
          setSavingApiSettings={setSavingApiSettings}
          providerProfiles={providerProfiles}
          setProviderProfiles={setProviderProfiles}
          onProvidersChanged={onProvidersChanged}
        />
      )}

      {active && (
        <ProviderDocsModal
          active={active}
          open={docsOpen}
          onClose={() => setDocsOpen(false)}
          families={families}
        />
      )}

      {active && editingModelId && editingKey && (
        <ModelEditModal
          open={true}
          client={client}
          providerName={active.name}
          modelId={editingModelId}
          initialProfile={mergeModelProfile(
            active.name,
            editingModelId,
            modelProfiles[editingKey],
            editingSyncedCap?.spec,
          )}
          syncedCapabilities={editingSyncedCap}
          onClose={() => setEditingModelId(null)}
          onSave={(nextProfile, clearKey) =>
            onSaveModelProfile(active.name, editingModelId, nextProfile, clearKey)
          }
          onReset={(clearKey) => onResetModelProfile(active.name, editingModelId, clearKey)}
        />
      )}

      <ConfirmDialog
        open={pendingRemove !== null}
        title={t('providers.removeTitle')}
        description={removeDescription}
        confirmLabel={t('providers.remove')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={saving}
        onCancel={() => {
          if (!saving) setPendingRemove(null);
        }}
        onConfirm={onConfirmRemove}
      />
    </>
  );
}
