/**
 * sandboxedWebviewHelpers — pure security, theme-token collection, URL
 * scoping, and coarse activity sanitization helpers for `SandboxedWebview`.
 */
import type { ActivityEvent, PluginPermissions } from '../../../rpc/protocol';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const CORE_RPC_REQUIRED_PERMISSION: Readonly<
  Record<string, 'fs_read' | 'rpc_read_thread' | 'theme_override'>
> = {
  'fs.list': 'fs_read',
  'fs.read': 'fs_read',
  'git.status': 'fs_read',
  'git.diff': 'fs_read',
  'context.inspect': 'rpc_read_thread',
  'sandbox.session.status': 'rpc_read_thread',
  'thread.list': 'rpc_read_thread',
  'thread.get': 'rpc_read_thread',
  'theme.list': 'theme_override',
  'theme.override': 'theme_override',
  'theme.clear_override': 'theme_override',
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
 *
 * Read-only thread metadata methods (`thread.list` / `thread.get`) follow narrower
 * parameter allowlists so plugins can enumerate or inspect thread summaries without
 * exposing secrets or write permissions.
 */
export function bindWebviewRpcParams(
  method: string,
  params: Record<string, unknown>,
  threadId: string | null | undefined,
  pluginId?: string | null,
): { ok: true; params: Record<string, unknown> } | { ok: false; message: string } {
  if (!Object.prototype.hasOwnProperty.call(CORE_RPC_REQUIRED_PERMISSION, method)) {
    return { ok: true, params };
  }
  if (method === 'theme.override') {
    const clean: Record<string, unknown> = params.clear
      ? { clear: true }
      : {
          tokens: params.tokens,
          replace: Boolean(params.replace),
        };
    if (pluginId && pluginId.trim()) clean.plugin_id = pluginId.trim();
    if (threadId && threadId.trim()) clean.thread_id = threadId.trim();
    return { ok: true, params: clean };
  }
  if (method === 'theme.list') {
    const clean: Record<string, unknown> = {};
    if (params.appearance === 'light' || params.appearance === 'dark') {
      clean.appearance = params.appearance;
    }
    return { ok: true, params: clean };
  }
  if (method === 'theme.clear_override') {
    const clean: Record<string, unknown> = {};
    if (pluginId && pluginId.trim()) clean.plugin_id = pluginId.trim();
    if (threadId && threadId.trim()) clean.thread_id = threadId.trim();
    return { ok: true, params: clean };
  }
  if (method === 'thread.list') {
    const clean: Record<string, unknown> = {};
    if (typeof params.limit === 'number' && Number.isFinite(params.limit)) {
      clean.limit = Math.max(1, Math.min(200, Math.floor(params.limit)));
    }
    if (typeof params.cursor === 'number' && Number.isFinite(params.cursor)) {
      clean.cursor = Math.max(0, Math.floor(params.cursor));
    } else if (typeof params.cursor === 'string' && params.cursor.trim()) {
      clean.cursor = params.cursor.trim();
    }
    if (typeof params.workspace_root === 'string' && params.workspace_root.trim()) {
      clean.workspace_root = params.workspace_root.trim();
    }
    return { ok: true, params: clean };
  }
  if (method === 'thread.get') {
    const requestedTid =
      typeof params.thread_id === 'string' && params.thread_id.trim()
        ? params.thread_id.trim()
        : threadId && threadId.trim()
          ? threadId.trim()
          : '';
    if (!requestedTid) {
      return {
        ok: false,
        message: 'Method thread.get requires a thread_id or an active host thread.',
      };
    }
    return { ok: true, params: { thread_id: requestedTid } };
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

/** Pick strictly read-only metadata summary fields for a thread record. */
function sanitizeThreadSummary(raw: unknown): Record<string, unknown> | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const rec = raw as Record<string, unknown>;
  const workspace =
    typeof rec.workspace === 'string'
      ? rec.workspace
      : typeof rec.workspace_root === 'string'
        ? rec.workspace_root
        : null;
  return {
    thread_id: typeof rec.thread_id === 'string' ? rec.thread_id : '',
    title: typeof rec.title === 'string' ? rec.title : null,
    updated_at:
      typeof rec.updated_at === 'number' || typeof rec.updated_at === 'string'
        ? rec.updated_at
        : null,
    workspace,
    workspace_root: workspace,
    project_id: typeof rec.project_id === 'string' ? rec.project_id : null,
    sandbox_backend:
      typeof rec.sandbox_backend === 'string' && rec.sandbox_backend.trim()
        ? rec.sandbox_backend
        : 'local-os',
    active_turn_id: typeof rec.active_turn_id === 'string' ? rec.active_turn_id : null,
  };
}

/**
 * Redact core RPC responses before forwarding them to a plugin WebView so
 * `thread.list` / `thread.get` never expose secrets, static prompts, or ledger contents.
 */
export function sanitizeWebviewRpcResult(method: string, result: unknown): unknown {
  if (method === 'thread.list') {
    const rec =
      result && typeof result === 'object' && !Array.isArray(result)
        ? (result as Record<string, unknown>)
        : {};
    const rawThreads = Array.isArray(rec.threads) ? rec.threads : [];
    return {
      threads: rawThreads
        .map((item) => sanitizeThreadSummary(item))
        .filter((item): item is Record<string, unknown> => item !== null && Boolean(item.thread_id)),
    };
  }
  if (method === 'thread.get') {
    return sanitizeThreadSummary(result);
  }
  return result;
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

export const WEBVIEW_NAVIGATE_THREAD_EVENT = 'tobi:webview-navigate-thread';
export const WEBVIEW_COMPOSER_INSERT_EVENT = 'tobi:webview-composer-insert';
export const WEBVIEW_THEME_OVERRIDDEN_EVENT = 'tobi:webview-theme-overridden';
export const PLUGIN_RELOADED_EVENT = 'tobi:plugin_reloaded';
export const SIDE_PANEL_OPEN_EVENT = 'tobi:side_panel:open';
export const MAX_COMPOSER_INSERT_LENGTH = 32_000;

export interface SidePanelOpenDetail {
  pluginId: string;
  viewId?: string;
  params?: Record<string, unknown>;
}

/** Open a plugin view in the right-edge `SidePanelDrawer` and forward optional `params` via `tobi:side_panel:open`. */
export function dispatchOpenSidePanel(detail: SidePanelOpenDetail): void {
  const pluginId = detail.pluginId.trim();
  if (!pluginId || typeof window === 'undefined') return;
  const viewId = detail.viewId?.trim() || undefined;
  const params =
    detail.params && typeof detail.params === 'object' && !Array.isArray(detail.params)
      ? detail.params
      : undefined;
  window.dispatchEvent(
    new CustomEvent<SidePanelOpenDetail>(SIDE_PANEL_OPEN_EVENT, {
      detail: { pluginId, viewId, params },
    }),
  );
}

/** Notify mounted `SandboxedWebview` instances for a specific plugin to perform a non-silent reload. */
export function dispatchPluginReloaded(pluginId: string): void {
  const clean = pluginId.trim();
  if (!clean || typeof window === 'undefined') return;
  window.dispatchEvent(
    new CustomEvent<{ pluginId: string }>(PLUGIN_RELOADED_EVENT, {
      detail: { pluginId: clean },
    }),
  );
}

export interface WebviewNavigateThreadDetail {
  pluginId: string;
  threadId: string;
}

export interface WebviewComposerInsertDetail {
  pluginId: string;
  text: string;
  mode: 'append' | 'replace';
}

/**
 * Merge plugin-inserted draft text into the active composer draft without
 * ever auto-sending. Defaults to `append` with smart spacing.
 */
export function mergeComposerInsertText(
  current: string,
  insertText: string,
  mode: 'append' | 'replace' = 'append',
): string {
  const bounded =
    insertText.length > MAX_COMPOSER_INSERT_LENGTH
      ? insertText.slice(0, MAX_COMPOSER_INSERT_LENGTH)
      : insertText;
  if (!bounded) return current;
  if (mode === 'replace' || !current) return bounded;
  if (/\s$/.test(current) || /^\s/.test(bounded)) {
    return `${current}${bounded}`;
  }
  return `${current} ${bounded}`;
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
