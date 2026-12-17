/**
 * ProviderModelsSection — searchable, filterable, collapsible model catalog
 * for the active provider with sync, custom-add, default-star, and edit actions.
 */
import { memo, type Dispatch, type SetStateAction } from 'react';
import { useI18n } from '../../i18n';
import {
  mergeModelProfile,
  modelProfileKey,
  type ModelProfilesMap,
  type SyncedCapabilitiesMap,
} from '../ModelEditModal';
import { Button, Icon, IconTipButton, ModelBrandIcon, Tooltip, cx } from '../ui';
import type { ModelGroup, ProviderEntry } from './providerHelpers';

/** Discovered and custom model catalog section inside `ProviderManager`. */
export const ProviderModelsSection = memo(function ProviderModelsSection({
  active,
  totalModelCount,
  searchQuery,
  setSearchQuery,
  searchOpen,
  setSearchOpen,
  filterOpen,
  setFilterOpen,
  familyFilter,
  setFamilyFilter,
  syncingModels,
  addModelOpen,
  setAddModelOpen,
  newModelId,
  setNewModelId,
  families,
  visibleGroups,
  modelsError,
  collapsedFamilies,
  setCollapsedFamilies,
  modelProfiles,
  syncedCaps,
  onOpenDocs,
  onDiscoverModels,
  onAddCustomModel,
  onApplyDefaultModel,
  onEditModel,
  onHideModel,
}: {
  active: ProviderEntry;
  totalModelCount: number;
  searchQuery: string;
  setSearchQuery: (q: string) => void;
  searchOpen: boolean;
  setSearchOpen: Dispatch<SetStateAction<boolean>>;
  filterOpen: boolean;
  setFilterOpen: Dispatch<SetStateAction<boolean>>;
  familyFilter: string | null;
  setFamilyFilter: (f: string | null) => void;
  syncingModels: boolean;
  addModelOpen: boolean;
  setAddModelOpen: Dispatch<SetStateAction<boolean>>;
  newModelId: string;
  setNewModelId: (id: string) => void;
  families: ModelGroup[];
  visibleGroups: ModelGroup[];
  modelsError: Record<string, string>;
  collapsedFamilies: Record<string, boolean>;
  setCollapsedFamilies: Dispatch<SetStateAction<Record<string, boolean>>>;
  modelProfiles: ModelProfilesMap;
  syncedCaps?: SyncedCapabilitiesMap;
  onOpenDocs: () => void;
  onDiscoverModels: () => void;
  onAddCustomModel: () => void;
  onApplyDefaultModel: (modelId: string) => void;
  onEditModel: (modelId: string) => void;
  onHideModel: (modelId: string) => void;
}) {
  const { t } = useI18n();

  return (
                <div className="flex flex-col gap-gutter-xs">
                  <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                    <div className="flex items-center gap-gutter-xs">
                      <span className="font-label text-label-lg text-on-surface">
                        {t('onboarding.step2.models')}
                      </span>
                      {active.billingMode === 'subscription' && (
                        <span className="rounded-full border border-hairline bg-surface-container-low px-2 py-0 font-label text-label-sm text-on-surface-variant">
                          {t('providers.subscriptionQuotaNote')}
                        </span>
                      )}
                      {totalModelCount > 0 && (
                        <span className="rounded-full bg-surface-container px-2 py-0 font-code text-[11px] text-on-surface-variant tabular-nums">
                          {totalModelCount}
                        </span>
                      )}
                      <IconTipButton
                        icon="description"
                        label={t('onboarding.step2.modelDocs')}
                        active={false}
                        onClick={onOpenDocs}
                      />
                      {searchQuery && (
                        <IconTipButton
                          icon="close"
                          label={t('onboarding.step2.clearSearch')}
                          onClick={() => setSearchQuery('')}
                        />
                      )}
                      <IconTipButton
                        icon="search"
                        label={t('onboarding.step2.search')}
                        active={searchOpen}
                        onClick={() => setSearchOpen((v) => !v)}
                      />
                      <IconTipButton
                        icon="filter_alt"
                        label={t('onboarding.step2.filter')}
                        active={filterOpen || Boolean(familyFilter)}
                        onClick={() => setFilterOpen((v) => !v)}
                      />
                    </div>
                    <div className="flex items-center gap-gutter-xs">
                      <Button
                        variant="secondary"
                        icon="sync"
                        disabled={syncingModels}
                        onClick={onDiscoverModels}
                      >
                        {syncingModels
                          ? t('onboarding.step2.syncing')
                          : t('onboarding.step2.syncModels')}
                      </Button>
                      <IconTipButton
                        icon="add"
                        label={t('onboarding.step2.addModel')}
                        active={addModelOpen}
                        onClick={() => setAddModelOpen((v) => !v)}
                        className="border border-hairline"
                      />
                    </div>
                  </div>

                  {addModelOpen && (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        onAddCustomModel();
                      }}
                      className="flex items-center gap-gutter-xs"
                    >
                      <input
                        type="text"
                        autoFocus
                        value={newModelId}
                        onChange={(e) => setNewModelId(e.target.value)}
                        placeholder={t('providers.addModelPlaceholder')}
                        className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs font-code text-code-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                      />
                      <Button type="submit" variant="secondary" disabled={!newModelId.trim()}>
                        {t('onboarding.step4.add')}
                      </Button>
                    </form>
                  )}

                  {searchOpen && (
                    <input
                      type="search"
                      aria-label={t('onboarding.step2.search')}
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder={t('onboarding.step2.searchPlaceholder')}
                      className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                    />
                  )}

                  {filterOpen && families.length > 0 && (
                    <div className="flex flex-wrap items-center gap-gutter-2xs">
                      <button
                        type="button"
                        onClick={() => setFamilyFilter(null)}
                        className={cx(
                          'rounded-full px-gutter-sm py-gutter-2xs font-label text-label-sm',
                          'transition-colors duration-state-change ease-state-change',
                          familyFilter === null
                            ? 'bg-primary text-on-primary'
                            : 'border border-hairline text-on-surface-variant hover:text-on-surface',
                        )}
                      >
                        {t('onboarding.step2.allFamilies')}
                      </button>
                      {families.map((g) => (
                        <button
                          key={g.family}
                          type="button"
                          onClick={() =>
                            setFamilyFilter(familyFilter === g.family ? null : g.family)
                          }
                          className={cx(
                            'rounded-full px-gutter-sm py-gutter-2xs font-code text-code-sm',
                            'transition-colors duration-state-change ease-state-change',
                            familyFilter === g.family
                              ? 'bg-primary text-on-primary'
                              : 'border border-hairline text-on-surface-variant hover:text-on-surface',
                          )}
                        >
                          {g.family}
                        </button>
                      ))}
                    </div>
                  )}

                  {visibleGroups.length === 0 ? (
                    <p className="font-body text-body-sm text-on-surface-variant">
                      {modelsError[active.name]
                        ? t('onboarding.step2.discoveryFailed', {
                            error: modelsError[active.name],
                          })
                        : families.length === 0
                          ? t('onboarding.step2.noModels')
                          : t('onboarding.step2.noMatch')}
                    </p>
                  ) : (
                    visibleGroups.map((group) => {
                      const collapsed = Boolean(collapsedFamilies[group.family]);
                      return (
                        <div
                          key={group.family}
                          className="overflow-hidden rounded border border-hairline"
                        >
                          <button
                            type="button"
                            onClick={() =>
                              setCollapsedFamilies((prev) => ({
                                ...prev,
                                [group.family]: !prev[group.family],
                              }))
                            }
                            className="flex w-full items-center justify-between border-b border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs text-left hover:bg-surface-container"
                          >
                            <span className="flex items-center gap-gutter-2xs">
                              <Icon
                                name={collapsed ? 'chevron_right' : 'expand_more'}
                                size={14}
                                className="text-on-surface-variant"
                              />
                              <span className="font-code text-code-sm text-on-surface-variant">
                                {group.family}
                              </span>
                            </span>
                            <span className="font-code text-[11px] text-on-surface-variant tabular-nums">
                              {group.models.length}
                            </span>
                          </button>
                          {!collapsed && (
                            <div className="divide-y divide-hairline">
                              {group.models.map((m) => {
                                const isDefault = active.defaultModel === m.name;
                                const k = modelProfileKey(active.name, m.name);
                                const profile = mergeModelProfile(
                                  active.name,
                                  m.name,
                                  modelProfiles[k],
                                  syncedCaps?.[k]?.spec,
                                );
                                return (
                                  <div
                                    key={m.name}
                                    className="flex items-center justify-between gap-gutter-sm px-gutter-sm py-1 hover:bg-surface-container"
                                  >
                                    <div className="flex min-w-0 items-center gap-gutter-xs">
                                      <ModelBrandIcon
                                        modelId={m.name}
                                        providerName={active.name}
                                        fallbackIcon={m.icon}
                                        size={16}
                                        className="shrink-0 text-on-surface-variant"
                                      />
                                      <span
                                        title={m.name}
                                        className="truncate font-body text-body-md text-on-surface selectable"
                                      >
                                        {profile.displayName || m.name}
                                      </span>
                                      {isDefault && (
                                        <span className="inline-flex shrink-0 items-center rounded-full border border-hairline bg-surface-container px-gutter-xs font-label text-label-sm text-on-surface">
                                          {t('onboarding.step2.default')}
                                        </span>
                                      )}
                                    </div>
                                    <div className="flex shrink-0 items-center gap-1">
                                      {profile.modalities.vision && (
                                        <Tooltip label={t('modelEdit.modVision')}>
                                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-400">
                                            <Icon name="visibility" size={14} />
                                          </span>
                                        </Tooltip>
                                      )}
                                      {profile.modalities.audio && (
                                        <Tooltip label={t('modelEdit.modAudio')}>
                                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-sky-500/15 text-sky-700 dark:text-sky-400">
                                            <Icon name="hearing" size={14} />
                                          </span>
                                        </Tooltip>
                                      )}
                                      {profile.modalities.video && (
                                        <Tooltip label={t('modelEdit.modVideo')}>
                                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-teal-500/15 text-teal-700 dark:text-teal-400">
                                            <Icon name="videocam" size={14} />
                                          </span>
                                        </Tooltip>
                                      )}
                                      {profile.capabilities.reasoning && (
                                        <Tooltip label={t('modelEdit.capReasoning')}>
                                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-indigo-500/15 text-indigo-700 dark:text-indigo-400">
                                            <Icon name="lightbulb" size={14} />
                                          </span>
                                        </Tooltip>
                                      )}
                                      {profile.capabilities.tools && (
                                        <Tooltip label={t('modelEdit.capTools')}>
                                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-400">
                                            <Icon name="build" size={14} />
                                          </span>
                                        </Tooltip>
                                      )}
                                      <IconTipButton
                                        icon={isDefault ? 'star' : 'star_outline'}
                                        label={
                                          isDefault
                                            ? t('onboarding.step2.defaultModel')
                                            : t('onboarding.step2.setAsDefault')
                                        }
                                        active={isDefault}
                                        onClick={() => onApplyDefaultModel(m.name)}
                                      />
                                      <IconTipButton
                                        icon="settings"
                                        label={t('modelEdit.editAction')}
                                        onClick={() => onEditModel(m.name)}
                                      />
                                      <IconTipButton
                                        icon="remove"
                                        label={t('onboarding.step2.removeModel')}
                                        onClick={() => onHideModel(m.name)}
                                      />
                                    </div>
                                  </div>
                                );
                              })}
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
  );
});
