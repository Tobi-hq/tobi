/**
 * Security tier, execution environment, and context ring metadata/helpers for Composer.
 */
import { memo } from 'react';
import type { ApprovalPolicy, SandboxBackendInfo, SandboxPolicy } from '../../../rpc/protocol';
import type { MsgKey } from '../../i18n';
import { Icon, cx } from '../ui';

export type SecurityTier = 'readonly' | 'sandbox' | 'full';
export type ExecEnv = 'local' | 'cloud' | 'remote';
export type AgentMode = 'normal' | 'plan' | 'goal';

export function flagsToAgentMode(planMode?: boolean | null, goalMode?: boolean | null): AgentMode {
  if (planMode) return 'plan';
  if (goalMode) return 'goal';
  return 'normal';
}

export function agentModeToFlags(mode: AgentMode): { plan_mode: boolean; goal_mode: boolean } {
  if (mode === 'plan') return { plan_mode: true, goal_mode: false };
  if (mode === 'goal') return { plan_mode: false, goal_mode: true };
  return { plan_mode: false, goal_mode: false };
}

export const AGENT_MODES: {
  value: AgentMode;
  labelKey: MsgKey;
  hintKey: MsgKey;
  icon: string;
}[] = [
  {
    value: 'normal',
    labelKey: 'composer.modeNormal',
    hintKey: 'composer.modeNormalHint',
    icon: 'chat_bubble_outline',
  },
  {
    value: 'plan',
    labelKey: 'composer.modePlan',
    hintKey: 'composer.modePlanHint',
    icon: 'assignment',
  },
  {
    value: 'goal',
    labelKey: 'composer.modeGoal',
    hintKey: 'composer.modeGoalHint',
    icon: 'target',
  },
];

export interface SandboxEnforcementInfo {
  enforced?: boolean;
  backend?: string;
  isolation_level?: 'os_enforced' | 'process_job_only' | 'none' | string;
  reason?: string;
  [key: string]: unknown;
}

/** Convert a UI security tier to protocol `sandbox_policy` and `approval_policy` values. */
export function tierToPolicies(tier: SecurityTier): {
  sandbox_policy: SandboxPolicy;
  approval_policy: ApprovalPolicy;
} {
  switch (tier) {
    case 'readonly':
      return { sandbox_policy: 'read-only', approval_policy: 'always-ask' };
    case 'full':
      return { sandbox_policy: 'danger-full-access', approval_policy: 'never' };
    case 'sandbox':
    default:
      return { sandbox_policy: 'workspace-write', approval_policy: 'on-request' };
  }
}

export function policiesToTier(
  sandbox?: SandboxPolicy | null,
  approval?: ApprovalPolicy | null,
): SecurityTier {
  if (sandbox === 'read-only') return 'readonly';
  if (sandbox === 'danger-full-access') return 'full';
  if (approval === 'ask' || approval === 'always-ask') return 'readonly';
  return 'sandbox';
}

export const TIERS: {
  value: SecurityTier;
  labelKey: MsgKey;
  shortLabelKey: MsgKey;
  hintKey: MsgKey;
  icon: string;
}[] = [
  {
    value: 'readonly',
    labelKey: 'composer.tierReadonly',
    shortLabelKey: 'composer.tierReadonlyShort',
    hintKey: 'composer.tierReadonlyHint',
    icon: 'shield',
  },
  {
    value: 'sandbox',
    labelKey: 'composer.tierSandbox',
    shortLabelKey: 'composer.tierSandboxShort',
    hintKey: 'composer.tierSandboxHint',
    icon: 'bolt',
  },
  {
    value: 'full',
    labelKey: 'composer.tierFull',
    shortLabelKey: 'composer.tierFullShort',
    hintKey: 'composer.tierFullHint',
    icon: 'lock_open',
  },
];

export const ENVS: { value: ExecEnv; labelKey: MsgKey; hintKey: MsgKey; icon: string }[] = [
  { value: 'local', labelKey: 'newConv.envLocal', hintKey: 'newConv.envLocalHint', icon: 'laptop_mac' },
  { value: 'cloud', labelKey: 'newConv.envCloud', hintKey: 'newConv.envCloudHint', icon: 'cloud' },
  { value: 'remote', labelKey: 'newConv.envRemote', hintKey: 'newConv.envRemoteHint', icon: 'dns' },
];

export function getAvailableEnvs(sandboxBackends: SandboxBackendInfo[] = []) {
  const hasCloudBackend = sandboxBackends.some(
    (b) => b.backend_id !== 'local-os' && b.configured !== false,
  );
  return hasCloudBackend ? ENVS : ENVS.filter((e) => e.value !== 'cloud');
}


/** Render an icon-prefixed option row inside the security/environment popover. */
export const OptionRow = memo(function OptionRow({
  icon,
  label,
  hint,
  selected,
  onSelect,
}: {
  icon: string;
  label: string;
  hint: string;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cx(
        'flex w-full items-center justify-between gap-gutter-xs rounded px-gutter-xs py-gutter-xs text-left',
        'transition-colors duration-state-change ease-state-change hover:bg-surface-container',
        selected && 'bg-surface-container-low',
      )}
    >
      <span className="flex items-start gap-rel-related min-w-0">
        <span className="inline-flex h-5 shrink-0 items-center">
          <Icon
            name={icon}
            size={16}
            className={cx(selected ? 'text-on-surface' : 'text-on-surface-variant')}
          />
        </span>
        <span className="flex flex-col min-w-0">
          <span className="font-label text-label-md text-on-surface truncate">{label}</span>
          <span className="font-body text-body-sm text-on-surface-variant truncate">{hint}</span>
        </span>
      </span>
      {selected && <Icon name="check" size={15} className="text-on-surface shrink-0" />}
    </button>
  );
});

/** Render the circular context-window fill ring icon. */
export const ContextRingIcon = memo(function ContextRingIcon({ ratio }: { ratio: number }) {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
  const r = 6.5;
  const circ = 2 * Math.PI * r;
  const dash = clamped * circ;
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" className="-rotate-90 shrink-0" aria-hidden="true">
      <circle
        cx="9"
        cy="9"
        r={r}
        fill="none"
        stroke="currentColor"
        strokeOpacity="0.32"
        strokeWidth="1.75"
      />
      {clamped > 0 && (
        <circle
          cx="9"
          cy="9"
          r={r}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeDasharray={`${dash} ${circ}`}
          strokeLinecap="round"
        />
      )}
    </svg>
  );
});
