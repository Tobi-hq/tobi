/**
 * ModelSelectorSearchResults — cross-provider grouped search results list
 * rendered inside `ModelSelectorPopover` when a search query is active.
 */
import type { ProviderSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  ProviderAvatar,
  resolveProviderAvatar,
  resolveProviderDisplayName,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import { Icon, ModelBrandIcon, ScrollArea, cx, resolveDomGroupLabelAtRatio } from '../ui';

/** Option entry rendered inside `ModelSelectorPopover`. */
export interface SelectorModelOption {
  modelId: string;
  displayName: string;
  isDefault: boolean;
}

/** Grouped cross-provider search results listbox. */
export function ModelSelectorSearchResults({
  groups,
  selectedProvider,
  selectedModel,
  providerProfiles,
  onSelectModel,
}: {
  groups: { provider: ProviderSummary; models: SelectorModelOption[] }[];
  selectedProvider: string;
  selectedModel: string;
  providerProfiles: ProviderProfilesMap;
  onSelectModel: (providerName: string, modelId: string) => void;
}) {
  const { t } = useI18n();

  return (
    <ScrollArea
      axis="y"
      variant="menu"
      viewportRole="listbox"
      viewportAriaLabel={t('composer.modelsLabel')}
      getGroupLabelAtRatio={resolveDomGroupLabelAtRatio}
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="flex min-h-0 flex-1 flex-col gap-2 p-2"
    >
      {groups.length === 0 ? (
        <span className="px-2 py-3 font-body text-body-sm text-on-surface-variant">
          {t('onboarding.step2.noMatch')}
        </span>
      ) : (
        groups.map(({ provider: prov, models }) => (
          <div
            key={prov.name}
            data-scroll-group={resolveProviderDisplayName(prov.name, prov.name, providerProfiles)}
            className="flex flex-col gap-1"
          >
            <div className="flex items-center gap-1 px-2 py-0 font-label text-label-sm text-on-surface-variant">
              <ProviderAvatar
                name={prov.name}
                displayName={resolveProviderDisplayName(prov.name, prov.name, providerProfiles)}
                avatar={resolveProviderAvatar(prov.name, providerProfiles)}
                size={14}
              />
              <span>{resolveProviderDisplayName(prov.name, prov.name, providerProfiles)}</span>
              <span className="font-code text-[10px] opacity-75">· {prov.protocol}</span>
            </div>
            {models.map((m) => {
              const isSelected = selectedProvider === prov.name && selectedModel === m.modelId;
              return (
                <button
                  key={`${prov.name}::${m.modelId}`}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => onSelectModel(prov.name, m.modelId)}
                  className={cx(
                    'flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left transition-colors',
                    isSelected
                      ? 'bg-surface-container text-on-surface'
                      : 'hover:bg-surface-container/70',
                  )}
                >
                  <span className="flex min-w-0 flex-1 items-center gap-2">
                    <ModelBrandIcon
                      modelId={m.modelId}
                      providerName={prov.name}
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
            })}
          </div>
        ))
      )}
    </ScrollArea>
  );
}
