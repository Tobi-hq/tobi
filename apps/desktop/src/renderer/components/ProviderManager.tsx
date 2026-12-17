/**
 * ProviderManager — shared two-pane model provider & model discovery manager
 * used identically by Onboarding Step 2 and Settings › Models.
 *
 * Pure JSON-RPC client: fetches presets + configured providers via
 * `provider.list`, persists changes via `provider.set` / `provider.remove`,
 * discovers live models via `provider.models`, and saves prompt-cache settings
 * via `config.set`.
 */
import { memo } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import { ScrollArea, cx } from './ui';
import { AddProviderForm } from './providers/AddProviderForm';
import { ProviderCredentialsSection } from './providers/ProviderCredentialsSection';
import { ProviderModals } from './providers/ProviderModals';
import { ProviderModelsSection } from './providers/ProviderModelsSection';
import { ProviderRail } from './providers/ProviderRail';
import { useProviderActions } from './providers/useProviderActions';
import { useProviderManagerState } from './providers/useProviderManagerState';

export type { WireFormat } from './providers/providerHelpers';

/** Two-pane provider configuration, live model discovery, and model profile editor. */
export const ProviderManager = memo(function ProviderManager({
  client,
  onProvidersChanged,
  onOpenProviderPlugins,
  onOpenPluginDetail,
  initialProviderName = null,
  heightClass = 'md:h-[620px]',
  refreshToken = 0,
}: {
  client: TobiRpcClient;
  onProvidersChanged?: () => void;
  onOpenProviderPlugins?: () => void;
  onOpenPluginDetail?: (pluginId: string) => void;
  initialProviderName?: string | null;
  heightClass?: string;
  refreshToken?: number;
}) {
  const { t } = useI18n();
  const state = useProviderManagerState(client, refreshToken, initialProviderName);
  const actions = useProviderActions(client, state, onProvidersChanged);

  return (
    <>
      <section
        className={cx(
          'flex w-full flex-col overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest',
          heightClass,
        )}
      >
        <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[224px_1fr]">
          <ProviderRail
            providersError={state.providersError}
            visibleProviders={state.visibleProviders}
            adding={state.adding}
            activeName={state.active?.name ?? null}
            providerProfiles={state.providerProfiles}
            onSelectProvider={(name) => {
              state.setAdding(false);
              state.setSelectedName(name);
              state.setStatusMsg(null);
              state.setSearchQuery('');
              state.setFamilyFilter(null);
            }}
            onRequestRemove={state.setPendingRemove}
            onStartAdd={() => {
              state.setAdding(true);
              state.setAddError(null);
            }}
            onOpenPluginDetail={onOpenPluginDetail}
            onOpenProviderPlugins={onOpenProviderPlugins}
          />

          <ScrollArea
            axis="y"
            noEndClearance
            className="flex min-h-0 flex-1 flex-col"
            viewportClassName="flex min-h-0 flex-1 flex-col gap-gutter-md p-gutter-lg"
          >
            {state.adding ? (
              <AddProviderForm
                newName={state.newName}
                onNewNameChange={state.setNewName}
                newWire={state.newWire}
                onNewWireChange={state.setNewWire}
                newHost={state.newHost}
                onNewHostChange={state.setNewHost}
                newKey={state.newKey}
                onNewKeyChange={state.setNewKey}
                addError={state.addError}
                savingProvider={state.savingProvider}
                hiddenPresetsList={state.hiddenPresetsList}
                protocols={state.protocols}
                onCancel={() => state.setAdding(false)}
                onSubmit={() => void actions.submitNewProvider()}
                onRestorePreset={(preset) => void actions.restorePreset(preset)}
              />
            ) : !state.active ? (
              <div className="flex flex-col gap-gutter-xs">
                <p className="font-body text-body-sm text-on-surface-variant">
                  {state.providersError
                    ? t('onboarding.step2.listFailed', { error: state.providersError })
                    : state.providers.length === 0
                      ? t('onboarding.step2.loadingProviders')
                      : t('onboarding.step2.noProviders')}
                </p>
                {state.statusMsg && (
                  <p className="font-body text-body-sm text-on-surface">{state.statusMsg}</p>
                )}
              </div>
            ) : (
              <>
                <ProviderCredentialsSection
                  client={client}
                  active={state.active}
                  activeKey={state.activeKey}
                  credentialBackend={state.credentialBackend}
                  providerProfiles={state.providerProfiles}
                  protocols={state.protocols}
                  saving={state.saving}
                  checking={state.checking}
                  syncingModels={state.syncingModels}
                  statusMsg={state.statusMsg}
                  onOpenApiSettings={state.openActiveApiSettings}
                  onSaveProvider={(makeDefault) => void actions.saveProvider(makeDefault)}
                  onRequestRemove={() => state.setPendingRemove(state.active)}
                  onOpenPluginDetail={onOpenPluginDetail}
                  onPatchProvider={(patch) => state.patchProvider(state.active!.name, patch)}
                  onToggleEnabled={(next) => void actions.toggleProviderEnabled(next)}
                  onApiKeyChange={(val) =>
                    state.setApiKeys((prev) => ({ ...prev, [state.active!.name]: val }))
                  }
                  onCheckConnection={() => void actions.checkConnection()}
                  onAuthUpdated={async (autoDiscover) => {
                    const target = state.active;
                    await state.loadProviders(target?.name);
                    if (autoDiscover && target && target.supportsModelDiscovery !== false) {
                      await actions.discoverModels(target, false);
                    }
                    onProvidersChanged?.();
                  }}
                />

                <ProviderModelsSection
                  active={state.active}
                  totalModelCount={state.totalModelCount}
                  searchQuery={state.searchQuery}
                  setSearchQuery={state.setSearchQuery}
                  searchOpen={state.searchOpen}
                  setSearchOpen={state.setSearchOpen}
                  filterOpen={state.filterOpen}
                  setFilterOpen={state.setFilterOpen}
                  familyFilter={state.familyFilter}
                  setFamilyFilter={state.setFamilyFilter}
                  syncingModels={state.syncingModels}
                  addModelOpen={state.addModelOpen}
                  setAddModelOpen={state.setAddModelOpen}
                  newModelId={state.newModelId}
                  setNewModelId={state.setNewModelId}
                  families={state.families}
                  visibleGroups={state.visibleGroups}
                  modelsError={state.modelsError}
                  collapsedFamilies={state.collapsedFamilies}
                  setCollapsedFamilies={state.setCollapsedFamilies}
                  modelProfiles={state.modelProfiles}
                  syncedCaps={state.syncedCaps}
                  onOpenDocs={() => state.setDocsOpen(true)}
                  onDiscoverModels={() => void actions.discoverModels(state.active!, true)}
                  onAddCustomModel={actions.addCustomModel}
                  onApplyDefaultModel={(id) => void actions.applyDefaultModel(id)}
                  onEditModel={state.setEditingModelId}
                  onHideModel={(id) => actions.hideModel(state.active!.name, id)}
                />
              </>
            )}
          </ScrollArea>
        </div>
      </section>

      <ProviderModals
        client={client}
        active={state.active}
        apiSettingsOpen={state.apiSettingsOpen}
        setApiSettingsOpen={state.setApiSettingsOpen}
        draftDisplayName={state.draftDisplayName}
        setDraftDisplayName={state.setDraftDisplayName}
        draftAvatar={state.draftAvatar}
        setDraftAvatar={state.setDraftAvatar}
        builtinAvatarOpen={state.builtinAvatarOpen}
        setBuiltinAvatarOpen={state.setBuiltinAvatarOpen}
        avatarUploadError={state.avatarUploadError}
        setAvatarUploadError={state.setAvatarUploadError}
        avatarFileInputRef={state.avatarFileInputRef}
        cacheTokenThreshold={state.cacheTokenThreshold}
        setCacheTokenThreshold={state.setCacheTokenThreshold}
        cacheTtl={state.cacheTtl}
        setCacheTtl={state.setCacheTtl}
        cacheLastN={state.cacheLastN}
        setCacheLastN={state.setCacheLastN}
        cacheSystem={state.cacheSystem}
        setCacheSystem={state.setCacheSystem}
        savingApiSettings={state.savingApiSettings}
        setSavingApiSettings={state.setSavingApiSettings}
        providerProfiles={state.providerProfiles}
        setProviderProfiles={state.setProviderProfiles}
        onProvidersChanged={onProvidersChanged}
        docsOpen={state.docsOpen}
        setDocsOpen={state.setDocsOpen}
        families={state.families}
        editingModelId={state.editingModelId}
        setEditingModelId={state.setEditingModelId}
        modelProfiles={state.modelProfiles}
        syncedCaps={state.syncedCaps}
        onSaveModelProfile={(pn, mid, prof, ck) => void actions.saveModelProfile(pn, mid, prof, ck)}
        onResetModelProfile={(pn, mid, ck) => void actions.resetModelProfile(pn, mid, ck)}
        pendingRemove={state.pendingRemove}
        setPendingRemove={state.setPendingRemove}
        saving={state.saving}
        onConfirmRemove={() => void actions.confirmRemoveProvider()}
      />
    </>
  );
});
