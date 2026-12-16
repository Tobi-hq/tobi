/**
 * JSON-RPC method map for scheduled automations, Review Inbox runs, and
 * `tobi daemon` management (AUTOMATIONS.md §6).
 */
import type { Item, SandboxPolicy, Telemetry } from './core';
import type {
  AutomationDeliverySpec,
  AutomationExecutionSpec,
  AutomationGuardrailsSpec,
  AutomationRecord,
  AutomationRunStatus,
  AutomationRunSummary,
  AutomationSinkContribution,
  AutomationStarterTemplate,
  AutomationTriggerContribution,
  AutomationTriggerKind,
  AutomationTriggerSpec,
  DaemonStatus,
} from './automations';

export interface AutomationRpcMethodMap {
  'automation.list': {
    params: { workspace_root?: string; source?: 'all' | 'user' | 'repo'; enabled?: boolean };
    result: { automations: AutomationRecord[] };
  };
  'automation.get': {
    params: { automation_id: string; workspace_root?: string };
    result: {
      automation: AutomationRecord;
      trust?: Record<string, unknown> | null;
      diff?: string | Record<string, unknown> | null;
      recent_runs?: AutomationRunSummary[];
    };
  };
  'automation.create': {
    params: {
      workspace_root: string;
      id?: string;
      name: string;
      description?: string;
      icon?: string;
      prompt: string;
      tags?: string[];
      trigger: AutomationTriggerSpec;
      execution?: AutomationExecutionSpec;
      guardrails?: AutomationGuardrailsSpec;
      delivery?: AutomationDeliverySpec;
      enabled?: boolean;
    };
    result: { automation: AutomationRecord };
  };
  'automation.update': {
    params: {
      automation_id: string;
      workspace_root?: string;
      name?: string;
      description?: string;
      icon?: string;
      prompt?: string;
      tags?: string[];
      trigger?: AutomationTriggerSpec;
      execution?: AutomationExecutionSpec;
      guardrails?: AutomationGuardrailsSpec;
      delivery?: AutomationDeliverySpec;
      enabled?: boolean;
    };
    result: { automation: AutomationRecord };
  };
  'automation.delete': {
    params: { automation_id: string; workspace_root?: string };
    result: { deleted: boolean; automation_id: string };
  };
  'automation.enable': {
    params: { automation_id: string; workspace_root?: string };
    result: { automation: AutomationRecord; enabled?: boolean };
  };
  'automation.disable': {
    params: { automation_id: string; workspace_root?: string };
    result: { automation: AutomationRecord; enabled?: boolean };
  };
  'automation.trust': {
    params: {
      workspace_root: string;
      automation_id: string;
      sha256: string;
      granted_sandbox_policy?: SandboxPolicy;
      enable?: boolean;
    };
    result: { automation: AutomationRecord; trusted?: boolean };
  };
  'automation.template.list': {
    params: Record<string, never>;
    result: { templates: AutomationStarterTemplate[] };
  };
  'automation.triggers.list': {
    params: Record<string, never>;
    result: { triggers: AutomationTriggerContribution[] };
  };
  'automation.sinks.list': {
    params: Record<string, never>;
    result: { sinks: AutomationSinkContribution[] };
  };
  'automation.run.trigger': {
    params: {
      automation_id: string;
      workspace_root?: string;
      trigger_kind?: AutomationTriggerKind | string;
      prompt_override?: string;
      dedup_key?: string;
      trigger_payload?: Record<string, unknown>;
      wait?: boolean;
    };
    result: {
      deduped?: boolean;
      dedup_key?: string;
      run_id?: string;
      run?: AutomationRunSummary | null;
      existing_run?: AutomationRunSummary | null;
    };
  };
  'automation.run.list': {
    params: {
      automation_id?: string;
      workspace_root?: string;
      status?: AutomationRunStatus;
      limit?: number;
      offset?: number;
      cursor?: string | null;
    };
    result: { runs: AutomationRunSummary[]; next_cursor?: string | null };
  };
  'automation.run.get': {
    params: { run_id: string };
    result: {
      run: AutomationRunSummary;
      items?: Item[];
      telemetry?: Telemetry | null;
    };
  };
  'automation.run.cancel': {
    params: { run_id: string };
    result: { run: AutomationRunSummary; cancelled: boolean };
  };
  'automation.run.apply': {
    params: {
      run_id: string;
      target_branch?: string;
      mode?: 'merge' | 'patch';
      cleanup_worktree?: boolean;
    };
    result: { run: AutomationRunSummary; applied: boolean };
  };
  'automation.run.discard': {
    params: { run_id: string };
    result: { run: AutomationRunSummary; discarded: boolean };
  };
  'daemon.status': {
    params: Record<string, never>;
    result: DaemonStatus;
  };
  'daemon.install': {
    params: { auto_start?: boolean };
    result: DaemonStatus;
  };
  'daemon.uninstall': {
    params: Record<string, never>;
    result: DaemonStatus;
  };
  'daemon.start': {
    params: Record<string, never>;
    result: DaemonStatus;
  };
  'daemon.stop': {
    params: Record<string, never>;
    result: DaemonStatus;
  };
}
