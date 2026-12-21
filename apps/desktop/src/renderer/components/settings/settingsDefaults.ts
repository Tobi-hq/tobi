/**
 * settingsDefaults — factory default values and automation default policy
 * resolution helpers for Tobi Desktop settings.
 */
import type {
  ConcurrencyPolicy,
  DesktopNotificationPolicy,
  MissedRunPolicy,
  OnApprovalRequiredPolicy,
  SandboxPolicy,
  WorktreeIsolationMode,
} from '../../../rpc/protocol';
import type { ResolvedAutomationDefaults, SettingValue } from './settingsTypes';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

export const DEFAULT_VALUES: Record<string, SettingValue> = {
  'ui.language': 'System',
  'ui.theme': 'System',
  'ui.font_family': 'inter',
  'ui.font_size': 14,
  'ui.code_font': 'jetbrains-mono',
  'ui.density': 'Standard',
  'ui.intelligent_ui': 'Auto',
  'ui.inline_glossary': true,
  'tools.ptc_enabled': true,
  'ui.auto_title': true,
  'ui.inspector_keep_alive_limit': 6,
  'app.startup': 'Restore last session',
  'security.default_tier': 'Sandbox Auto',
  'security.confirm_full_access': true,
  'security.allow_full_access_default': false,
  'security.llm_auto_approve': false,
  'notify.approval': true,
  'notify.error': true,
  'notify.turn_complete': false,
  'update.channel': 'Stable',
  'update.auto': true,
  'models.default': '',
  'models.subagent': 'Inherit default',
  'models.approver': 'Inherit default',
  'models.title': 'Inherit default',
  'models.effort': 'Medium',
  'context.engine': 'Standard Compaction (compact)',
  'context.fold_threshold': 70,
  'context.show_cache_hit': true,
  'context.archive_retention': 'Keep forever',
  'context.memory_enabled': true,
  'shell.preferred': 'Auto',
  'shell.custom': '',
  'shell.timeout': 120,
  'shell.path_prepend': ['~/.cargo/bin', '~/.local/bin'],
  'usage.budget_period': 'Monthly',
  'usage.budget_limit': 50,
  'usage.budget_action': 'Warn only',
  'server.transport': 'stdio',
  'server.host': '127.0.0.1',
  'server.port': 0,
  'server.remote_url': '',
  'server.allow_remote': false,
  'server.log_level': 'Info',
  'keyboard.send_shortcut': 'Enter',
  'keyboard.vim': false,
  'automations.default_sandbox_policy': 'Workspace write',
  'automations.default_worktree_isolation': 'Required',
  'automations.default_on_approval': 'Pause & notify',
  'automations.default_missed_run_policy': 'Run once on wake',
  'automations.default_max_cost_run': 1.5,
  'automations.default_max_cost_day': 5,
  'automations.default_max_turns': 25,
  'automations.default_timeout_s': 600,
  'automations.default_concurrency_policy': 'Skip if running',
  'automations.default_desktop_notification': 'Review or error',
  'automations.apply_mode': 'Merge',
  'automations.cleanup_worktree_on_apply': true,
  'advanced.acp': false,
};

const SANDBOX_POLICY_MAP: Record<string, SandboxPolicy> = {
  'Read-only': 'read-only',
  'Workspace write': 'workspace-write',
  'Full access': 'danger-full-access',
};

const WORKTREE_ISOLATION_MAP: Record<string, WorktreeIsolationMode> = {
  Required: 'required',
  Auto: 'auto',
  'No isolation': 'none',
};

const ON_APPROVAL_MAP: Record<string, OnApprovalRequiredPolicy> = {
  'Pause & notify': 'pause_and_notify',
  'Deny & continue': 'deny_and_continue',
};

const MISSED_RUN_MAP: Record<string, MissedRunPolicy> = {
  'Run once on wake': 'run_once_on_wake',
  Skip: 'skip',
};

const CONCURRENCY_MAP: Record<string, ConcurrencyPolicy> = {
  'Skip if running': 'skip_if_running',
  Queue: 'queue',
  'Cancel previous': 'cancel_previous',
};

const DESKTOP_NOTIFY_MAP: Record<string, DesktopNotificationPolicy> = {
  'Review or error': 'on_review_or_error',
  Always: 'always',
  Never: 'never',
};

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

function finiteNum(val: unknown, fallback: number): number {
  return typeof val === 'number' && Number.isFinite(val) ? val : fallback;
}

/** Resolve automation execution/guardrail defaults from a settings map. */
export function resolveAutomationDefaultsFromValues(
  values: Record<string, SettingValue>,
): ResolvedAutomationDefaults {
  return {
    sandboxPolicy:
      SANDBOX_POLICY_MAP[String(values['automations.default_sandbox_policy'] ?? '')] ??
      'workspace-write',
    worktreeIsolation:
      WORKTREE_ISOLATION_MAP[String(values['automations.default_worktree_isolation'] ?? '')] ??
      'required',
    onApproval:
      ON_APPROVAL_MAP[String(values['automations.default_on_approval'] ?? '')] ??
      'pause_and_notify',
    missedRunPolicy:
      MISSED_RUN_MAP[String(values['automations.default_missed_run_policy'] ?? '')] ??
      'run_once_on_wake',
    maxCostRun: finiteNum(values['automations.default_max_cost_run'], 1.5),
    maxCostDay: finiteNum(values['automations.default_max_cost_day'], 5),
    maxTurns: finiteNum(values['automations.default_max_turns'], 25),
    timeoutS: finiteNum(values['automations.default_timeout_s'], 600),
    concurrency:
      CONCURRENCY_MAP[String(values['automations.default_concurrency_policy'] ?? '')] ??
      'skip_if_running',
    desktopNotification:
      DESKTOP_NOTIFY_MAP[String(values['automations.default_desktop_notification'] ?? '')] ??
      'on_review_or_error',
    applyMode: values['automations.apply_mode'] === 'Patch' ? 'patch' : 'merge',
    cleanupWorktreeOnApply:
      typeof values['automations.cleanup_worktree_on_apply'] === 'boolean'
        ? values['automations.cleanup_worktree_on_apply']
        : true,
  };
}
