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
import type { ActivityEvent, PluginUiSlot, RpcMethod } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, ConfirmDialog, Icon, cx } from '../ui';
import {
  buildPluginBridgeScopePrefix,
  collectThemeTokens,
  isAllowedWebviewRpcMethod,
  resolveScopedPluginUrl,
  sanitizeActivityEvent,
} from './sandboxedWebviewHelpers';

// ---------------------------------------------------------------------------
// Re-exports & Types
// ---------------------------------------------------------------------------

export {
  buildPluginBridgeScopePrefix,
  collectThemeTokens,
  isAllowedWebviewRpcMethod,
  sanitizeActivityEvent,
};

export interface SandboxedWebviewProps {
  client: TobiRpcClient;
  pluginId: string;
  viewId: string;
  slot: PluginUiSlot;
  threadId?: string | null;
  title?: string;
  /** Sanitized coarse activity event pushed via `tobi:activity` (never code/paths/secrets). */
  activity?: ActivityEvent | null;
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
  onNotify,
  className,
  minHeight = 320,
}: SandboxedWebviewProps) {
  const { locale, t } = useI18n();
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [iframeSrc, setIframeSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [pendingExternalUrl, setPendingExternalUrl] = useState<string | null>(null);

  const mintToken = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [tokenRes, status] = await Promise.all([
        client.call('plugin.ui.token', {
          plugin_id: pluginId,
          view_id: viewId,
          thread_id: threadId ?? undefined,
        }),
        window.tobi?.getStatus?.().catch(() => undefined),
      ]);
      const resolved = resolveScopedPluginUrl(tokenRes.url, tokenRes.token, status?.endpoint);
      if (!/^https?:\/\//i.test(resolved)) {
        setError(t('pluginUi.httpHostRequired', { url: resolved }));
        setIframeSrc(null);
      } else {
        setIframeSrc(resolved);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setIframeSrc(null);
    } finally {
      setLoading(false);
    }
  }, [client, pluginId, t, threadId, viewId]);

  useEffect(() => {
    void mintToken();
  }, [mintToken]);

  const postToIframe = useCallback((payload: Record<string, unknown>) => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    // Target origin is '*' because an opaque sandbox="allow-scripts" iframe
    // has origin "null" and is already verified via source window identity.
    win.postMessage(payload, '*');
  }, []);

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

  const handleLoad = useCallback(() => {
    pushTheme();
    pushContext();
    pushActivity();
  }, [pushActivity, pushContext, pushTheme]);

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
        pushTheme();
        pushContext();
        pushActivity();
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
          window.setTimeout(() => setToast((cur) => (cur === message ? null : cur)), 4000);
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

      if (type !== 'tobi:rpc') return;

      const reqId = msg.id ?? null;
      const method = msg.method;
      const params =
        msg.params && typeof msg.params === 'object' && !Array.isArray(msg.params)
          ? (msg.params as Record<string, unknown>)
          : {};

      if (!isAllowedWebviewRpcMethod(pluginId, method)) {
        postToIframe({
          type: 'tobi:rpc:response',
          id: reqId,
          error: {
            code: -32012,
            message: `Method ${String(method)} is outside ${pluginId} bridge scope.`,
          },
        });
        return;
      }

      void client
        .call(method as RpcMethod, params as never)
        .then((result) => {
          postToIframe({ type: 'tobi:rpc:response', id: reqId, result });
        })
        .catch((e) => {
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
  }, [client, onNotify, pluginId, postToIframe, pushActivity, pushContext, pushTheme]);

  return (
    <div
      className={cx(
        'relative flex min-h-0 flex-col overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest',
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

      {loading && (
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
          style={{ minHeight }}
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
