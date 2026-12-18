/**
 * automationEditorTypes — form state model, initial state hydration, timezone
 * list generation, and JSON-RPC payload builder for `AutomationEditorModal`.
 */
import type {
  AutomationExecutionSpec,
  AutomationGuardrailsSpec,
  AutomationRecord,
  AutomationSinkRef,
  AutomationStarterTemplate,
  AutomationTriggerContribution,
  AutomationTriggerKind,
  AutomationTriggerSpec,
  ConcurrencyPolicy,
  DesktopNotificationPolicy,
  MissedRunPolicy,
  OnApprovalRequiredPolicy,
  SandboxPolicy,
  WorktreeIsolationMode,
} from '../../../rpc/protocol';
import { resolveAutomationDefaults } from '../settings/model';
import {
  recordDef,
  sinkKeyOf,
  templateDescription,
  templateTitle,
  triggerIcon,
  type TranslateFn,
} from './automationsHelpers';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export interface AutomationFormState {
  name: string;
  workspaceRoot: string;
  description: string;
  prompt: string;
  enabled: boolean;
  triggerKind: AutomationTriggerKind;
  cron: string;
  timezone: string;
  jitterS: string;
  missedRunPolicy: MissedRunPolicy;
  globs: string;
  debounceS: string;
  gitEvents: string;
  webhookSecretRef: string;
  webhookHeader: string;
  pluginId: string;
  eventType: string;
  sandboxPolicy: SandboxPolicy;
  sandboxBackend: string;
  sandboxConfig: Record<string, unknown>;
  worktreeIsolation: WorktreeIsolationMode;
  onApproval: OnApprovalRequiredPolicy;
  profile: string;
  providerOverride: string;
  modelOverride: string;
  maxCostRun: string;
  maxCostDay: string;
  maxTokensRun: string;
  maxTurns: string;
  timeoutS: string;
  cooldownS: string;
  concurrency: ConcurrencyPolicy;
  desktopNotify: DesktopNotificationPolicy;
  selectedSinks: string[];
}

export const FALLBACK_TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Europe/Paris',
  'Asia/Shanghai',
  'Asia/Tokyo',
  'Asia/Seoul',
  'Asia/Singapore',
  'Australia/Sydney',
];

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

function parseFiniteNum(raw: string): number | undefined {
  const n = Number(raw);
  return raw.trim() && Number.isFinite(n) ? n : undefined;
}

