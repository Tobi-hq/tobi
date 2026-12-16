/**
 * AutomationExecutionFields — Execution, Sandbox, Worktree Isolation, Approval
 * Policy, and Model Override fieldset inside `AutomationEditorModal`.
 */
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  OnApprovalRequiredPolicy,
  SandboxBackendInfo,
  SandboxPolicy,
  WorktreeIsolationMode,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { ModelSelectorPopover } from '../ModelSelectorPopover';
import { Segmented, Select } from '../ui';
import type { AutomationFormState } from './automationEditorTypes';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationExecutionFieldsProps {
  client: TobiRpcClient;
  form: AutomationFormState;
  sandboxBackends: SandboxBackendInfo[];
  onPatch: (patch: Partial<AutomationFormState>) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders execution sandbox, worktree isolation, approval, and model controls. */
export function AutomationExecutionFields({
  client,
  form,
  sandboxBackends,
  onPatch,
}: AutomationExecutionFieldsProps) {
  const { t } = useI18n();

  return (
    <fieldset className="flex flex-col gap-gutter-xs rounded border border-hairline bg-surface-container-low/50 p-3">
      <legend className="px-1 font-label text-label-sm text-on-surface-variant">
        {t('automations.modal.executionSection')}
      </legend>
      <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.sandboxPolicy')}
          </span>
          <div>
            <Segmented<SandboxPolicy>
              label={t('automations.modal.sandboxPolicy')}
              value={form.sandboxPolicy}
              onChange={(sandboxPolicy) => onPatch({ sandboxPolicy })}
              options={[
                { value: 'read-only', label: t('automations.modal.policyReadOnly') },
                { value: 'workspace-write', label: t('automations.modal.policyWorkspaceWrite') },
                { value: 'danger-full-access', label: t('automations.modal.policyFullAccess') },
              ]}
            />
          </div>
        </div>

        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.worktreeIsolation')}
          </span>
          <div>
            <Segmented<WorktreeIsolationMode>
              label={t('automations.modal.worktreeIsolation')}
              value={form.worktreeIsolation}
              onChange={(worktreeIsolation) => onPatch({ worktreeIsolation })}
              options={[
                { value: 'required', label: t('automations.modal.worktreeRequired') },
                { value: 'auto', label: t('automations.modal.worktreeAuto') },
                { value: 'none', label: t('automations.modal.worktreeNone') },
              ]}
            />
          </div>
        </div>

        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.onApproval')}
          </span>
          <div>
            <Segmented<OnApprovalRequiredPolicy>
              label={t('automations.modal.onApproval')}
              value={form.onApproval}
              onChange={(onApproval) => onPatch({ onApproval })}
              options={[
                { value: 'pause_and_notify', label: t('automations.modal.approvalPause') },
                { value: 'deny_and_continue', label: t('automations.modal.approvalDeny') },
              ]}
            />
          </div>
        </div>

        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.sandboxBackend')}
          </span>
          <Select<string>
            label={t('automations.modal.sandboxBackend')}
            value={form.sandboxBackend}
            onChange={(sandboxBackend) => onPatch({ sandboxBackend })}
            align="left"
            buttonClassName="w-full max-w-none bg-surface-container-lowest"
            options={[
              { value: '', label: t('automations.modal.backendDefault') },
              ...sandboxBackends.map((b) => ({
                value: b.backend_id,
                label: `${b.name ?? b.backend_id} (${b.kind})`,
              })),
            ]}
          />
        </div>

        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.modelProfile')}
          </span>
          <Select<string>
            label={t('automations.modal.modelProfile')}
            value={form.profile}
            onChange={(profile) => onPatch({ profile })}
            align="left"
            buttonClassName="w-full max-w-none bg-surface-container-lowest"
            options={[
              { value: '', label: t('automations.modal.profileDefault') },
              { value: 'frontier-cloud', label: 'frontier-cloud' },
              { value: 'midtier-fast', label: 'midtier-fast' },
              { value: 'local-vllm', label: 'local-vllm' },
            ]}
          />
        </div>

        <div className="flex flex-col gap-1 sm:col-span-2">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.modal.modelOverride')}
          </span>
          <ModelSelectorPopover
            client={client}
            provider={form.providerOverride}
            model={form.modelOverride}
            ariaLabel={t('automations.modal.modelOverride')}
            onChange={({ provider: providerOverride, model: modelOverride }) =>
              onPatch({ providerOverride, modelOverride })
            }
          />
        </div>
      </div>
    </fieldset>
  );
}
