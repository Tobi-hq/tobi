/**
 * ComposerModelPopover — split provider/model selector portal popover with
 * live filtering, custom model entry, and reasoning effort controls.
 */
import { memo, type CSSProperties, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import type { Effort, ProviderSummary } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  ProviderAvatar,
  resolveProviderAvatar,
  resolveProviderDisplayName,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import { Icon, ModelBrandIcon, ScrollArea, Segmented, cx } from '../ui';
import type { PopoverPos } from './ComposerAddCtxPopover';

export interface ProviderModelItem {
  modelId: string;
  displayName: string;
  isDefault: boolean;
}

/** Render the Composer model & provider picker trigger and portal popover. */
export const ComposerModelPopover = memo(function ComposerModelPopover({
  modelTriggerRef,
  modelPopoverRef,
  modelOpen,
  modelPopoverStyle,
  activeModelId,
  activeProviderName,
  activeModelLabel,
  sortedProviders,
  activePanelProv,
  providerProfiles,
  modelsByProvider,
  panelModels,
  filteredPanelModels,
  provider,
  reasoningEffort = 'default',
  onSelectReasoningEffort,
  customModel,
  setCustomModel,
  modelQuery,
  setModelQuery,
  onToggleOpen,
  onClosePopover,
  onSelectPanelProvider,
  onSelectModel,
}: {
  modelTriggerRef: RefObject<HTMLDivElement>;
  modelPopoverRef: RefObject<HTMLDivElement>;
  modelOpen: boolean;
  modelPopoverStyle: PopoverPos | null;
  activeModelId: string;
  activeProviderName: string;
  activeModelLabel: string;
  sortedProviders: ProviderSummary[];
  activePanelProv: ProviderSummary | null;
  providerProfiles: ProviderProfilesMap;
  modelsByProvider: Map<string, ProviderModelItem[]>;
  panelModels: ProviderModelItem[];
  filteredPanelModels: ProviderModelItem[];
  provider?: string | null;
  reasoningEffort?: Effort | 'default';
  onSelectReasoningEffort?: (next: Effort | 'default') => void;
  customModel: string;
  setCustomModel: (v: string) => void;
  modelQuery: string;
  setModelQuery: (q: string) => void;
  onToggleOpen: () => void;
  onClosePopover: () => void;
  onSelectPanelProvider: (name: string) => void;
  onSelectModel?: (provider: string | undefined, model: string) => void;
}) {
  const { t } = useI18n();
  const effortOptions: { value: Effort | 'default'; label: string }[] = [
    { value: 'default', label: t('composer.effortDefault') },
    { value: 'low', label: t('composer.effortLow') },
    { value: 'medium', label: t('composer.effortMedium') },
    { value: 'high', label: t('composer.effortHigh') },
    { value: 'max', label: t('composer.effortMax') },
  ];
  const activeEffortLabel =
    reasoningEffort !== 'default'
      ? effortOptions.find((o) => o.value === reasoningEffort)?.label
      : undefined;

  return (
            <div ref={modelTriggerRef} className="relative min-w-0 max-w-[280px]">
              <button
                type="button"
                aria-expanded={modelOpen}
                aria-haspopup="dialog"
                title={
                  activeModelId
                    ? activeProviderName ? `${activeProviderName} · ${activeModelId}` : activeModelId
                    : undefined
                }
                onClick={onToggleOpen}
                className="inline-flex h-8 max-w-full min-w-0 items-center gap-2 rounded-md px-2 text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container hover:text-on-surface"
              >
                <ModelBrandIcon
                  modelId={activeModelId}
                  providerName={activeProviderName}
                  fallbackIcon="auto_awesome"
                  size={16}
                />
                <span className="truncate font-label text-label-md text-on-surface">
                  {activeModelLabel}
                </span>
                {activeEffortLabel && (
                  <span className="shrink-0 rounded-sm bg-surface-container px-1 py-0 font-label text-[10px] leading-4 text-on-surface-variant">
                    {activeEffortLabel}
                  </span>
                )}
                <Icon name="keyboard_arrow_down" size={14} className="shrink-0" />
              </button>

              {modelOpen &&
                modelPopoverStyle &&
                typeof document !== 'undefined' &&
                createPortal(
                  <div
                    ref={modelPopoverRef}
                    role="dialog"
                    aria-label="Select model"
                    style={{
                      position: 'fixed',
                      left: modelPopoverStyle.left,
                      top: modelPopoverStyle.top,
                      bottom: modelPopoverStyle.bottom,
                      width: modelPopoverStyle.width,
                      height: sortedProviders.length > 0 ? modelPopoverStyle.maxHeight : undefined,
                      maxHeight: modelPopoverStyle.maxHeight,
                      '--tobi-origin':
                        modelPopoverStyle.bottom !== undefined ? 'bottom left' : 'top left',
                      '--tobi-enter-y':
                        modelPopoverStyle.bottom !== undefined ? '6px' : '-6px',
                    } as CSSProperties}
                    className="tobi-popover-in app-no-drag z-[90] flex flex-col overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest shadow-popover"
                  >
                    <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-container-low/50 px-3 py-2">
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {t('composer.modelAndProvider')}
                      </span>
                      {activePanelProv && (
                        <span className="font-code text-code-sm text-on-surface-variant">
                          {resolveProviderDisplayName(
                            activePanelProv.name,
                            activePanelProv.name,
                            providerProfiles,
                          )}{' '}
                          · {activePanelProv.protocol}
                        </span>
                      )}
                    </div>

                    {sortedProviders.length === 0 ? (
                      <div className="flex flex-col gap-2 p-3">
                        <span className="font-body text-body-sm text-on-surface-variant">
                          {t('composer.noProvidersHint')}
                        </span>
                        {onSelectModel && (
                          <div className="flex items-center gap-2 border-t border-hairline pt-2">
                            <input
                              type="text"
                              value={customModel}
                              onChange={(e) => setCustomModel(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter' && customModel.trim()) {
                                  onSelectModel(provider ?? undefined, customModel.trim());
                                  setCustomModel('');
                                  onClosePopover();
                                }
                              }}
                              placeholder={t('composer.customModelPlaceholder')}
                              className="flex-1 rounded border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                            />
                            <button
                              type="button"
                              disabled={!customModel.trim()}
                              onClick={() => {
                                onSelectModel(provider ?? undefined, customModel.trim());
                                setCustomModel('');
                                onClosePopover();
                              }}
                              className="rounded bg-primary px-2 py-1 font-label text-label-sm text-on-primary disabled:opacity-40"
                            >
                              {t('composer.use')}
                            </button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="grid min-h-0 flex-1 grid-cols-[164px_1fr]">
                        {/* Left column: Providers */}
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
                                    displayName={resolveProviderDisplayName(
                                      p.name,
                                      p.name,
                                      providerProfiles,
                                    )}
                                    avatar={resolveProviderAvatar(p.name, providerProfiles)}
                                    size={16}
                                    active={isPanelActive}
                                  />
                                  <span className="truncate font-label text-label-md">
                                    {resolveProviderDisplayName(
                                      p.name,
                                      p.name,
                                      providerProfiles,
                                    )}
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

                        {/* Right column: Models for selected provider */}
                        <div className="flex min-w-0 flex-col overflow-hidden">
                          {panelModels.length > 5 && (
                            <div className="shrink-0 border-b border-hairline p-1">
                              <input
                                type="search"
                                value={modelQuery}
                                onChange={(e) => setModelQuery(e.target.value)}
                                placeholder={t('onboarding.step2.searchPlaceholder')}
                                className="w-full rounded border border-hairline bg-surface-container-low px-2 py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                              />
                            </div>
                          )}

                          <ScrollArea
                            axis="y"
                            variant="menu"
                            viewportRole="listbox"
                            viewportAriaLabel={t('composer.modelsLabel')}
                            className="flex min-h-0 flex-1 flex-col"
                            viewportClassName="flex flex-1 flex-col gap-1 p-1"
                          >
                            {filteredPanelModels.length > 0 ? (
                              filteredPanelModels.map((m) => {
                                const isSelected =
                                  Boolean(activePanelProv) &&
                                  activePanelProv?.name === activeProviderName &&
                                  m.modelId === activeModelId;
                                return (
                                  <button
                                    key={`${activePanelProv?.name ?? ''}::${m.modelId}`}
                                    type="button"
                                    role="option"
                                    aria-selected={isSelected}
                                    onClick={() => {
                                      if (!activePanelProv) return;
                                      onSelectModel?.(activePanelProv.name, m.modelId);
                                      setModelQuery('');
                                      onClosePopover();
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
                                    {isSelected && (
                                      <Icon
                                        name="check"
                                        size={15}
                                        className="shrink-0 text-on-surface"
                                      />
                                    )}
                                  </button>
                                );
                              })
                            ) : (
                              <span className="px-2 py-3 font-body text-body-sm text-on-surface-variant">
                                {panelModels.length === 0
                                  ? t('composer.noModelsForProvider')
                                  : t('onboarding.step2.noMatch')}
                              </span>
                            )}
                          </ScrollArea>

                          {onSelectModel && activePanelProv && (
                            <div className="flex shrink-0 items-center gap-2 border-t border-hairline p-1">
                              <input
                                type="text"
                                value={customModel}
                                onChange={(e) => setCustomModel(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter' && customModel.trim()) {
                                    onSelectModel(activePanelProv.name, customModel.trim());
                                    setCustomModel('');
                                    onClosePopover();
                                  }
                                }}
                                placeholder={t('composer.customModelPlaceholder')}
                                className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                              />
                              <button
                                type="button"
                                disabled={!customModel.trim()}
                                onClick={() => {
                                  onSelectModel(activePanelProv.name, customModel.trim());
                                  setCustomModel('');
                                  onClosePopover();
                                }}
                                className="shrink-0 rounded bg-primary px-2 py-1 font-label text-label-sm text-on-primary disabled:opacity-40"
                              >
                                {t('composer.use')}
                              </button>
                            </div>
                          )}
                        </div>
                      </div>
                    )}

                    {onSelectReasoningEffort && (
                      <div className="flex shrink-0 items-center justify-between gap-2 border-t border-hairline bg-surface-container-low/50 px-3 py-2">
                        <span className="shrink-0 font-label text-label-sm text-on-surface-variant">
                          {t('composer.reasoningEffort')}
                        </span>
                        <Segmented
                          size="sm"
                          label={t('composer.reasoningEffort')}
                          options={effortOptions}
                          value={reasoningEffort}
                          onChange={onSelectReasoningEffort}
                        />
                      </div>
                    )}
                  </div>,
                  document.body,
                )}
            </div>

  );
});
