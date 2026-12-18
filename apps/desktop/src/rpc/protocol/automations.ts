import type {
  ApprovalPolicy,
  BillingMode,
  ModelProfile,
  PricingSource,
  SandboxPolicy,
} from './core';

// ---------------------------------------------------------------------------
// Automations, Triggers, Delivery Sinks & OS Daemon (AUTOMATIONS.md §§2-6)
// ---------------------------------------------------------------------------

export type AutomationTriggerKind =
  | 'schedule'
  | 'manual'
  | 'file_watch'
  | 'git_event'
  | 'webhook'
  | 'plugin_event';

export type MissedRunPolicy = 'skip' | 'run_once_on_wake';
export type WorktreeIsolationMode = 'required' | 'auto' | 'none';
export type OnApprovalRequiredPolicy = 'pause_and_notify' | 'deny_and_continue';
export type ConcurrencyPolicy = 'skip_if_running' | 'queue' | 'cancel_previous';
export type DesktopNotificationPolicy = 'on_review_or_error' | 'always' | 'never';
export type AutomationTrustState = 'untrusted' | 'stale' | 'trusted';
export type AutomationSource = 'user' | 'repo';

export type AutomationRunStatus =
  | 'queued'
  | 'running'
  | 'awaiting_approval'
  | 'needs_review'
  | 'clean'
  | 'applied'
  | 'discarded'
  | 'budget_exceeded'
  | 'timed_out'
  | 'failed'
  | 'cancelled';

export interface AutomationTriggerSpec {
  kind: AutomationTriggerKind;
  cron?: string;
  timezone?: string;
  jitter_s?: number;
  missed_run_policy?: MissedRunPolicy;
  globs?: string[];
  events?: string[];
  debounce_s?: number;
  git_events?: string[];
  secret_ref?: string;
  hmac_header?: string;
  plugin_id?: string;
  event_type?: string;
  filter?: Record<string, unknown>;
}

export interface AutomationExecutionSpec {
  model?: string;
  provider?: string;
  profile?: ModelProfile | string;
  billing_mode?: BillingMode | string;
  sandbox_backend?: string;
  sandbox_config?: Record<string, unknown>;
  sandbox_policy?: SandboxPolicy;
  approval_policy?: ApprovalPolicy;
  worktree_isolation?: WorktreeIsolationMode;
  on_approval_required?: OnApprovalRequiredPolicy;
  approval_timeout_s?: number;
  bare?: boolean;
}

export interface AutomationGuardrailsSpec {
  max_cost_usd_per_run?: number | null;
  max_cost_usd_per_day?: number | null;
  max_tokens_per_run?: number | null;
  max_turns?: number | null;
  timeout_s?: number | null;
  concurrency_policy?: ConcurrencyPolicy;
  cooldown_s?: number;
  dedup_key_template?: string;
}

export interface AutomationSinkRef {
  plugin_id: string;
  sink_id: string;
  config?: Record<string, unknown>;
}

export interface AutomationDeliverySpec {
  desktop_notification?: DesktopNotificationPolicy;
  sinks?: Array<AutomationSinkRef | string>;
}

export interface AutomationDefinition {
  id: string;
  name: string;
  description?: string;
  icon?: string;
  prompt: string;
  tags?: string[];
  trigger: AutomationTriggerSpec;
  execution?: AutomationExecutionSpec;
  guardrails?: AutomationGuardrailsSpec;
  delivery?: AutomationDeliverySpec;
}

export interface AutomationRunSummary {
  run_id: string;
  automation_id: string;
  automation_name?: string;
  workspace_root?: string;
  thread_id: string | null;
  trigger_kind: AutomationTriggerKind | string;
  dedup_key?: string | null;
  status: AutomationRunStatus;
  worktree_id?: string | null;
  worktree_path?: string | null;
  worktree_branch?: string | null;
  branch?: string | null;
  diff_files?: string[];
  diff_add?: number;
  diff_del?: number;
  cost_usd?: number | null;
  pricing_source?: PricingSource | string | null;
  total_tokens?: number | null;
  started_at?: string | null;
  finished_at?: string | null;
  error_message?: string | null;
  summary?: string | null;
  steps?: Array<Record<string, unknown>>;
}

export interface AutomationRecord {
  id: string;
  automation_id?: string;
  workspace_root: string;
  source: AutomationSource;
  name?: string;
  description?: string;
  icon?: string;
  prompt?: string;
  tags?: string[];
  enabled: boolean;
  trigger?: AutomationTriggerSpec;
  execution?: AutomationExecutionSpec;
  guardrails?: AutomationGuardrailsSpec;
  delivery?: AutomationDeliverySpec;
  definition?: AutomationDefinition;
  rel_path?: string | null;
  sha256?: string | null;
  trust_state?: AutomationTrustState | null;
  validation_error?: string | null;
  trusted_sha256?: string | null;
  granted_policy?: SandboxPolicy | null;
  trust_diff?: string | Record<string, unknown> | null;
  previous_definition?: AutomationDefinition | null;
  next_run_at?: string | null;
  last_run_at?: string | null;
  last_run?: AutomationRunSummary | null;
  daily_cost_usd?: number;
  daily_cost_date?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface AutomationStarterTemplate {
  template_id: string;
  i18n_key: string;
  icon?: string;
  name?: string;
  description?: string;
  prompt: string;
  trigger: AutomationTriggerSpec;
  execution?: AutomationExecutionSpec;
  guardrails?: AutomationGuardrailsSpec;
  delivery?: AutomationDeliverySpec;
}

export interface AutomationTriggerContribution {
  plugin_id: string;
  event_type: string;
  title?: string;
  description?: string;
  payload_schema?: Record<string, unknown>;
}

export interface AutomationSinkContribution {
  plugin_id: string;
  sink_id: string;
  title?: string;
  description?: string;
  config_schema?: Record<string, unknown>;
}

export interface DaemonStatus {
  installed: boolean;
  running: boolean;
  pid?: number | null;
  platform: string;
  service_name: string;
  server_url?: string | null;
  auto_start: boolean;
  scheduler_leader?: boolean;
  log_path?: string | null;
  error?: string | null;
}

export interface AutomationNotificationPayload {
  automation_id?: string;
  run_id?: string;
  thread_id?: string;
  trigger_kind?: string;
  status?: AutomationRunStatus;
  needs_review?: boolean;
  cost_usd?: number | null;
  pricing_source?: string | null;
  diff_add?: number;
  diff_del?: number;
  [key: string]: unknown;
}
