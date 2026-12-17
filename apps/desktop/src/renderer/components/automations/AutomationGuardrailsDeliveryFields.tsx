/**
 * AutomationGuardrailsDeliveryFields — Guardrails (cost, tokens, turns,
 * timeout, cooldown, concurrency) and Delivery/Sinks fieldsets inside
 * `AutomationEditorModal`.
 */
import type {
  AutomationSinkContribution,
  ConcurrencyPolicy,
  DesktopNotificationPolicy,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Checkbox, ScrollArea, Segmented } from '../ui';
import type { AutomationFormState } from './automationEditorTypes';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationGuardrailsDeliveryFieldsProps {
  form: AutomationFormState;
  sinkContribs: AutomationSinkContribution[];
  onPatch: (patch: Partial<AutomationFormState>) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders cost/turn/timeout guardrails and notification/sink delivery controls. */
export function AutomationGuardrailsDeliveryFields({
  form,
  sinkContribs,
  onPatch,
}: AutomationGuardrailsDeliveryFieldsProps) {
  const { t } = useI18n();

  return (
    <>
      <fieldset className="flex flex-col gap-gutter-xs rounded border border-hairline bg-surface-container-low/50 p-3">
        <legend className="px-1 font-label text-label-sm text-on-surface-variant">
          {t('automations.modal.guardrailsSection')}
        </legend>
        <div className="grid grid-cols-2 gap-gutter-sm sm:grid-cols-4">
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.maxCostRun')}
            </span>
            <input
              type="number"
              step="0.01"
              min={0}
              value={form.maxCostRun}
              onChange={(e) => onPatch({ maxCostRun: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.maxCostDay')}
            </span>
            <input
              type="number"
              step="0.01"
              min={0}
              value={form.maxCostDay}
              onChange={(e) => onPatch({ maxCostDay: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.maxTokensRun')}
            </span>
            <input
              type="number"
              min={0}
              value={form.maxTokensRun}
              onChange={(e) => onPatch({ maxTokensRun: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.maxTurns')}
            </span>
            <input
              type="number"
              min={1}
              value={form.maxTurns}
              onChange={(e) => onPatch({ maxTurns: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1 sm:col-span-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.timeoutS')}
            </span>
            <input
              type="number"
              min={1}
              value={form.timeoutS}
              onChange={(e) => onPatch({ timeoutS: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1 sm:col-span-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.cooldownS')}
            </span>
            <input
              type="number"
              min={0}
              value={form.cooldownS}
              onChange={(e) => onPatch({ cooldownS: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <div className="col-span-2 flex flex-col gap-1 sm:col-span-4">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.concurrency')}
            </span>
            <ScrollArea
              axis="x"
              stickyHorizontal
              noEndClearance
              className="min-w-0 max-w-full"
            >
              <Segmented<ConcurrencyPolicy>
                label={t('automations.modal.concurrency')}
                value={form.concurrency}
                onChange={(concurrency) => onPatch({ concurrency })}
                options={[
                  { value: 'skip_if_running', label: t('automations.modal.concurrencySkip') },
                  { value: 'queue', label: t('automations.modal.concurrencyQueue') },
                  { value: 'cancel_previous', label: t('automations.modal.concurrencyCancel') },
                ]}
              />
            </ScrollArea>
          </div>
        </div>
      </fieldset>

      <fieldset className="flex flex-col gap-gutter-xs rounded border border-hairline bg-surface-container-low/50 p-3">
        <legend className="px-1 font-label text-label-sm text-on-surface-variant">
          {t('automations.modal.deliverySection')}
        </legend>
        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.desktopNotify')}
          </span>
          <div>
            <Segmented<DesktopNotificationPolicy>
              label={t('automations.modal.desktopNotify')}
              value={form.desktopNotify}
              onChange={(desktopNotify) => onPatch({ desktopNotify })}
              options={[
                {
                  value: 'on_review_or_error',
                  label: t('automations.modal.notifyReviewOrError'),
                },
                { value: 'always', label: t('automations.modal.notifyAlways') },
                { value: 'never', label: t('automations.modal.notifyNever') },
              ]}
            />
          </div>
        </div>
        <div className="flex flex-col gap-1 pt-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.sinks')}
          </span>
          {sinkContribs.length === 0 ? (
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('automations.modal.noSinksAvailable')}
            </span>
          ) : (
            <div className="flex flex-col gap-2">
              {sinkContribs.map((s) => {
                const key = `${s.plugin_id}:${s.sink_id}`;
                const checked = form.selectedSinks.includes(key);
                return (
                  <Checkbox
                    key={key}
                    checked={checked}
                    onChange={(next) => {
                      const nextSinks = next
                        ? [...form.selectedSinks, key]
                        : form.selectedSinks.filter((x) => x !== key);
                      onPatch({ selectedSinks: nextSinks });
                    }}
                    label={
                      <span>
                        {s.title || s.sink_id}{' '}
                        <span className="font-code text-code-sm text-on-surface-variant">
                          ({s.plugin_id})
                        </span>
                      </span>
                    }
                  />
                );
              })}
            </div>
          )}
        </div>
      </fieldset>
    </>
  );
}
