/**
 * pluginsHelpers — shared types, capability/trust badge metadata, permission
 * summary formatting, and MCP command/env input parsers for `plugins/*`.
 */
import type {
  InstalledPluginInfo,
  MarketplacePluginDetail,
  MarketplacePluginSummary,
  PluginCapability,
  PluginPermissions,
  PluginTier,
  PluginTrustTier,
} from '../../../rpc/protocol';
import type { useI18n } from '../../i18n';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export type View = 'marketplace' | 'installed';
export type CapabilityFilter = 'all' | PluginCapability;

export interface PendingInstallTarget {
  mode: 'marketplace' | 'url' | 'local';
  plugin_id?: string;
  source?: string;
  version?: string;
  url?: string;
  local_path?: string;
  detail?: MarketplacePluginDetail | null;
  summary?: MarketplacePluginSummary | null;
}

export type TranslateFn = ReturnType<typeof useI18n>['t'];
type CapLabelKey =
  | 'plugins.capBackend'
  | 'plugins.capSandbox'
  | 'plugins.capFrontend'
  | 'plugins.capSkills'
  | 'plugins.capThemes'
  | 'plugins.capProviders'
  | 'plugins.capMcp'
  | 'plugins.capHooks';

export const CAPABILITY_META: Record<PluginCapability, { labelKey: CapLabelKey; icon: string }> = {
  backend: { labelKey: 'plugins.capBackend', icon: 'terminal' },
  sandbox: { labelKey: 'plugins.capSandbox', icon: 'deployed_code' },
  frontend: { labelKey: 'plugins.capFrontend', icon: 'widgets' },
  providers: { labelKey: 'plugins.capProviders', icon: 'hub' },
  skills: { labelKey: 'plugins.capSkills', icon: 'auto_stories' },
  themes: { labelKey: 'plugins.capThemes', icon: 'palette' },
  mcp: { labelKey: 'plugins.capMcp', icon: 'cable' },
  hooks: { labelKey: 'plugins.capHooks', icon: 'webhook' },
};

export function trustTone(tier?: PluginTrustTier): 'add' | 'running' | 'neutral' | 'del' {
  if (tier === 'official') return 'add';
  if (tier === 'verified') return 'running';
  if (tier === 'local' || tier === 'unverified') return 'del';
  return 'neutral';
}

export function trustLabel(tier: PluginTrustTier | undefined, t: TranslateFn): string {
  switch (tier) {
    case 'official':
      return t('plugins.trust.official');
    case 'verified':
      return t('plugins.trust.verified');
    case 'local':
      return t('plugins.trust.local');
    case 'unverified':
      return t('plugins.trust.unverified');
    case 'community':
    default:
      return t('plugins.trust.community');
  }
}

export function tierLabel(tier: PluginTier | undefined, t: TranslateFn): string {
  return tier === 'kernel' ? t('plugins.tier.kernel') : t('plugins.tier.stable');
}

export function describePermissions(
  perms: PluginPermissions | null | undefined,
  t: TranslateFn,
): { label: string; risky?: boolean }[] {
  if (!perms) return [];
  const rows: { label: string; risky?: boolean }[] = [];
  if (perms.fs_read) rows.push({ label: t('plugins.perm.fsRead') });
  if (perms.fs_write) rows.push({ label: t('plugins.perm.fsWrite'), risky: true });
  if (Array.isArray(perms.network_hosts) && perms.network_hosts.length > 0) {
    rows.push({
      label: t('plugins.perm.network', { hosts: perms.network_hosts.join(', ') }),
      risky: true,
    });
  }
  if (perms.spawn_subprocesses) rows.push({ label: t('plugins.perm.spawn'), risky: true });
  if (perms.sandbox_exec) rows.push({ label: t('plugins.perm.sandboxExec') });
  if (perms.rpc_read_thread) rows.push({ label: t('plugins.perm.rpcRead') });
  if (perms.rpc_write_thread) rows.push({ label: t('plugins.perm.rpcWrite'), risky: true });
  if (perms.provider_register) rows.push({ label: t('plugins.perm.providerRegister'), risky: true });
  if (perms.kernel_in_process) rows.push({ label: t('plugins.perm.kernel'), risky: true });
  return rows;
}

export function pluginDisplayId(p: InstalledPluginInfo): string {
  return p.plugin_id || p.id || p.name || 'unknown-plugin';
}

/** Normalize string or object `health` payloads into a safe Tag label & tone. */
export function formatPluginHealth(
  health: InstalledPluginInfo['health'],
  enabled: boolean,
): { label: string; tone: 'add' | 'del' | 'neutral' } | null {
  if (!health) return null;
  if (typeof health === 'string') {
    const clean = health.trim();
    if (!clean) return null;
    const tone: 'add' | 'del' | 'neutral' =
      clean === 'error'
        ? 'del'
        : enabled && (clean === 'healthy' || clean === 'ok' || clean === 'running')
          ? 'add'
          : 'neutral';
    return { label: clean, tone };
  }
  if (typeof health === 'object') {
    if (health.ok === false) {
      return { label: health.status || 'error', tone: 'del' };
    }
    if (!enabled) {
      return { label: 'disabled', tone: 'neutral' };
    }
    if (health.host_running === false) {
      return { label: 'stopped', tone: 'neutral' };
    }
    return { label: health.status || 'healthy', tone: 'add' };
  }
  return null;
}


export function splitCommandArgs(raw: string): string[] {
  const out: string[] = [];
  const re = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(raw)) !== null) {
    out.push(m[1] ?? m[2] ?? m[3]);
  }
  return out;
}

export function parseEnvInput(raw: string): Record<string, string> | null {
  const trimmed = raw.trim();
  if (!trimmed) return {};
  if (trimmed.startsWith('{')) {
    try {
      const parsed = JSON.parse(trimmed);
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return null;
      const out: Record<string, string> = {};
      for (const [k, v] of Object.entries(parsed)) {
        if (typeof k !== 'string' || !k.trim()) return null;
        out[k.trim()] = String(v ?? '');
      }
      return out;
    } catch {
      return null;
    }
  }
  const out: Record<string, string> = {};
  for (const line of trimmed.split(/\r?\n/)) {
    const clean = line.trim();
    if (!clean) continue;
    const eq = clean.indexOf('=');
    if (eq <= 0) return null;
    const key = clean.slice(0, eq).trim();
    const val = clean.slice(eq + 1).trim();
    if (!key) return null;
    out[key] = val;
  }
  return out;
}

