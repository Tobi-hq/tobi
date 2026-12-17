/**
 * ModelSelectorTwoColumn — two-column provider rail + model list + custom model
 * input rendered inside `ModelSelectorPopover` when browsing without a query.
 */
import type { ProviderSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  ProviderAvatar,
  resolveProviderAvatar,
  resolveProviderDisplayName,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import { Icon, ModelBrandIcon, ScrollArea, cx } from '../ui';
import type { SelectorModelOption } from './ModelSelectorSearchResults';

/** Two-column provider rail and per-provider model list. */
export function ModelSelectorTwoColumn({
  sortedProviders,
  activePanelProv,
  modelsByProvider,
  panelModels,
  selectedProvider,
  selectedModel,
  providerProfiles,
  customModel,
  onCustomModelChange,
  onSelectPanelProvider,
  onSelectModel,
}: {
  sortedProviders: ProviderSummary[];
  activePanelProv: ProviderSummary | null;
  modelsByProvider: Map<string, SelectorModelOption[]>;
  panelModels: SelectorModelOption[];
  selectedProvider: string;
  selectedModel: string;
  providerProfiles: ProviderProfilesMap;
  customModel: string;
  onCustomModelChange: (next: string) => void;
  onSelectPanelProvider: (name: string) => void;
  onSelectModel: (providerName: string, modelId: string) => void;
}) {
  const { t } = useI18n();

  return (
    <div className="grid min-h-0 flex-1 grid-cols-[164px_1fr]">
      <ScrollArea
        axis="y"
        variant="menu"
        viewportRole="listbox"
        viewportAriaLabel={t('composer.providersLabel')}
        className="flex min-h-0 flex-col border-r border-hairline bg-surface-container-low/30"
        viewportClassName="flex flex-1 flex-col gap-1 p-1"
      >
        {sortedProviders.map((p) => {
          const isPanelActive = activePanelProv?.name === p.name;
          const provModels = modelsByProvider.get(p.name) ?? [];
          return (
            <button
              key={p.name}
              type="button"
              role="option"
              aria-selected={isPanelActive}
              onClick={() => onSelectPanelProvider(p.name)}
              className={cx(
                'flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left transition-colors duration-state-change ease-state-change',
                isPanelActive
                  ? 'bg-surface-container text-on-surface'
                  : 'text-on-surface-variant hover:bg-surface-container/60 hover:text-on-surface',
              )}
            >
              <span className="flex min-w-0 items-center gap-2">
                <ProviderAvatar
                  name={p.name}
                  displayName={resolveProviderDisplayName(p.name, p.name, providerProfiles)}
                  avatar={resolveProviderAvatar(p.name, providerProfiles)}
                  size={16}
                  active={isPanelActive}
                />
                <span className="truncate font-label text-label-md">
                  {resolveProviderDisplayName(p.name, p.name, providerProfiles)}
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-1">
                {provModels.length > 0 && (
                  <span className="font-code text-[11px] text-on-surface-variant tabular-nums">
                    {provModels.length}
                  </span>
                )}
                {p.is_default && (
                  <span
                    className="h-1.5 w-1.5 rounded-full bg-diff-add"
                    title={t('onboarding.step2.default')}
                  />
                )}
              </span>
            </button>
          );
        })}
      </ScrollArea>

      <div className="flex min-h-0 flex-col overflow-hidden">
        <ScrollArea
          axis="y"
          variant="menu"
          viewportRole="listbox"
          viewportAriaLabel={t('composer.modelsLabel')}
          className="flex min-h-0 flex-1 flex-col"
          viewportClassName="flex flex-1 flex-col gap-1 p-1"
        >
          {panelModels.length > 0 ? (
            panelModels.map((m) => {
              const isSelected =
                Boolean(activePanelProv) &&
                (selectedProvider ? activePanelProv?.name === selectedProvider : true) &&
                m.modelId === selectedModel;
              return (
                <button
                  key={`${activePanelProv?.name ?? ''}::${m.modelId}`}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => {
                    if (activePanelProv) onSelectModel(activePanelProv.name, m.modelId);
                  }}
                  className={cx(
                    'flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left transition-colors duration-state-change ease-state-change',
                    isSelected
                      ? 'bg-surface-container text-on-surface'
                      : 'hover:bg-surface-container/70',
                  )}
                >
                  <span className="flex min-w-0 flex-1 items-center gap-2">
                    <ModelBrandIcon
                      modelId={m.modelId}
                      providerName={activePanelProv?.name}
                      fallbackIcon="deployed_code"
                      size={16}
                      className="shrink-0 text-on-surface-variant"
                    />
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="truncate font-label text-label-md text-on-surface">
                          {m.displayName}
                        </span>
                        {m.isDefault && (
                          <span className="shrink-0 rounded-sm bg-surface-container-high px-1 py-0 font-label text-[10px] leading-4 text-on-surface-variant">
                            {t('onboarding.step2.default')}
                          </span>
                        )}
                      </span>
                      <span className="truncate font-code text-[11px] leading-4 text-on-surface-variant">
                        {m.modelId}
                      </span>
                    </span>
                  </span>
                  {isSelected && <Icon name="check" size={15} className="shrink-0 text-on-surface" />}
                </button>
              );
            })
          ) : (
            <span className="px-2 py-3 font-body text-body-sm text-on-surface-variant">
              {t('composer.noModelsForProvider')}
            </span>
          )}
        </ScrollArea>

        {activePanelProv && (
          <div className="flex shrink-0 items-center gap-1 border-t border-hairline p-1">
            <input
              type="text"
              value={customModel}
              onChange={(e) => onCustomModelChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && customModel.trim()) {
                  onSelectModel(activePanelProv.name, customModel.trim());
                }
              }}
              placeholder={t('composer.customModelPlaceholder')}
              className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
            />
            <button
              type="button"
              disabled={!customModel.trim()}
              onClick={() => onSelectModel(activePanelProv.name, customModel.trim())}
              className="shrink-0 rounded bg-primary px-2 py-1 font-label text-label-sm text-on-primary disabled:opacity-40"
            >
              {t('composer.use')}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
