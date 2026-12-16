/**
 * automationsHelpers — pure formatting, label lookup, status tone, and record
 * extraction utilities shared across `automations/*`.
 */
import type {
  AutomationRecord,
  AutomationRunStatus,
  AutomationSinkRef,
  AutomationStarterTemplate,
  AutomationTriggerKind,
  AutomationTriggerSpec,
  SandboxPolicy,
} from '../../../rpc/protocol';
import type { MsgKey, useI18n } from '../../i18n';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type MainTab = 'schedule' | 'runs';
export type SourceFilter = 'all' | 'user' | 'repo';
export type RunFilter = 'all' | 'review' | 'awaiting' | 'running' | 'failed';
export type TranslateFn = ReturnType<typeof useI18n>['t'];

export function workspaceDisplayName(root: string): string {
  const clean = root.replace(/[\\/]+$/, '');
  const parts = clean.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? clean;
}

export function triggerIcon(kind?: AutomationTriggerKind | string): string {
  switch (kind) {
    case 'schedule':
      return 'schedule';
    case 'file_watch':
      return 'visibility';
    case 'git_event':
      return 'call_split';
    case 'webhook':
      return 'webhook';
    case 'plugin_event':
      return 'hub';
    case 'manual':
    default:
      return 'play_arrow';
  }
}

export function triggerLabel(kind: AutomationTriggerKind | string | undefined, t: TranslateFn): string {
  switch (kind) {
    case 'schedule':
      return t('automations.trigger.schedule');
    case 'file_watch':
      return t('automations.trigger.file_watch');
    case 'git_event':
      return t('automations.trigger.git_event');
    case 'webhook':
      return t('automations.trigger.webhook');
    case 'plugin_event':
      return t('automations.trigger.plugin_event');
    case 'manual':
    default:
      return t('automations.trigger.manual');
  }
}

export function triggerSummaryText(trigger: AutomationTriggerSpec, t: TranslateFn): string {
  const base = triggerLabel(trigger.kind, t);
  if (trigger.kind === 'schedule' && trigger.cron) {
    return trigger.timezone ? `${base} · ${trigger.cron} (${trigger.timezone})` : `${base} · ${trigger.cron}`;
  }
  if (trigger.kind === 'plugin_event' && trigger.event_type) {
    return `${base} · ${trigger.event_type}`;
  }
  if (trigger.kind === 'file_watch' && Array.isArray(trigger.globs) && trigger.globs.length > 0) {
    return `${base} · ${trigger.globs.join(', ')}`;
  }
  if (trigger.kind === 'git_event') {
    const evs = trigger.events ?? trigger.git_events ?? [];
    if (evs.length > 0) return `${base} · ${evs.join(', ')}`;
  }
  return base;
}

export function recordDef(a: AutomationRecord) {
  return {
    name: a.definition?.name ?? a.name ?? a.id,
    description: a.definition?.description ?? a.description ?? '',
    icon: a.definition?.icon ?? a.icon,
    prompt: a.definition?.prompt ?? a.prompt ?? '',
    tags: a.definition?.tags ?? a.tags ?? [],
    trigger: a.definition?.trigger ?? a.trigger ?? { kind: 'manual' as const },
    execution: a.definition?.execution ?? a.execution,
    guardrails: a.definition?.guardrails ?? a.guardrails,
    delivery: a.definition?.delivery ?? a.delivery,
  };
}

export function formatTrustDiff(diff: string | Record<string, unknown> | null | undefined): string | null {
  if (!diff) return null;
  if (typeof diff === 'string') return diff;
  return JSON.stringify(diff, null, 2);
}

export function sandboxPolicyLabel(policy: SandboxPolicy | undefined, t: TranslateFn): string {
  if (policy === 'read-only') return t('automations.modal.policyReadOnly');
  if (policy === 'danger-full-access') return t('automations.modal.policyFullAccess');
  return t('automations.modal.policyWorkspaceWrite');
}

export function runStatusLabel(status: AutomationRunStatus | string, t: TranslateFn): string {
  const key = `automations.status.${status}` as MsgKey;
  return t(key);
}

export function runStatusTone(status: AutomationRunStatus | string): 'add' | 'del' | 'running' | 'neutral' {
  switch (status) {
    case 'clean':
    case 'applied':
      return 'add';
    case 'failed':
    case 'budget_exceeded':
    case 'timed_out':
      return 'del';
    case 'running':
    case 'queued':
    case 'awaiting_approval':
    case 'needs_review':
      return 'running';
    default:
      return 'neutral';
  }
}

export function formatRunTimestamp(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatHonestRunCost(
  costUsd: number | null | undefined,
  pricingSource: string | null | undefined,
  t: TranslateFn,
): string {
  if (pricingSource === 'estimated_ratio' || costUsd === null || costUsd === undefined) {
    return pricingSource === 'estimated_ratio' ? t('automations.estimatedCostHint') : 'n/a';
  }
  return `$${costUsd.toFixed(4)}`;
}

export function templateTitle(tpl: AutomationStarterTemplate, t: TranslateFn): string {
  const known: Record<string, MsgKey> = {
    'nightly-flake-hunter': 'automations.tpl.nightly-flake-hunter.name',
    'daily-security-audit': 'automations.tpl.daily-security-audit.name',
    'daily-dep-audit': 'automations.tpl.daily-dep-audit.name',
    'pr-first-pass-review': 'automations.tpl.pr-first-pass-review.name',
    'schema-docs-sync': 'automations.tpl.schema-docs-sync.name',
  };
  if (known[tpl.template_id]) return t(known[tpl.template_id]);
  return tpl.name || tpl.template_id;
}

export function templateDescription(tpl: AutomationStarterTemplate, t: TranslateFn): string {
  const known: Record<string, MsgKey> = {
    'nightly-flake-hunter': 'automations.tpl.nightly-flake-hunter.desc',
    'daily-security-audit': 'automations.tpl.daily-security-audit.desc',
    'daily-dep-audit': 'automations.tpl.daily-dep-audit.desc',
    'pr-first-pass-review': 'automations.tpl.pr-first-pass-review.desc',
    'schema-docs-sync': 'automations.tpl.schema-docs-sync.desc',
  };
  if (known[tpl.template_id]) return t(known[tpl.template_id]);
  return tpl.description ?? '';
}

export function isRunActive(status: AutomationRunStatus | string): boolean {
  return status === 'queued' || status === 'running' || status === 'awaiting_approval';
}

export function isRunFailed(status: AutomationRunStatus | string): boolean {
  return status === 'failed' || status === 'budget_exceeded' || status === 'timed_out' || status === 'cancelled';
}

export function sinkKeyOf(ref: AutomationSinkRef | string): string {
  return typeof ref === 'string' ? ref : `${ref.plugin_id}:${ref.sink_id}`;
}

