/**
 * AutomationTriggerFields — Trigger configuration fieldset inside
 * `AutomationEditorModal` supporting schedule, manual, file_watch, git_event,
 * webhook, and plugin_event triggers.
 */
import type {
  AutomationTriggerContribution,
  AutomationTriggerKind,
  MissedRunPolicy,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Segmented, Select } from '../ui';
import type { AutomationFormState } from './automationEditorTypes';
import { triggerLabel } from './automationsHelpers';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const TRIGGER_KINDS: readonly AutomationTriggerKind[] = [
  'schedule',
  'manual',
  'file_watch',
  'git_event',
  'webhook',
  'plugin_event',
];

const CRON_PRESETS = ['0 * * * *', '0 2 * * *', '0 9 * * 1-5', '0 17 * * 5'];

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationTriggerFieldsProps {
  form: AutomationFormState;
  timezoneOptions: { value: string; label: string }[];
  triggerContribs: AutomationTriggerContribution[];
  onPatch: (patch: Partial<AutomationFormState>) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the Trigger kind selector and kind-specific configuration fields. */
export function AutomationTriggerFields({
  form,
  timezoneOptions,
  triggerContribs,
  onPatch,
}: AutomationTriggerFieldsProps) {
  const { t } = useI18n();

  return (
    <fieldset className="flex flex-col gap-gutter-xs rounded border border-hairline bg-surface-container-low/50 p-3">
      <legend className="px-1 font-label text-label-sm text-on-surface-variant">
        {t('automations.modal.triggerSection')}
      </legend>

      <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.triggerKind')}
          </span>
          <Select<AutomationTriggerKind>
            label={t('automations.modal.triggerKind')}
            value={form.triggerKind}
            onChange={(triggerKind) => onPatch({ triggerKind })}
            align="left"
            buttonClassName="w-full max-w-none bg-surface-container-lowest"
            options={TRIGGER_KINDS.map((k) => ({ value: k, label: triggerLabel(k, t) }))}
          />
        </div>

        {form.triggerKind === 'schedule' && (
          <div className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.cronPreset')}
            </span>
            <Select<string>
              label={t('automations.modal.cronPreset')}
              value={CRON_PRESETS.includes(form.cron) ? form.cron : '__custom'}
              onChange={(next) => {
                if (next !== '__custom') onPatch({ cron: next });
              }}
              align="left"
              buttonClassName="w-full max-w-none bg-surface-container-lowest"
              options={[
                { value: '0 * * * *', label: t('automations.modal.cronHourly') },
                { value: '0 2 * * *', label: t('automations.modal.cronDaily') },
                { value: '0 9 * * 1-5', label: t('automations.modal.cronWeekdays') },
                { value: '0 17 * * 5', label: t('automations.modal.cronWeekly') },
                { value: '__custom', label: t('automations.modal.cronCustom') },
              ]}
            />
          </div>
        )}
      </div>

      {form.triggerKind === 'schedule' && (
        <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.cron')}
            </span>
            <input
              type="text"
              value={form.cron}
              onChange={(e) => onPatch({ cron: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <div className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.timezone')}
            </span>
            <Select<string>
              label={t('automations.modal.timezone')}
              value={form.timezone}
              onChange={(timezone) => onPatch({ timezone })}
              options={timezoneOptions}
              searchable
              searchPlaceholder={t('automations.modal.timezoneSearch')}
              align="left"
              buttonClassName="w-full max-w-none bg-surface-container-lowest"
            />
          </div>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.jitter')}
            </span>
            <input
              type="number"
              min={0}
              max={300}
              value={form.jitterS}
              onChange={(e) => onPatch({ jitterS: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <div className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.missedRunPolicy')}
            </span>
            <div>
              <Segmented<MissedRunPolicy>
                label={t('automations.modal.missedRunPolicy')}
                value={form.missedRunPolicy}
                onChange={(missedRunPolicy) => onPatch({ missedRunPolicy })}
                options={[
                  { value: 'run_once_on_wake', label: t('automations.modal.missedRunOnce') },
                  { value: 'skip', label: t('automations.modal.missedSkip') },
                ]}
              />
            </div>
          </div>
        </div>
      )}

      {form.triggerKind === 'file_watch' && (
        <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-[1fr_120px]">
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.globs')}
            </span>
            <input
              type="text"
              value={form.globs}
              placeholder={t('automations.modal.globsPlaceholder')}
              onChange={(e) => onPatch({ globs: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.debounce')}
            </span>
            <input
              type="number"
              min={0}
              value={form.debounceS}
              onChange={(e) => onPatch({ debounceS: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
        </div>
      )}

      {form.triggerKind === 'git_event' && (
        <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-[1fr_120px]">
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.gitEvents')}
            </span>
            <input
              type="text"
              value={form.gitEvents}
              placeholder={t('automations.modal.gitEventsPlaceholder')}
              onChange={(e) => onPatch({ gitEvents: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.debounce')}
            </span>
            <input
              type="number"
              min={0}
              value={form.debounceS}
              onChange={(e) => onPatch({ debounceS: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
        </div>
      )}

      {form.triggerKind === 'webhook' && (
        <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.webhookSecretRef')}
            </span>
            <input
              type="text"
              value={form.webhookSecretRef}
              onChange={(e) => onPatch({ webhookSecretRef: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('automations.modal.webhookHeader')}
            </span>
            <input
              type="text"
              value={form.webhookHeader}
              onChange={(e) => onPatch({ webhookHeader: e.target.value })}
              className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
            />
          </label>
        </div>
      )}

      {form.triggerKind === 'plugin_event' && (
        <div className="flex flex-col gap-gutter-xs">
          {triggerContribs.length > 0 && (
            <div className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('automations.modal.pluginTrigger')}
              </span>
              <Select<string>
                label={t('automations.modal.pluginTrigger')}
                value={
                  triggerContribs.some(
                    (tc) => tc.plugin_id === form.pluginId && tc.event_type === form.eventType,
                  )
                    ? `${form.pluginId}::${form.eventType}`
                    : ''
                }
                onChange={(next) => {
                  const [pId, ev] = next.split('::');
                  if (pId && ev) onPatch({ pluginId: pId, eventType: ev });
                }}
                align="left"
                buttonClassName="w-full max-w-none bg-surface-container-lowest"
                options={[
                  { value: '', label: t('automations.modal.pluginTriggerNone') },
                  ...triggerContribs.map((tc) => ({
                    value: `${tc.plugin_id}::${tc.event_type}`,
                    label: `${tc.title || tc.event_type} (${tc.plugin_id})`,
                  })),
                ]}
              />
            </div>
          )}
          <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('automations.modal.pluginId')}
              </span>
              <input
                type="text"
                value={form.pluginId}
                onChange={(e) => onPatch({ pluginId: e.target.value })}
                className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('automations.modal.eventType')}
              </span>
              <input
                type="text"
                value={form.eventType}
                onChange={(e) => onPatch({ eventType: e.target.value })}
                className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
              />
            </label>
          </div>
        </div>
      )}
    </fieldset>
  );
}
