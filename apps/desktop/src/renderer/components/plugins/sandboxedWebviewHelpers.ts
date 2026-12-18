/**
 * sandboxedWebviewHelpers — pure security, theme-token collection, URL
 * scoping, and coarse activity sanitization helpers for `SandboxedWebview`.
 */
import type { ActivityEvent, PluginPermissions } from '../../../rpc/protocol';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const CORE_RPC_REQUIRED_PERMISSION: Readonly<Record<string, 'fs_read' | 'rpc_read_thread'>> = {
  'fs.list': 'fs_read',
  'fs.read': 'fs_read',
  'git.status': 'fs_read',
  'git.diff': 'fs_read',
  'context.inspect': 'rpc_read_thread',
  'sandbox.session.status': 'rpc_read_thread',
};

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

/** Verify whether a webview-originated RPC method is within the plugin's bridge scope and permissions. */
export function isAllowedWebviewRpcMethod(
  pluginId: string,
  method: unknown,
  permissions?: PluginPermissions | null,
): method is string {
  if (typeof method !== 'string' || !method.trim()) return false;
  if (Object.prototype.hasOwnProperty.call(CORE_RPC_REQUIRED_PERMISSION, method)) {
    const required = CORE_RPC_REQUIRED_PERMISSION[method];
    return Boolean(permissions && permissions[required] === true);
  }
  const prefix = buildPluginBridgeScopePrefix(pluginId);
  return Boolean(prefix && method.startsWith(prefix) && method.length > prefix.length);
}

/**
 * Bind host-owned thread context onto core workspace/thread RPC calls from a WebView,
 * stripping untrusted `workspace_root` / `thread_id` supplied by the iframe.
 */
export function bindWebviewRpcParams(
  method: string,
  params: Record<string, unknown>,
  threadId: string | null | undefined,
): { ok: true; params: Record<string, unknown> } | { ok: false; message: string } {
  if (!Object.prototype.hasOwnProperty.call(CORE_RPC_REQUIRED_PERMISSION, method)) {
    return { ok: true, params };
  }
  if (!threadId || !threadId.trim()) {
    return {
      ok: false,
      message: `Method ${method} requires an active host thread.`,
    };
  }
  const { workspace_root: _ignoredWs, thread_id: _ignoredTid, ...rest } = params;
  return {
    ok: true,
    params: { ...rest, thread_id: threadId },
  };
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
    const encodedPrefix = `/plugin-ui/${encodeURIComponent(token)}/`;
    const rawPrefix = `/plugin-ui/${token}/`;
    const hasPathToken = u.pathname.startsWith(rawPrefix) || u.pathname.startsWith(encodedPrefix);
    if (!hasPathToken && !u.searchParams.has('token')) {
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
