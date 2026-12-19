/**
 * SandboxedWebview — renders a plugin's pre-built static `ui_dist/` WebView
 * inside a strictly sandboxed `<iframe sandbox="allow-scripts">`
 * (docs/PLUGINS.md §6.3, AGENTS.md Invariant #5).
 *
 * Security boundaries:
 *   - NEVER includes `allow-same-origin` or `allow-top-navigation`.
 *   - NEVER exposes Electron IPC, Node APIs, or the master server pairing token.
 *   - Obtains a short-lived, plugin-scoped URL/token via `plugin.ui.token`.
 *   - Bridges `tobi:theme`, `tobi:context`, `tobi:rpc`, `tobi:notify`, and
 *     `tobi:open_external` (`https://` only with user confirmation).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ActivityEvent, PluginPermissions, PluginUiSlot, RpcMethod } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  registerPluginKeybinding,
  unregisterPluginKeybinding,
  unregisterPluginKeybindingsForView,
} from '../../state/keybindings';
import {
  registerPluginComposerAction,
  unregisterPluginComposerAction,
  unregisterPluginComposerActionsForView,
} from '../../state/composerActions';
import { Button, ConfirmDialog, Icon, cx } from '../ui';
import {
  MAX_COMPOSER_INSERT_LENGTH,
  PLUGIN_RELOADED_EVENT,
  WEBVIEW_COMPOSER_INSERT_EVENT,
  WEBVIEW_NAVIGATE_THREAD_EVENT,
  WEBVIEW_THEME_OVERRIDDEN_EVENT,
  bindWebviewRpcParams,
  buildPluginBridgeScopePrefix,
  collectThemeTokens,
  isAllowedWebviewRpcMethod,
  resolveScopedPluginUrl,
  sanitizeActivityEvent,
  sanitizeWebviewRpcResult,
  type WebviewComposerInsertDetail,
  type WebviewNavigateThreadDetail,
} from './sandboxedWebviewHelpers';

// ---------------------------------------------------------------------------
// Re-exports & Types
// ---------------------------------------------------------------------------

export {
  bindWebviewRpcParams,
  buildPluginBridgeScopePrefix,
  collectThemeTokens,
  isAllowedWebviewRpcMethod,
  sanitizeActivityEvent,
  sanitizeWebviewRpcResult,
};

export const WEBVIEW_RPC_TIMEOUT_MS = 30_000;
export const DEFAULT_TOKEN_REFRESH_MS = 240_000;
const TOKEN_REFRESH_BUFFER_MS = 30_000;
const MIN_TOKEN_REFRESH_MS = 10_000;

/** Computes milliseconds until the scoped WebView token should be proactively refreshed. */
export function computeTokenRefreshDelayMs(expiresAt?: string | number): number {
  if (expiresAt === undefined || expiresAt === null) return DEFAULT_TOKEN_REFRESH_MS;
  let expiresMs: number | null = null;
  if (typeof expiresAt === 'number' && Number.isFinite(expiresAt)) {
    // Support both Unix seconds (< 1e12) and Unix milliseconds (>= 1e12).
    expiresMs = expiresAt < 1e12 ? expiresAt * 1000 : expiresAt;
  } else if (typeof expiresAt === 'string') {
    const asNum = Number(expiresAt);
    if (Number.isFinite(asNum) && expiresAt.trim() !== '') {
      expiresMs = asNum < 1e12 ? asNum * 1000 : asNum;
    } else {
      const parsed = Date.parse(expiresAt);
      if (Number.isFinite(parsed)) expiresMs = parsed;
    }
  }
  if (expiresMs === null) return DEFAULT_TOKEN_REFRESH_MS;
  const remaining = expiresMs - Date.now() - TOKEN_REFRESH_BUFFER_MS;
  return Math.max(MIN_TOKEN_REFRESH_MS, Math.min(remaining, DEFAULT_TOKEN_REFRESH_MS));
}

