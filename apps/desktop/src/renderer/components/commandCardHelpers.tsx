/**
 * commandCardHelpers — shared canonical command aliases, icon/title lookups,
 * formatting utilities, and KPI/spec tile components for `CommandResultCard`.
 */
import { memo } from 'react';
import { type MsgKey } from '../i18n';
import { cx } from './ui';

/** Map slash-command aliases (`usage`, `bg`, `fold`, etc.) to canonical card keys. */
export function canonicalCommandKey(command: string): string {
  const c = command.trim().toLowerCase();
  if (c === 'usage' || c === 'stats') return 'cost';
  if (c === 'plugin') return 'plugins';
  if (c === 'bg') return 'tasks';
  if (c === 'fold') return 'compact';
  if (c === 'checkpoint' || c === 'undo') return 'rewind';
  return c;
}

/** Resolve the Kubai icon name for a canonical slash-command card. */
export function iconForCommand(cmd: string): string {
  switch (cmd) {
    case 'context':
      return 'analytics';
    case 'cost':
      return 'payments';
    case 'doctor':
      return 'health_and_safety';
    case 'status':
      return 'info';
    case 'skills':
      return 'auto_stories';
    case 'agents':
      return 'smart_toy';
    case 'tasks':
      return 'playlist_play';
    case 'hooks':
      return 'webhook';
    case 'sandbox':
      return 'shield';
    case 'worktree':
      return 'account_tree';
    case 'archive':
      return 'inventory_2';
    case 'pin':
    case 'unpin':
      return 'push_pin';
    case 'mcp':
      return 'dns';
    case 'plugins':
      return 'extension';
    case 'memory':
      return 'psychology';
    case 'diff':
      return 'difference';
    default:
      return 'terminal';
  }
}

export const TITLE_KEYS: Record<string, MsgKey> = {
  context: 'commandOutput.title.context',
  cost: 'commandOutput.title.cost',
  doctor: 'commandOutput.title.doctor',
  status: 'commandOutput.title.status',
  skills: 'commandOutput.title.skills',
  agents: 'commandOutput.title.agents',
  tasks: 'commandOutput.title.tasks',
  hooks: 'commandOutput.title.hooks',
  sandbox: 'commandOutput.title.sandbox',
  worktree: 'commandOutput.title.worktree',
  archive: 'commandOutput.title.archive',
  pin: 'commandOutput.title.pin',
  unpin: 'commandOutput.title.unpin',
  mcp: 'commandOutput.title.mcp',
  plugins: 'commandOutput.title.plugins',
  memory: 'commandOutput.title.memory',
  diff: 'commandOutput.title.diff',
};

/** Format token counts into compact `K` / `M` strings. */
export function formatCompact(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}K`;
  return String(Math.round(n));
}

/** Parse `key=value` tokens from plain-text command status output. */
export function parseKvTokens(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  const re = /([a-zA-Z0-9_]+)=([^\s]+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    out[m[1]] = m[2];
  }
  return out;
}


/** Compact numeric KPI tile used inside `/context` and `/cost` cards. */
export const KpiTile = memo(function KpiTile({
  label,
  value,
  title,
  tone = 'default',
}: {
  label: string;
  value: string;
  title?: string;
  tone?: 'default' | 'add';
}) {
  return (
    <div
      title={title}
      className="flex flex-col gap-1 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
    >
      <span className="truncate font-label text-label-sm text-on-surface-variant">{label}</span>
      <span
        className={cx(
          'font-code text-code-md font-medium tabular-nums',
          tone === 'add' ? 'text-diff-add' : 'text-on-surface',
        )}
      >
        {value}
      </span>
    </div>
  );
});

/** Compact key-value metadata cell used inside the `/status` card. */
export const SpecCell = memo(function SpecCell({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-col gap-1 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1 min-w-0">
      <span className="font-label text-label-sm text-on-surface-variant truncate">{label}</span>
      <span
        title={value}
        className={cx(
          'truncate text-on-surface selectable',
          mono ? 'font-code text-code-sm' : 'font-body text-body-sm',
        )}
      >
        {value}
      </span>
    </div>
  );
});
