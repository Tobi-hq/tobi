/**
 * sandboxedWebviewHelpers — pure security, theme-token collection, URL
 * scoping, and coarse activity sanitization helpers for `SandboxedWebview`.
 */
import type { ActivityEvent } from '../../../rpc/protocol';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const READ_ONLY_CORE_RPC_ALLOWLIST = new Set([
  'fs.list',
  'fs.read',
  'git.status',
  'git.diff',
  'context.inspect',
  'sandbox.session.status',
]);

const THEME_TOKEN_NAMES = [
  '--primary',
  '--on-primary',
  '--primary-container',
  '--on-primary-container',
  '--secondary',
  '--on-secondary',
  '--surface',
  '--surface-bright',
  '--surface-dim',
  '--surface-container-lowest',
  '--surface-container-low',
  '--surface-container',
  '--surface-container-high',
  '--surface-container-highest',
  '--on-surface',
  '--on-surface-variant',
  '--outline',
  '--outline-variant',
  '--hairline',
  '--error',
  '--error-container',
  '--diff-add',
  '--diff-add-bg',
  '--diff-del',
  '--diff-del-bg',
  '--status-running',
  '--ui-font-size',
  '--ui-code-font',
] as const;

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/** Compute the RPC method namespace prefix allowed for a plugin ID (`ext.<pub>.<name>.`). */
export function buildPluginBridgeScopePrefix(pluginId: string): string | null {
  const parts = pluginId.trim().split('/');
  if (parts.length !== 2 || !parts[0] || !parts[1]) return null;
  return `ext.${parts[0]}.${parts[1]}.`;
}

/** Verify whether a webview-originated RPC method is within the plugin's bridge scope. */
export function isAllowedWebviewRpcMethod(pluginId: string, method: unknown): method is string {
  if (typeof method !== 'string' || !method.trim()) return false;
  if (READ_ONLY_CORE_RPC_ALLOWLIST.has(method)) return true;
  const prefix = buildPluginBridgeScopePrefix(pluginId);
  return Boolean(prefix && method.startsWith(prefix) && method.length > prefix.length);
}

/** Read computed CSS design tokens from the host document for iframe theming. */
export function collectThemeTokens(): {
  theme: 'light' | 'dark';
  tokens: Record<string, string>;
} {
  if (typeof document === 'undefined') {
    return { theme: 'light', tokens: {} };
  }
  const root = document.documentElement;
  const style = getComputedStyle(root);
  const tokens: Record<string, string> = {};
  for (const name of THEME_TOKEN_NAMES) {
    const val = style.getPropertyValue(name).trim();
    if (val) tokens[name] = val;
  }
  return {
    theme: root.classList.contains('dark') ? 'dark' : 'light',
    tokens,
  };
}

/** Resolve a relative plugin UI path against the server HTTP origin and append its token. */
export function resolveScopedPluginUrl(
  rawUrl: string,
  token: string,
  endpoint?: string,
): string {
  let baseUrl = rawUrl;
  if (rawUrl.startsWith('/') && endpoint) {
    const httpBase = endpoint.replace(/^ws:/i, 'http:').replace(/^wss:/i, 'https:');
    try {
      const origin = new URL(httpBase).origin;
      baseUrl = `${origin}${rawUrl}`;
    } catch {
      /* keep rawUrl */
    }
  }
  if (!token) return baseUrl;
  try {
    const u = new URL(baseUrl, 'http://127.0.0.1');
    if (!u.searchParams.has('token')) {
      u.searchParams.set('token', token);
    }
    return /^https?:\/\//i.test(baseUrl) ? u.toString() : `${u.pathname}${u.search}${u.hash}`;
  } catch {
    return baseUrl;
  }
}

/** Strip sensitive fields and return only coarse agent activity telemetry. */
export function sanitizeActivityEvent(
  activity: ActivityEvent | null | undefined,
): ActivityEvent | null {
  if (!activity) return null;
  return {
    agent_state: activity.agent_state,
    tool_kind: activity.tool_kind ?? null,
    kv_hit_rate:
      typeof activity.kv_hit_rate === 'number' && Number.isFinite(activity.kv_hit_rate)
        ? activity.kv_hit_rate
        : null,
    ttl_expired: Boolean(activity.ttl_expired),
  };
}