export interface SandboxedWebviewProps {
  client: TobiRpcClient;
  pluginId: string;
  viewId: string;
  slot: PluginUiSlot;
  threadId?: string | null;
  title?: string;
  /** Sanitized coarse activity event pushed via `tobi:activity` (never code/paths/secrets). */
  activity?: ActivityEvent | null;
  /** Optional payload forwarded via `tobi:side_panel:open` (e.g. from a ToolResult card click). */
  openPayload?: { nonce: number; params?: Record<string, unknown> } | null;
  onNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
  className?: string;
  minHeight?: number;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Mounts a sandboxed plugin iframe with a scoped `postMessage` bridge. */
export function SandboxedWebview({
  client,
  pluginId,
  viewId,
  slot,
  threadId,
  title,
  activity,
  openPayload,
  onNotify,
  className,
  minHeight = 320,
}: SandboxedWebviewProps) {
  const { locale, t } = useI18n();
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const iframeLoadedRef = useRef(false);
  const pendingOpenPayloadRef = useRef<{ nonce: number; params?: Record<string, unknown> } | null>(
    null,
  );
  const lastDeliveredOpenNonceRef = useRef<number>(0);
  const permissionsRef = useRef<PluginPermissions>({});
  const threadIdRef = useRef(threadId);
  threadIdRef.current = threadId;
  const mountedRef = useRef(true);
  const mintGenRef = useRef(0);
  const iframeGenRef = useRef(0);
  const refreshTimerRef = useRef<number | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const rpcTimersRef = useRef<Set<number>>(new Set());
  const [iframeSrc, setIframeSrc] = useState<string | null>(null);
  const iframeSrcRef = useRef<string | null>(null);
  iframeSrcRef.current = iframeSrc;
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [pendingExternalUrl, setPendingExternalUrl] = useState<string | null>(null);
  const isOverlay = slot === 'workbench.overlay';
  const [overlaySize, setOverlaySize] = useState<{ width: number; height: number } | null>(null);
  const [overlayOffset, setOverlayOffset] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [overlayHitMode, setOverlayHitMode] = useState<{
    rects: Array<{ x: number; y: number; w: number; h: number }>;
    full: boolean;
  } | null>(null);
  const overlaySizeRef = useRef<{ width: number; height: number } | null>(null);
  overlaySizeRef.current = overlaySize;

  const clampOverlayOffset = useCallback(
    (x: number, y: number, size: { width: number; height: number } | null) => {
      const w = size?.width ?? 96;
      const h = size?.height ?? 96;
      const minX = Math.min(0, -(window.innerWidth - w - 16));
      const minY = Math.min(0, -(window.innerHeight - h - 16));
      return {
        x: Math.max(minX, Math.min(0, Math.round(x))),
        y: Math.max(minY, Math.min(0, Math.round(y))),
      };
    },
    [],
  );

  const clearRefreshTimer = useCallback(() => {
    if (refreshTimerRef.current !== null) {
      window.clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }
  }, []);

  const clearRpcTimers = useCallback(() => {
    for (const timerId of rpcTimersRef.current) {
      window.clearTimeout(timerId);
    }
    rpcTimersRef.current.clear();
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      mintGenRef.current += 1;
      iframeGenRef.current += 1;
      clearRefreshTimer();
      clearRpcTimers();
      unregisterPluginKeybindingsForView(pluginId, viewId);
      unregisterPluginComposerActionsForView(pluginId, viewId);
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
        toastTimerRef.current = null;
      }
    };
  }, [clearRefreshTimer, clearRpcTimers, pluginId, viewId]);

  const postToIframe = useCallback((payload: Record<string, unknown>) => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    // Target origin is '*' because an opaque sandbox="allow-scripts" iframe
    // has origin "null" and is already verified via source window identity.
    win.postMessage(payload, '*');
  }, []);

  const mintToken = useCallback(
    async (opts?: { silent?: boolean }) => {
      clearRefreshTimer();
      const gen = ++mintGenRef.current;
      const isSilent = Boolean(opts?.silent) && Boolean(iframeSrcRef.current);
      if (!isSilent) {
        setLoading(true);
        setError(null);
      }
      try {
        const [tokenRes, status] = await Promise.all([
          client.call('plugin.ui.token', {
            plugin_id: pluginId,
            view_id: viewId,
            thread_id: threadIdRef.current ?? undefined,
          }),
          window.tobi?.getStatus?.().catch(() => undefined),
        ]);
        if (!mountedRef.current || mintGenRef.current !== gen) return;
        permissionsRef.current = tokenRes.permissions ?? {};
        const resolved = resolveScopedPluginUrl(tokenRes.url, tokenRes.token, status?.endpoint);
        if (!/^https?:\/\//i.test(resolved)) {
          if (!isSilent) {
            setError(t('pluginUi.httpHostRequired', { url: resolved }));
            setIframeSrc(null);
          }
        } else {
          if (isSilent) {
            // Silent background token refresh: keep the live iframe intact and notify it.
            postToIframe({
              type: 'tobi:token_refreshed',
              url: resolved,
              expires_at: tokenRes.expires_at ?? null,
            });
          } else {
            iframeGenRef.current += 1;
            clearRpcTimers();
            setIframeSrc(resolved);
          }
          const delayMs = computeTokenRefreshDelayMs(tokenRes.expires_at);
          refreshTimerRef.current = window.setTimeout(() => {
            refreshTimerRef.current = null;
            if (mountedRef.current && mintGenRef.current === gen) {
              void mintToken({ silent: true });
            }
          }, delayMs);
        }
      } catch (e) {
        if (!mountedRef.current || mintGenRef.current !== gen) return;
        if (isSilent) {
          // Preserve the live iframe on transient refresh failure and retry later.
          refreshTimerRef.current = window.setTimeout(() => {
            refreshTimerRef.current = null;
            if (mountedRef.current && mintGenRef.current === gen) {
              void mintToken({ silent: true });
            }
          }, DEFAULT_TOKEN_REFRESH_MS);
        } else {
          setError(e instanceof Error ? e.message : String(e));
          setIframeSrc(null);
        }
      } finally {
        if (!isSilent && mountedRef.current && mintGenRef.current === gen) {
          setLoading(false);
        }
      }
    },
    [clearRefreshTimer, clearRpcTimers, client, pluginId, postToIframe, t, viewId],
  );

  useEffect(() => {
    void mintToken();
    return () => {
      mintGenRef.current += 1;
      iframeGenRef.current += 1;
      clearRefreshTimer();
      clearRpcTimers();
    };
  }, [clearRefreshTimer, clearRpcTimers, mintToken]);

  useEffect(() => {
    const onPluginReloaded = (event: Event) => {
      const detail = (event as CustomEvent<{ pluginId?: string }>).detail;
      if (detail?.pluginId === pluginId) {
        void mintToken({ silent: false });
      }
    };
    window.addEventListener(PLUGIN_RELOADED_EVENT, onPluginReloaded);
    return () => window.removeEventListener(PLUGIN_RELOADED_EVENT, onPluginReloaded);
  }, [mintToken, pluginId]);

  const pushTheme = useCallback(() => {
    const { theme, tokens } = collectThemeTokens();
    postToIframe({ type: 'tobi:theme', theme, tokens });
  }, [postToIframe]);

  const pushContext = useCallback(() => {
    const ctx = {
      thread_id: threadId ?? null,
      slot,
      view_id: viewId,
      locale,
      plugin_id: pluginId,
    };
    postToIframe({ type: 'tobi:context', context: ctx, ...ctx });
  }, [locale, pluginId, postToIframe, slot, threadId, viewId]);

  const pushActivity = useCallback(() => {
    const clean = sanitizeActivityEvent(activity);
    if (!clean) return;
    postToIframe({ type: 'tobi:activity', activity: clean, ...clean });
  }, [activity, postToIframe]);

  const flushOpenPayload = useCallback(() => {
    const pending = pendingOpenPayloadRef.current;
    if (!pending || pending.nonce === lastDeliveredOpenNonceRef.current) return;
    if (!iframeRef.current?.contentWindow) return;
    lastDeliveredOpenNonceRef.current = pending.nonce;
    pendingOpenPayloadRef.current = null;
    postToIframe({
      type: 'tobi:side_panel:open',
      plugin_id: pluginId,
      view_id: viewId,
      params: pending.params ?? {},
    });
  }, [pluginId, postToIframe, viewId]);

  const handleLoad = useCallback(() => {
    iframeLoadedRef.current = true;
    pushTheme();
    pushContext();
    pushActivity();
    flushOpenPayload();
  }, [flushOpenPayload, pushActivity, pushContext, pushTheme]);

  useEffect(() => {
    if (!openPayload || openPayload.nonce === lastDeliveredOpenNonceRef.current) return;
    pendingOpenPayloadRef.current = openPayload;
    if (iframeLoadedRef.current && iframeRef.current?.contentWindow) {
      flushOpenPayload();
    }
  }, [flushOpenPayload, openPayload]);

  useEffect(() => {
    if (iframeSrc) pushContext();
  }, [iframeSrc, pushContext]);

  useEffect(() => {
    if (iframeSrc) pushActivity();
  }, [activity, iframeSrc, pushActivity]);

  useEffect(() => {
    if (!iframeSrc || typeof MutationObserver === 'undefined') return;
    const observer = new MutationObserver(() => pushTheme());
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'style'],
    });
    return () => observer.disconnect();
  }, [iframeSrc, pushTheme]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const targetWin = iframeRef.current?.contentWindow;
      if (!targetWin || event.source !== targetWin) return;
      const data = event.data;
      if (!data || typeof data !== 'object') return;
      const msg = data as Record<string, unknown>;
      const type = msg.type;

      if (type === 'tobi:ready') {
        iframeLoadedRef.current = true;
        pushTheme();
        pushContext();
        pushActivity();
        flushOpenPayload();
        return;
      }

      if (type === 'tobi:resize' && isOverlay) {
        const rawW = typeof msg.width === 'number' && Number.isFinite(msg.width) ? msg.width : null;
        const rawH = typeof msg.height === 'number' && Number.isFinite(msg.height) ? msg.height : null;
        if (rawW !== null && rawH !== null) {
          const maxW = Math.max(0, Math.min(960, window.innerWidth - 24));
          const maxH = Math.max(0, Math.min(820, window.innerHeight - 48));
          const width = Math.max(0, Math.min(maxW, Math.round(rawW)));
          const height = Math.max(0, Math.min(maxH, Math.round(rawH)));
          const nextSize = { width, height };
          setOverlaySize((prev) =>
            prev && prev.width === width && prev.height === height ? prev : nextSize,
          );
          setOverlayOffset((prev) => clampOverlayOffset(prev.x, prev.y, nextSize));
        }
        return;
      }

      if (type === 'tobi:move' && isOverlay) {
        const dx = typeof msg.dx === 'number' && Number.isFinite(msg.dx) ? msg.dx : 0;
        const dy = typeof msg.dy === 'number' && Number.isFinite(msg.dy) ? msg.dy : 0;
        if (dx !== 0 || dy !== 0) {
          setOverlayOffset((prev) =>
            clampOverlayOffset(prev.x + dx, prev.y + dy, overlaySizeRef.current),
          );
        }
        return;
      }

      if (type === 'tobi:hit_rects' && isOverlay) {
        const rawRects = Array.isArray(msg.rects) ? msg.rects : [];
        const full = Boolean(msg.full);
        const rects: Array<{ x: number; y: number; w: number; h: number }> = [];
        for (const item of rawRects.slice(0, 32)) {
          if (!item || typeof item !== 'object') continue;
          const r = item as Record<string, unknown>;
          const x = typeof r.x === 'number' && Number.isFinite(r.x) ? Math.round(r.x) : null;
          const y = typeof r.y === 'number' && Number.isFinite(r.y) ? Math.round(r.y) : null;
          const w = typeof r.w === 'number' && Number.isFinite(r.w) ? Math.round(r.w) : null;
          const h = typeof r.h === 'number' && Number.isFinite(r.h) ? Math.round(r.h) : null;
          if (x !== null && y !== null && w !== null && h !== null && w > 0 && h > 0) {
            rects.push({ x, y, w, h });
          }
        }
        setOverlayHitMode({ rects, full });
        return;
      }

      if (type === 'tobi:notify') {
        const message = typeof msg.message === 'string' ? msg.message.trim() : '';
        const level =
          msg.level === 'success' || msg.level === 'warn' || msg.level === 'error'
            ? msg.level
            : 'info';
        if (!message) return;
        if (onNotify) {
          onNotify(message, level);
        } else {
          setToast(message);
          if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
          toastTimerRef.current = window.setTimeout(() => {
            toastTimerRef.current = null;
            setToast((cur) => (cur === message ? null : cur));
          }, 4000);
        }
        return;
      }

      if (type === 'tobi:open_external') {
        const rawUrl = typeof msg.url === 'string' ? msg.url.trim() : '';
        try {
          const parsed = new URL(rawUrl);
          if (parsed.protocol === 'https:') setPendingExternalUrl(parsed.toString());
        } catch {
          /* ignore invalid URLs */
        }
        return;
      }

      if (type === 'tobi:navigate_thread') {
        const targetThreadId = typeof msg.thread_id === 'string' ? msg.thread_id.trim() : '';
        if (targetThreadId && targetThreadId.length <= 256) {
          const detail: WebviewNavigateThreadDetail = { pluginId, threadId: targetThreadId };
          window.dispatchEvent(new CustomEvent(WEBVIEW_NAVIGATE_THREAD_EVENT, { detail }));
        }
        return;
      }

      if (type === 'tobi:composer:insert') {
        const rawText = typeof msg.text === 'string' ? msg.text : '';
        if (rawText) {
          const bounded =
            rawText.length > MAX_COMPOSER_INSERT_LENGTH
              ? rawText.slice(0, MAX_COMPOSER_INSERT_LENGTH)
              : rawText;
          const mode = msg.mode === 'replace' ? 'replace' : 'append';
          const detail: WebviewComposerInsertDetail = { pluginId, text: bounded, mode };
          window.dispatchEvent(new CustomEvent(WEBVIEW_COMPOSER_INSERT_EVENT, { detail }));
        }
        return;
      }

      if (type === 'tobi:composer:register_action') {
        const actionId = typeof msg.id === 'string' ? msg.id.trim() : '';
        const label = typeof msg.label === 'string' ? msg.label.trim() : '';
        const icon = typeof msg.icon === 'string' ? msg.icon.trim() : undefined;
        const tooltip = typeof msg.tooltip === 'string' ? msg.tooltip.trim() : undefined;
        const disabled = Boolean(msg.disabled);
        registerPluginComposerAction({
          pluginId,
          viewId,
          id: actionId,
          label,
          icon,
          tooltip,
          disabled,
          onTrigger: (draft) => {
            postToIframe({
              type: 'tobi:composer:action_triggered',
              id: actionId,
              draft,
            });
          },
        });
        return;
      }

      if (type === 'tobi:composer:unregister_action') {
        const actionId = typeof msg.id === 'string' ? msg.id.trim() : '';
        unregisterPluginComposerAction(pluginId, actionId);
        return;
      }

      if (type === 'tobi:shortcut:register') {
        const shortcutId = typeof msg.id === 'string' ? msg.id.trim() : '';
        const accelerator = typeof msg.accelerator === 'string' ? msg.accelerator.trim() : '';
        const label = typeof msg.label === 'string' ? msg.label.trim() : '';
        const scope = typeof msg.scope === 'string' ? msg.scope.trim() : undefined;
        const reg = registerPluginKeybinding({
          pluginId,
          viewId,
          id: shortcutId,
          accelerator,
          label: label || shortcutId,
          scope,
          onTrigger: () => {
            postToIframe({ type: 'tobi:shortcut:triggered', id: shortcutId });
          },
        });
        if (reg.ok) {
          postToIframe({
            type: 'tobi:shortcut:result',
            id: shortcutId,
            ok: true,
            accelerator: reg.chord,
          });
        } else {
          postToIframe({
            type: 'tobi:shortcut:result',
            id: shortcutId,
            ok: false,
            reason: reg.reason,
          });
        }
        return;
      }

      if (type === 'tobi:shortcut:unregister') {
        const shortcutId = typeof msg.id === 'string' ? msg.id.trim() : '';
        unregisterPluginKeybinding(pluginId, shortcutId);
        postToIframe({
          type: 'tobi:shortcut:result',
          id: shortcutId,
          ok: true,
          unregistered: true,
        });
        return;
      }

      if (type !== 'tobi:rpc') return;

      const reqId = msg.id ?? null;
      const method = msg.method;
      const params =
        msg.params && typeof msg.params === 'object' && !Array.isArray(msg.params)
          ? (msg.params as Record<string, unknown>)
          : {};

      if (!isAllowedWebviewRpcMethod(pluginId, method, permissionsRef.current)) {
        postToIframe({
          type: 'tobi:rpc:response',
          id: reqId,
          error: {
            code: -32012,
            message: `Method ${String(method)} is outside ${pluginId} bridge scope or permissions.`,
          },
        });
        return;
      }

      const bound = bindWebviewRpcParams(method, params, threadId, pluginId);
      if (!bound.ok) {
        postToIframe({
          type: 'tobi:rpc:response',
          id: reqId,
          error: {
            code: -32012,
            message: bound.message,
          },
        });
        return;
      }

      const rpcGen = iframeGenRef.current;
      const sourceWin = targetWin;
      let settled = false;

      const isResponseValid = () =>
        mountedRef.current &&
        iframeGenRef.current === rpcGen &&
        iframeRef.current?.contentWindow === sourceWin;

      const timerId = window.setTimeout(() => {
        rpcTimersRef.current.delete(timerId);
        if (settled || !isResponseValid()) return;
        settled = true;
        postToIframe({
          type: 'tobi:rpc:response',
          id: reqId,
          error: {
            code: -32000,
            message: `RPC request '${String(method)}' timed out after ${WEBVIEW_RPC_TIMEOUT_MS}ms`,
          },
        });
      }, WEBVIEW_RPC_TIMEOUT_MS);
      rpcTimersRef.current.add(timerId);

      void client
        .call(method as RpcMethod, bound.params as never)
        .then((result) => {
          window.clearTimeout(timerId);
          rpcTimersRef.current.delete(timerId);
          if (settled || !isResponseValid()) return;
          settled = true;
          if (method === 'theme.override' || method === 'theme.clear_override') {
            window.dispatchEvent(
              new CustomEvent(WEBVIEW_THEME_OVERRIDDEN_EVENT, {
                detail: { pluginId, method },
              }),
            );
          }
          postToIframe({
            type: 'tobi:rpc:response',
            id: reqId,
            result: sanitizeWebviewRpcResult(method, result),
          });
        })
        .catch((e) => {
          window.clearTimeout(timerId);
          rpcTimersRef.current.delete(timerId);
          if (settled || !isResponseValid()) return;
          settled = true;
          const code =
            e && typeof e === 'object' && 'code' in e && typeof (e as { code: unknown }).code === 'number'
              ? (e as { code: number }).code
              : -32603;
          const message = e instanceof Error ? e.message : String(e);
          postToIframe({ type: 'tobi:rpc:response', id: reqId, error: { code, message } });
        });
    };

    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [
    clampOverlayOffset,
    client,
    isOverlay,
    onNotify,
    pluginId,
    postToIframe,
    pushActivity,
    pushContext,
    pushTheme,
    flushOpenPayload,
    threadId,
    viewId,
  ]);

  const isFullStageOverlay = isOverlay && overlayHitMode !== null;
  const fullStageClipPath = isFullStageOverlay
    ? overlayHitMode.full
      ? undefined
      : overlayHitMode.rects.length === 0
        ? 'inset(100%)'
        : `path("${overlayHitMode.rects
            .map((r) => `M ${r.x} ${r.y} H ${r.x + r.w} V ${r.y + r.h} H ${r.x} Z`)
            .join(' ')}")`
    : undefined;
  const fullStageEmpty =
    isFullStageOverlay && !overlayHitMode.full && overlayHitMode.rects.length === 0;
  const overlayCollapsed =
    !isFullStageOverlay &&
    isOverlay &&
    overlaySize !== null &&
    (overlaySize.width === 0 || overlaySize.height === 0);

  return (
    <div
      style={
        isFullStageOverlay
          ? { clipPath: fullStageClipPath }
          : isOverlay
            ? {
                ...(overlaySize ? { width: overlaySize.width, height: overlaySize.height } : {}),
                ...(overlayOffset.x !== 0 || overlayOffset.y !== 0
                  ? { transform: `translate3d(${overlayOffset.x}px, ${overlayOffset.y}px, 0)` }
                  : {}),
              }
            : undefined
      }
      className={cx(
        isFullStageOverlay
          ? cx(
              'fixed inset-0 z-20 border-0 bg-transparent',
              fullStageEmpty ? 'pointer-events-none' : 'pointer-events-auto',
            )
          : isOverlay
            ? cx(
                'relative flex min-h-0 flex-col border-0 bg-transparent',
                overlayCollapsed ? 'pointer-events-none overflow-hidden' : 'overflow-visible',
              )
            : 'relative flex min-h-0 flex-col overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest',
        className,
      )}
    >
      {toast && (
        <div className="flex items-center justify-between gap-2 border-b border-hairline bg-surface-container-low px-3 py-1 font-body text-body-sm text-on-surface">
          <span>{toast}</span>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="text-on-surface-variant hover:text-on-surface"
            aria-label={t('pluginUi.dismissNotification')}
          >
            <Icon name="close" size={14} />
          </button>
        </div>
      )}

      {loading && !isOverlay && (
        <div className="flex items-center gap-2 p-4 font-body text-body-sm text-on-surface-variant">
          <Icon name="progress_activity" size={14} spin />
          <span>{t('pluginUi.loadingWebview')}</span>
        </div>
      )}

      {error && (
        <div className="flex flex-col items-start gap-2 p-4">
          <span className="font-body text-body-sm text-diff-del">{error}</span>
          <Button variant="secondary" size="sm" icon="refresh" onClick={() => void mintToken()}>
            {t('pluginUi.retry')}
          </Button>
        </div>
      )}

      {iframeSrc && !error && (
        <iframe
          ref={iframeRef}
          src={iframeSrc}
          title={title ?? `${pluginId} (${viewId})`}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          onLoad={handleLoad}
          style={
            isFullStageOverlay
              ? { width: '100%', height: '100%', minHeight: 0 }
              : isOverlay && overlaySize
                ? { width: overlaySize.width, height: overlaySize.height, minHeight: 0 }
                : { minHeight }
          }
          className="h-full w-full flex-1 border-0 bg-transparent"
        />
      )}

      <ConfirmDialog
        open={pendingExternalUrl !== null}
        title={t('pluginUi.openExternalTitle')}
        description={t('pluginUi.openExternalDesc', {
          pluginId,
          url: pendingExternalUrl ?? '',
        })}
        confirmLabel={t('pluginUi.openExternalConfirm')}
        cancelLabel={t('common.cancel')}
        onCancel={() => setPendingExternalUrl(null)}
        onConfirm={() => {
          const url = pendingExternalUrl;
          setPendingExternalUrl(null);
          if (url) void window.tobi?.openExternal?.(url);
        }}
      />
    </div>
  );
}