/** Build the initial form state from an existing record, template prefill, or defaults. */
export function buildInitialFormState({
  editing,
  prefill,
  activeWorkspaceRoot,
  workspaces,
  triggerContribs,
  t,
}: {
  editing: AutomationRecord | null;
  prefill: AutomationStarterTemplate | null;
  activeWorkspaceRoot?: string | null;
  workspaces: string[];
  triggerContribs: AutomationTriggerContribution[];
  t: TranslateFn;
}): AutomationFormState {
  const defaults = resolveAutomationDefaults();
  const editDef = editing ? recordDef(editing) : null;
  const src = editDef ?? prefill;
  const trig = src?.trigger;
  const exec = src?.execution;
  const guard = src?.guardrails;
  const deliv = src?.delivery;
  const evList = trig?.events ?? trig?.git_events;

  const name = editDef ? editDef.name : prefill ? templateTitle(prefill, t) : '';
  const description = editDef
    ? editDef.description
    : prefill
      ? templateDescription(prefill, t)
      : '';

  return {
    name,
    workspaceRoot: editing?.workspace_root || activeWorkspaceRoot || workspaces[0] || '',
    description,
    prompt: src?.prompt ?? '',
    enabled: editDef ? Boolean(editing?.enabled) : true,
    triggerKind: trig?.kind ?? 'schedule',
    cron: trig?.cron ?? '0 2 * * *',
    timezone: trig?.timezone ?? (Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'),
    jitterS: String(trig?.jitter_s ?? 0),
    missedRunPolicy: trig?.missed_run_policy ?? defaults.missedRunPolicy,
    globs: Array.isArray(trig?.globs) ? trig.globs.join(', ') : '',
    debounceS: String(trig?.debounce_s ?? 5),
    gitEvents: Array.isArray(evList) ? evList.join(', ') : 'commit',
    webhookSecretRef: trig?.secret_ref ?? '',
    webhookHeader: trig?.hmac_header ?? 'X-Tobi-Signature-256',
    pluginId: trig?.plugin_id ?? triggerContribs[0]?.plugin_id ?? '',
    eventType: trig?.event_type ?? triggerContribs[0]?.event_type ?? '',
    sandboxPolicy: exec?.sandbox_policy ?? defaults.sandboxPolicy,
    sandboxBackend: exec?.sandbox_backend ?? '',
    sandboxConfig: exec?.sandbox_config ? { ...exec.sandbox_config } : {},
    worktreeIsolation: exec?.worktree_isolation ?? defaults.worktreeIsolation,
    onApproval: exec?.on_approval_required ?? defaults.onApproval,
    profile: exec?.profile ? String(exec.profile) : '',
    providerOverride: exec?.provider ?? '',
    modelOverride: exec?.model ?? '',
    maxCostRun:
      guard?.max_cost_usd_per_run != null
        ? String(guard.max_cost_usd_per_run)
        : String(defaults.maxCostRun),
    maxCostDay:
      guard?.max_cost_usd_per_day != null
        ? String(guard.max_cost_usd_per_day)
        : String(defaults.maxCostDay),
    maxTokensRun: guard?.max_tokens_per_run != null ? String(guard.max_tokens_per_run) : '250000',
    maxTurns: guard?.max_turns != null ? String(guard.max_turns) : String(defaults.maxTurns),
    timeoutS: guard?.timeout_s != null ? String(guard.timeout_s) : String(defaults.timeoutS),
    cooldownS: guard?.cooldown_s != null ? String(guard.cooldown_s) : '60',
    concurrency: guard?.concurrency_policy ?? defaults.concurrency,
    desktopNotify: deliv?.desktop_notification ?? defaults.desktopNotification,
    selectedSinks: Array.isArray(deliv?.sinks) ? deliv.sinks.map(sinkKeyOf) : [],
  };
}

/** Build IANA timezone dropdown options, guaranteeing the active timezone is present. */
export function buildTimezoneOptions(currentTimezone: string): { value: string; label: string }[] {
  let list: string[];
  try {
    const fn = (Intl as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
    list = typeof fn === 'function' ? fn('timeZone') : FALLBACK_TIMEZONES;
  } catch {
    list = FALLBACK_TIMEZONES;
  }
  const set = new Set<string>(list.length > 0 ? list : FALLBACK_TIMEZONES);
  if (currentTimezone && !set.has(currentTimezone)) set.add(currentTimezone);
  return Array.from(set).map((tz) => ({ value: tz, label: tz }));
}

/** Convert form state into the `automation.create` / `automation.update` RPC payload. */
export function buildAutomationPayload(form: AutomationFormState) {
  const trigger: AutomationTriggerSpec = { kind: form.triggerKind };
  if (form.triggerKind === 'schedule') {
    trigger.cron = form.cron.trim() || '0 2 * * *';
    trigger.timezone = form.timezone.trim() || 'UTC';
    trigger.jitter_s = parseFiniteNum(form.jitterS) ?? 0;
    trigger.missed_run_policy = form.missedRunPolicy;
  } else if (form.triggerKind === 'file_watch') {
    trigger.globs = form.globs
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    trigger.debounce_s = parseFiniteNum(form.debounceS) ?? 5;
  } else if (form.triggerKind === 'git_event') {
    trigger.events = form.gitEvents
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    trigger.debounce_s = parseFiniteNum(form.debounceS) ?? 5;
  } else if (form.triggerKind === 'webhook') {
    if (form.webhookSecretRef.trim()) trigger.secret_ref = form.webhookSecretRef.trim();
    if (form.webhookHeader.trim()) trigger.hmac_header = form.webhookHeader.trim();
  } else if (form.triggerKind === 'plugin_event') {
    if (form.pluginId.trim()) trigger.plugin_id = form.pluginId.trim();
    if (form.eventType.trim()) trigger.event_type = form.eventType.trim();
  }

  const execution: AutomationExecutionSpec = {
    sandbox_policy: form.sandboxPolicy,
    approval_policy: form.sandboxPolicy === 'danger-full-access' ? 'never' : 'on-request',
    worktree_isolation: form.worktreeIsolation,
    on_approval_required: form.onApproval,
    ...(form.sandboxBackend.trim() ? { sandbox_backend: form.sandboxBackend.trim() } : {}),
    ...(form.sandboxConfig && Object.keys(form.sandboxConfig).length > 0
      ? { sandbox_config: form.sandboxConfig }
      : {}),
    ...(form.profile.trim() ? { profile: form.profile.trim() } : {}),
    ...(form.providerOverride.trim() ? { provider: form.providerOverride.trim() } : {}),
    ...(form.modelOverride.trim() ? { model: form.modelOverride.trim() } : {}),
  };

  const guardrails: AutomationGuardrailsSpec = {
    max_cost_usd_per_run: parseFiniteNum(form.maxCostRun) ?? null,
    max_cost_usd_per_day: parseFiniteNum(form.maxCostDay) ?? null,
    max_tokens_per_run: parseFiniteNum(form.maxTokensRun) ?? null,
    max_turns: parseFiniteNum(form.maxTurns) ?? null,
    timeout_s: parseFiniteNum(form.timeoutS) ?? null,
    cooldown_s: parseFiniteNum(form.cooldownS) ?? 0,
    concurrency_policy: form.concurrency,
  };

  const sinks: AutomationSinkRef[] = form.selectedSinks.map((key) => {
    const [pId, sId] = key.split(':');
    return { plugin_id: pId, sink_id: sId ?? '' };
  });

  return {
    workspace_root: form.workspaceRoot.trim(),
    name: form.name.trim(),
    description: form.description.trim() || undefined,
    icon: triggerIcon(form.triggerKind),
    prompt: form.prompt.trim(),
    trigger,
    execution,
    guardrails,
    delivery: {
      desktop_notification: form.desktopNotify,
      sinks,
    },
    enabled: form.enabled,
  };
}
