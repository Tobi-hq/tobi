/**
 * AutomationEditorModal — create/edit modal for scheduled, file-watch,
 * git-event, webhook, manual, and plugin-event automations.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  AutomationRecord,
  AutomationSinkContribution,
  AutomationStarterTemplate,
  AutomationTriggerContribution,
  SandboxBackendInfo,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Checkbox, Modal, ScrollableTextarea, Select } from '../ui';
import { AutomationExecutionFields } from './AutomationExecutionFields';
import { AutomationGuardrailsDeliveryFields } from './AutomationGuardrailsDeliveryFields';
import { AutomationTriggerFields } from './AutomationTriggerFields';
import {
  buildAutomationPayload,
  buildInitialFormState,
  buildTimezoneOptions,
  type AutomationFormState,
} from './automationEditorTypes';
import { workspaceDisplayName } from './automationsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationEditorModalProps {
  open: boolean;
  client: TobiRpcClient;
  workspaces: string[];
  activeWorkspaceRoot?: string | null;
  editing: AutomationRecord | null;
  prefill: AutomationStarterTemplate | null;
  triggerContribs: AutomationTriggerContribution[];
  sinkContribs: AutomationSinkContribution[];
  sandboxBackends: SandboxBackendInfo[];
  onClose: () => void;
  onSaved: (record: AutomationRecord, triggerImmediately: boolean) => Promise<void>;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Modal dialog for creating or editing an automation definition. */
export function AutomationEditorModal({
  open,
  client,
  workspaces,
  activeWorkspaceRoot,
  editing,
  prefill,
  triggerContribs,
  sinkContribs,
  sandboxBackends,
  onClose,
  onSaved,
}: AutomationEditorModalProps) {
  const { t } = useI18n();
  const [form, setForm] = useState<AutomationFormState>(() =>
    buildInitialFormState({
      editing,
      prefill,
      activeWorkspaceRoot,
      workspaces,
      triggerContribs,
      t,
    }),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setForm(
      buildInitialFormState({
        editing,
        prefill,
        activeWorkspaceRoot,
        workspaces,
        triggerContribs,
        t,
      }),
    );
  }, [activeWorkspaceRoot, editing, open, prefill, t, triggerContribs, workspaces]);

  const timezoneOptions = useMemo(
    () => buildTimezoneOptions(form.timezone),
    [form.timezone],
  );

  const patchForm = useCallback((patch: Partial<AutomationFormState>) => {
    setForm((prev) => ({ ...prev, ...patch }));
  }, []);

  if (!open) return null;

  const canSubmit =
    Boolean(form.name.trim() && form.prompt.trim() && form.workspaceRoot.trim()) && !saving;

  const handleSave = async (triggerImmediately: boolean) => {
    if (!form.name.trim() || !form.prompt.trim() || !form.workspaceRoot.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const payload = buildAutomationPayload(form);
      const res = editing
        ? await client.call('automation.update', { automation_id: editing.id, ...payload })
        : await client.call('automation.create', payload);
      await onSaved(res.automation, triggerImmediately);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={editing ? t('automations.modal.editTitle') : t('automations.modal.createTitle')}
      subtitle={t('automations.modal.subtitle')}
      icon="bolt"
      width="max-w-2xl"
    >
      <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
        <div className="flex flex-col gap-gutter-2xs">
          <label htmlFor="auto-name" className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.name')}
          </label>
          <input
            id="auto-name"
            type="text"
            value={form.name}
            placeholder={t('automations.modal.namePlaceholder')}
            onChange={(e) => patchForm({ name: e.target.value })}
            className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-body text-body-md text-on-surface focus:border-primary focus:outline-none"
          />
        </div>

        <div className="flex flex-col gap-gutter-2xs">
          <label
            htmlFor="auto-workspace"
            className="font-label text-label-sm text-on-surface-variant"
          >
            {t('automations.modal.workspace')}
          </label>
          {workspaces.length > 0 ? (
            <Select<string>
              id="auto-workspace"
              label={t('automations.modal.workspace')}
              value={form.workspaceRoot}
              onChange={(workspaceRoot) => patchForm({ workspaceRoot })}
              disabled={Boolean(editing)}
              align="left"
              buttonClassName="w-full max-w-none bg-surface-container-lowest"
              options={workspaces.map((w) => ({
                value: w,
                label: `${workspaceDisplayName(w)} (${w})`,
              }))}
            />
          ) : (
            <input
              id="auto-workspace"
              type="text"
              value={form.workspaceRoot}
              onChange={(e) => patchForm({ workspaceRoot: e.target.value })}
              className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
            />
          )}
        </div>
      </div>

      <div className="flex flex-col gap-gutter-2xs">
        <label htmlFor="auto-desc" className="font-label text-label-sm text-on-surface-variant">
          {t('automations.modal.description')}
        </label>
        <input
          id="auto-desc"
          type="text"
          value={form.description}
          placeholder={t('automations.modal.descriptionPlaceholder')}
          onChange={(e) => patchForm({ description: e.target.value })}
          className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-body text-body-sm text-on-surface focus:border-primary focus:outline-none"
        />
      </div>

      <div className="flex flex-col gap-gutter-2xs">
        <label htmlFor="auto-prompt" className="font-label text-label-sm text-on-surface-variant">
          {t('automations.modal.prompt')}
        </label>
        <ScrollableTextarea
          id="auto-prompt"
          rows={3}
          value={form.prompt}
          placeholder={t('automations.modal.promptPlaceholder')}
          onChange={(e) => patchForm({ prompt: e.target.value })}
          className="w-full resize-y rounded border border-hairline bg-surface-container-low p-gutter-sm font-body text-body-md text-on-surface focus:border-primary focus:outline-none"
        />
      </div>

      <AutomationTriggerFields
        form={form}
        timezoneOptions={timezoneOptions}
        triggerContribs={triggerContribs}
        onPatch={patchForm}
      />

      <AutomationExecutionFields
        client={client}
        form={form}
        sandboxBackends={sandboxBackends}
        onPatch={patchForm}
      />

      <AutomationGuardrailsDeliveryFields
        form={form}
        sinkContribs={sinkContribs}
        onPatch={patchForm}
      />

      <Checkbox
        checked={form.enabled}
        onChange={(enabled) => patchForm({ enabled })}
        label={t('automations.modal.enableImmediately')}
      />

      {error && (
        <div className="rounded border border-hairline bg-diff-del-bg px-3 py-2 font-body text-body-sm text-diff-del">
          {error}
        </div>
      )}

      <div className="flex items-center justify-between gap-gutter-sm border-t border-hairline pt-gutter-xs">
        <Button variant="ghost" size="md" disabled={saving} onClick={onClose}>
          {t('common.cancel')}
        </Button>
        <div className="flex items-center gap-gutter-xs">
          {!editing && (
            <Button
              variant="secondary"
              size="md"
              icon="play_arrow"
              disabled={!canSubmit}
              onClick={() => void handleSave(true)}
            >
              {t('automations.modal.testRunBtn')}
            </Button>
          )}
          <Button
            variant="primary"
            size="md"
            loading={saving}
            disabled={!canSubmit}
            onClick={() => void handleSave(false)}
          >
            {editing ? t('automations.modal.saveChanges') : t('automations.modal.createBtn')}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
