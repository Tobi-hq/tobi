/**
 * ModelSelectorTrigger — trigger pill/field button and optional clear button
 * for `ModelSelectorPopover`.
 */
import { useI18n } from '../../i18n';
import { resolveProviderDisplayName, type ProviderProfilesMap } from '../ProviderAvatar';
import { Icon, ModelBrandIcon, Tooltip, cx } from '../ui';

/** Trigger button + clear button displaying the active provider and model. */
export function ModelSelectorTrigger({
  provider,
  model,
  resolvedDisplay,
  activeLabel,
  providerCount,
  providerProfiles,
  open,
  variant,
  allowDefault,
  showClearButton,
  ariaLabel,
  defaultLabel,
  onToggle,
  onClear,
}: {
  provider: string;
  model: string;
  resolvedDisplay: string;
  activeLabel: string;
  providerCount: number;
  providerProfiles: ProviderProfilesMap;
  open: boolean;
  variant: 'field' | 'pill';
  allowDefault: boolean;
  showClearButton: boolean;
  ariaLabel?: string;
  defaultLabel?: string;
  onToggle: () => void;
  onClear: () => void;
}) {
  const { t } = useI18n();

  return (
    <>
      <button
        type="button"
        aria-label={ariaLabel ?? t('automations.modal.modelOverride')}
        aria-expanded={open}
        aria-haspopup="dialog"
        title={model.trim() ? (provider ? `${provider} / ${model}` : model) : undefined}
        onClick={onToggle}
        className={cx(
          variant === 'pill'
            ? 'inline-flex h-8 min-w-[180px] max-w-[320px] items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-lowest px-3 text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container focus:border-primary focus:outline-none'
            : 'flex h-9 min-w-0 flex-1 items-center justify-between gap-2 rounded border border-hairline bg-surface-container-lowest px-2 text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container focus:border-primary focus:outline-none',
        )}
      >
        <span className="flex min-w-0 flex-1 items-center gap-2">
          <ModelBrandIcon
            modelId={model}
            providerName={provider}
            fallbackIcon="auto_awesome"
            size={15}
            className={model.trim() ? 'text-primary' : 'text-on-surface-variant'}
          />
          {variant === 'pill' ? (
            !model.trim() ? (
              <span className="truncate font-body text-body-sm text-on-surface-variant">
                {defaultLabel ?? t('automations.modal.modelUseDefault')}
              </span>
            ) : (
              <span className="flex min-w-0 items-center gap-1">
                {providerCount > 1 && provider && (
                  <span className="shrink-0 font-code text-[11px] text-on-surface-variant">
                    {resolveProviderDisplayName(provider, provider, providerProfiles)}
                  </span>
                )}
                <span className="truncate font-label text-label-md text-on-surface">
                  {resolvedDisplay}
                </span>
              </span>
            )
          ) : (
            <span
              className={cx(
                'truncate font-body text-body-sm',
                model.trim() ? 'text-on-surface' : 'text-on-surface-variant',
              )}
            >
              {activeLabel}
            </span>
          )}
        </span>
        <Icon name="keyboard_arrow_down" size={14} className="shrink-0 text-on-surface-variant" />
      </button>

      {showClearButton && allowDefault && model.trim() && (
        <Tooltip label={t('automations.modal.clearModel')}>
          <button
            type="button"
            aria-label={t('automations.modal.clearModel')}
            onClick={(e) => {
              e.stopPropagation();
              onClear();
            }}
            className="inline-flex h-9 w-8 shrink-0 items-center justify-center rounded border border-hairline bg-surface-container-lowest text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="close" size={14} />
          </button>
        </Tooltip>
      )}
    </>
  );
}
