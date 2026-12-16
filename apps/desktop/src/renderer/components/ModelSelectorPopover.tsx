/**
 * ModelSelectorPopover — live provider + model picker rendered via
 * `createPortal(..., document.body)` with z-[90] so it sits cleanly above
 * Modals without scroll-container clipping.
 */
import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import { resolveModelDisplayName } from './ModelEditModal';
import { resolveProviderDisplayName } from './ProviderAvatar';
import { ActionSpinIcon, Icon, Tooltip, cx } from './ui';
import { ModelSelectorSearchResults } from './providers/ModelSelectorSearchResults';
import { ModelSelectorTrigger } from './providers/ModelSelectorTrigger';
import { ModelSelectorTwoColumn } from './providers/ModelSelectorTwoColumn';
import { useModelSelectorData } from './providers/useModelSelectorData';

interface Props {
  client: TobiRpcClient;
  provider: string;
  model: string;
  onChange: (next: { provider: string; model: string }) => void;
  allowDefault?: boolean;
  ariaLabel?: string;
  align?: 'left' | 'right';
  variant?: 'field' | 'pill';
  showClearButton?: boolean;
  defaultLabel?: string;
  defaultHint?: string;
  refreshToken?: number;
}

/** Portal-backed provider and model selector popover. */
export const ModelSelectorPopover = memo(function ModelSelectorPopover({
  client,
  provider,
  model,
  onChange,
  allowDefault = true,
  ariaLabel,
  align = 'left',
  variant = 'field',
  showClearButton = true,
  defaultLabel,
  defaultHint,
  refreshToken = 0,
}: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [panelProvider, setPanelProvider] = useState('');
  const [modelQuery, setModelQuery] = useState('');
  const [customModel, setCustomModel] = useState('');
  const triggerRef = useRef<HTMLDivElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const [popoverStyle, setPopoverStyle] = useState<{
    left: number;
    top?: number;
    bottom?: number;
    width: number;
    maxHeight: number;
  } | null>(null);

  const data = useModelSelectorData({ client, open, refreshToken, panelProvider, modelQuery });

  useLayoutEffect(() => {
    if (!open) {
      setPopoverStyle(null);
      return undefined;
    }
    const updatePosition = () => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const width = Math.min(500, Math.max(300, window.innerWidth - 24));
      const desiredLeft = align === 'right' ? rect.right - width : rect.left;
      const left = Math.min(Math.max(12, desiredLeft), Math.max(12, window.innerWidth - width - 12));
      const availBelow = Math.max(180, window.innerHeight - 12 - (rect.bottom + 6));
      const availAbove = Math.max(180, rect.top - 6 - 48);
      const place = availBelow >= 280 || availBelow >= availAbove ? 'bottom' : 'top';
      const maxHeight = Math.min(380, place === 'bottom' ? availBelow : availAbove);
      setPopoverStyle({
        left,
        width,
        maxHeight,
        ...(place === 'bottom'
          ? { top: rect.bottom + 6 }
          : { bottom: Math.max(12, window.innerHeight - rect.top + 6) }),
      });
    };
    updatePosition();
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && popoverRef.current?.contains(e.target)) return;
      updatePosition();
    };
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [open, align]);

  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || popoverRef.current?.contains(target)) return;
      setOpen(false);
      setModelQuery('');
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      e.preventDefault();
      setOpen(false);
      setModelQuery('');
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  const resolvedDisplay = useMemo(() => {
    if (!model.trim()) return '';
    return provider
      ? resolveModelDisplayName(provider, model, data.modelProfiles)
      : resolveModelDisplayName(null, model, data.modelProfiles);
  }, [data.modelProfiles, model, provider]);

  const activeLabel = useMemo(() => {
    if (!model.trim()) return defaultLabel ?? t('automations.modal.modelUseDefault');
    return provider ? `${provider} · ${resolvedDisplay}` : resolvedDisplay;
  }, [defaultLabel, model, provider, resolvedDisplay, t]);

  const selectModel = (nextProvider: string, nextModel: string) => {
    onChange({ provider: nextProvider, model: nextModel });
    setModelQuery('');
    setCustomModel('');
    setOpen(false);
  };

  return (
    <div ref={triggerRef} className="relative flex items-center gap-1">
      <ModelSelectorTrigger
        provider={provider}
        model={model}
        resolvedDisplay={resolvedDisplay}
        activeLabel={activeLabel}
        providerCount={data.sortedProviders.length}
        providerProfiles={data.providerProfiles}
        open={open}
        variant={variant}
        allowDefault={allowDefault}
        showClearButton={showClearButton}
        ariaLabel={ariaLabel}
        defaultLabel={defaultLabel}
        onToggle={() => {
          const next = !open;
          if (next) {
            setPanelProvider(provider || data.sortedProviders[0]?.name || '');
            setModelQuery('');
            setCustomModel('');
          }
          setOpen(next);
        }}
        onClear={() => onChange({ provider: '', model: '' })}
      />

      {open &&
        popoverStyle &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={popoverRef}
            role="dialog"
            aria-label={t('composer.modelAndProvider')}
            style={{
              position: 'fixed',
              left: popoverStyle.left,
              top: popoverStyle.top,
              bottom: popoverStyle.bottom,
              width: popoverStyle.width,
              height: data.sortedProviders.length > 0 ? popoverStyle.maxHeight : undefined,
              maxHeight: popoverStyle.maxHeight,
              '--tobi-origin': popoverStyle.bottom !== undefined ? 'bottom left' : 'top left',
              '--tobi-enter-y': popoverStyle.bottom !== undefined ? '6px' : '-6px',
            } as CSSProperties}
            className="tobi-popover-in app-no-drag z-[90] flex flex-col overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest shadow-popover"
          >
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-container-low/50 px-3 py-2">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('composer.modelAndProvider')}
              </span>
              <div className="flex items-center gap-2">
                {data.activePanelProv && (
                  <span className="font-code text-code-sm text-on-surface-variant">
                    {resolveProviderDisplayName(
                      data.activePanelProv.name,
                      data.activePanelProv.name,
                      data.providerProfiles,
                    )}{' '}
                    · {data.activePanelProv.protocol}
                  </span>
                )}
                {data.activePanelProv && (
                  <Tooltip label={t('automations.modal.refreshModels')} side="bottom">
                    <button
                      type="button"
                      aria-label={t('automations.modal.refreshModels')}
                      disabled={data.fetchingProvider === data.activePanelProv.name}
                      onClick={() => void data.fetchLiveModelsForProvider(data.activePanelProv!, true)}
                      className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
                    >
                      <ActionSpinIcon
                        name="refresh"
                        size={14}
                        spinning={data.fetchingProvider === data.activePanelProv.name}
                      />
                    </button>
                  </Tooltip>
                )}
              </div>
            </div>

            {allowDefault && (
              <button
                type="button"
                onClick={() => selectModel('', '')}
                className={cx(
                  'flex w-full shrink-0 items-center justify-between gap-2 border-b border-hairline px-3 py-2 text-left transition-colors',
                  !model.trim()
                    ? 'bg-surface-container text-on-surface'
                    : 'bg-surface-container-lowest hover:bg-surface-container/60',
                )}
              >
                <span className="flex min-w-0 flex-col">
                  <span className="font-label text-label-md text-on-surface">
                    {defaultLabel ?? t('automations.modal.modelUseDefault')}
                  </span>
                  <span className="font-body text-body-sm text-on-surface-variant">
                    {defaultHint ?? t('automations.modal.modelUseDefaultHint')}
                  </span>
                </span>
                {!model.trim() && <Icon name="check" size={15} className="shrink-0 text-on-surface" />}
              </button>
            )}

            {data.sortedProviders.length > 0 && (
              <div className="shrink-0 border-b border-hairline p-1">
                <input
                  type="search"
                  autoFocus
                  value={modelQuery}
                  onChange={(e) => setModelQuery(e.target.value)}
                  placeholder={t('automations.modal.modelSearchPlaceholder')}
                  className="w-full rounded border border-hairline bg-surface-container-low px-2 py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                />
              </div>
            )}

            {data.sortedProviders.length === 0 ? (
              <div className="flex flex-col gap-2 p-3">
                <span className="font-body text-body-sm text-on-surface-variant">
                  {t('composer.noProvidersHint')}
                </span>
                <div className="flex items-center gap-1 border-t border-hairline pt-2">
                  <input
                    type="text"
                    value={customModel}
                    onChange={(e) => setCustomModel(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && customModel.trim()) {
                        selectModel('', customModel.trim());
                      }
                    }}
                    placeholder={t('composer.customModelPlaceholder')}
                    className="flex-1 rounded border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={!customModel.trim()}
                    onClick={() => selectModel('', customModel.trim())}
                    className="rounded bg-primary px-2 py-1 font-label text-label-sm text-on-primary disabled:opacity-40"
                  >
                    {t('composer.use')}
                  </button>
                </div>
              </div>
            ) : data.groupedSearchResults !== null ? (
              <ModelSelectorSearchResults
                groups={data.groupedSearchResults}
                selectedProvider={provider}
                selectedModel={model}
                providerProfiles={data.providerProfiles}
                onSelectModel={selectModel}
              />
            ) : (
              <ModelSelectorTwoColumn
                sortedProviders={data.sortedProviders}
                activePanelProv={data.activePanelProv}
                modelsByProvider={data.modelsByProvider}
                panelModels={data.panelModels}
                selectedProvider={provider}
                selectedModel={model}
                providerProfiles={data.providerProfiles}
                customModel={customModel}
                onCustomModelChange={setCustomModel}
                onSelectPanelProvider={setPanelProvider}
                onSelectModel={selectModel}
              />
            )}
          </div>,
          document.body,
        )}
    </div>
  );
});
