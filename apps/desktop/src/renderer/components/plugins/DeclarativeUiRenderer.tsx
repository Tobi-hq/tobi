/**
 * DeclarativeUiRenderer — renders `PluginUiTree` v1 closed primitives
 * (docs/PLUGINS.md §6.2) using Tobi's Design Tokens.
 *
 * Pure RPC renderer component: dispatches `plugin.ui.action` and listens for
 * reactive `plugin.ui.updated` notifications over `TobiRpcClient`. Never
 * accesses Node `fs`, `child_process`, or injects raw HTML.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { PluginUiEffect, PluginUiTree } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  Button,
  DelayedSkeleton,
  EmptyState,
  Icon,
  cx,
  friendlyErrorMessage,
  useFeedback,
} from '../ui';
import { UiNodeView, collectInitialValues, normalizeRootNode } from './declarativeUiNodes';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface DeclarativeUiRendererProps {
  client: TobiRpcClient;
  pluginId: string;
  viewId: string;
  threadId?: string | null;
  /** Optional pre-seeded tree (e.g. inline `plugin_ui` ThreadItem). */
  initialTree?: PluginUiTree | null;
  /** Compact layout for `status_hud` slots. */
  compact?: boolean;
  /** Optional extra render parameters (e.g. tool call metadata for `conversation.tool_call`). */
  renderParams?: Record<string, unknown>;
  /** Called when a `chain` handler returns `handled === false` or fails to render. */
  onUnhandled?: () => void;
  /** Optional notification callback for toast/notify effects. */
  onNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
  className?: string;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a declarative `PluginUiTree` and dispatches interactive actions over RPC. */
export const DeclarativeUiRenderer = memo(function DeclarativeUiRenderer({
  client,
  pluginId,
  viewId,
  threadId,
  initialTree = null,
  compact = false,
  renderParams,
  onUnhandled,
  onNotify,
  className,
}: DeclarativeUiRendererProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const mountedRef = useRef(true);
  const loadGenRef = useRef(0);
  const scopeGenRef = useRef(0);
  const [tree, setTree] = useState<PluginUiTree | null>(initialTree);
  const [loading, setLoading] = useState<boolean>(!initialTree);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ message: string; level: string } | null>(null);
  const [values, setValues] = useState<Record<string, unknown>>(() =>
    collectInitialValues(normalizeRootNode(initialTree)),
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      loadGenRef.current += 1;
      scopeGenRef.current += 1;
    };
  }, []);

  useEffect(() => {
    scopeGenRef.current += 1;
    setBusyAction(null);
    setError(null);
    setNotice(null);
  }, [pluginId, threadId, viewId]);

  useEffect(() => {
    if (!initialTree) return;
    loadGenRef.current += 1;
    setTree(initialTree);
    setValues((prev) => ({
      ...collectInitialValues(normalizeRootNode(initialTree)),
      ...prev,
    }));
    setLoading(false);
  }, [initialTree]);

  const loadTree = useCallback(async () => {
    const gen = ++loadGenRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await client.call('plugin.ui.render', {
        plugin_id: pluginId,
        view_id: viewId,
        thread_id: threadId ?? undefined,
        params: renderParams,
      });
      if (!mountedRef.current || loadGenRef.current !== gen) return;
      const nextTree: PluginUiTree | undefined =
        res && typeof res === 'object' && res.tree && typeof res.tree === 'object'
          ? res.tree
          : res && typeof res === 'object' && ('root' in res || 'children' in res || 'nodes' in res)
            ? (res as unknown as PluginUiTree)
            : undefined;
      if (nextTree?.handled === false) onUnhandled?.();
      setTree(nextTree ?? null);
      setValues((prev) => ({
        ...collectInitialValues(normalizeRootNode(nextTree)),
        ...prev,
      }));
    } catch (e) {
      if (!mountedRef.current || loadGenRef.current !== gen) return;
      setError(e instanceof Error ? e.message : String(e));
      onUnhandled?.();
    } finally {
      if (mountedRef.current && loadGenRef.current === gen) {
        setLoading(false);
      }
    }
  }, [client, onUnhandled, pluginId, renderParams, threadId, viewId]);

  useEffect(() => {
    if (!initialTree) void loadTree();
    return () => {
      loadGenRef.current += 1;
    };
  }, [initialTree, loadTree]);

  useEffect(() => {
    return client.onThreadEvent((evt) => {
      if (evt.event !== 'plugin.ui.updated') return;
      const p = evt.payload as Record<string, unknown>;
      if (p.plugin_id !== pluginId || p.view_id !== viewId) return;
      if (threadId && evt.thread_id && evt.thread_id !== threadId) return;
      if (p.tree && typeof p.tree === 'object') {
        const nextTree = p.tree as PluginUiTree;
        setTree(nextTree);
        setValues((prev) => ({
          ...collectInitialValues(normalizeRootNode(nextTree)),
          ...prev,
        }));
      } else {
        void loadTree();
      }
    });
  }, [client, loadTree, pluginId, threadId, viewId]);

  const applyEffects = useCallback(
    (effects?: PluginUiEffect[]) => {
      if (!Array.isArray(effects)) return;
      for (const ef of effects) {
        const kind = ef.kind ?? ef.type;
        const payload = (ef.payload && typeof ef.payload === 'object' ? ef.payload : {}) as Record<
          string,
          unknown
        >;
        const message =
          typeof ef.message === 'string'
            ? ef.message
            : typeof payload.message === 'string'
              ? payload.message
              : undefined;
        const level = (ef.level ?? payload.level ?? 'info') as
          | 'info'
          | 'success'
          | 'warn'
          | 'error';
        const url =
          typeof ef.url === 'string'
            ? ef.url
            : typeof payload.url === 'string'
              ? payload.url
              : undefined;
        if ((kind === 'notify' || kind === 'toast') && message) {
          if (onNotify) onNotify(message, level);
          else if (level === 'info' || level === 'success') toast(message, { tone: level });
          else setNotice({ message, level });
        } else if (kind === 'open_external' && url) {
          if (/^https:\/\//i.test(url)) void window.tobi?.openExternal?.(url);
        } else if (kind === 'refresh') {
          void loadTree();
        }
      }
    },
    [loadTree, onNotify, toast],
  );

  const dispatchAction = useCallback(
    async (actionId: string, overrideValues?: Record<string, unknown>) => {
      if (!actionId) return;
      const scopeGen = scopeGenRef.current;
      setBusyAction(actionId);
      setError(null);
      const nextValues = overrideValues ? { ...values, ...overrideValues } : values;
      try {
        const res = await client.call('plugin.ui.action', {
          plugin_id: pluginId,
          view_id: viewId,
          action_id: actionId,
          values: nextValues,
          thread_id: threadId ?? undefined,
        });
        if (!mountedRef.current || scopeGenRef.current !== scopeGen) return;
        if (res.tree) {
          setTree(res.tree);
          setValues((prev) => ({
            ...collectInitialValues(normalizeRootNode(res.tree)),
            ...prev,
          }));
        }
        applyEffects(res.effects);
      } catch (e) {
        if (!mountedRef.current || scopeGenRef.current !== scopeGen) return;
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (mountedRef.current && scopeGenRef.current === scopeGen) {
          setBusyAction(null);
        }
      }
    },
    [applyEffects, client, pluginId, threadId, values, viewId],
  );

  const rootNode = useMemo(() => normalizeRootNode(tree), [tree]);

  if (tree?.handled === false) return null;
  if (loading && !rootNode) {
    return <DelayedSkeleton loading rows={5} variant="panel" className={className} />;
  }
  if (error && !rootNode) {
    const friendly = friendlyErrorMessage(error, {
      loadFailedTitle: t('common.loadFailedTitle'),
      connectionLostDesc: t('common.connectionLostDesc'),
      timeoutDesc: t('common.timeoutDesc'),
      genericDesc: t('common.genericLoadErrorDesc'),
    });
    return (
      <div className={className}>
        <EmptyState
          size={compact ? 'card' : 'page'}
          icon="error_outline"
          title={friendly.title}
          description={compact ? undefined : friendly.description}
          details={compact ? undefined : friendly.details}
          detailsLabel={t('stream.details')}
          action={
            <Button
              variant={compact ? 'ghost' : 'secondary'}
              size="sm"
              icon="refresh"
              spinIcon
              loading={loading}
              onClick={() => void loadTree()}
            >
              {t('common.retry')}
            </Button>
          }
        />
      </div>
    );
  }
  if (!rootNode) {
    return compact ? null : (
      <EmptyState
        icon="widgets"
        title={t('pluginUi.emptyTitle')}
        description={t('pluginUi.emptyDesc', { pluginId, viewId })}
      />
    );
  }

  return (
    <div className={cx('flex flex-col gap-2', className)}>
      {error && (
        <div className="flex items-center justify-between gap-2 rounded border border-hairline bg-diff-del-bg px-2 py-1 font-body text-body-sm text-diff-del">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="text-on-surface-variant hover:text-on-surface"
            aria-label={t('pluginUi.dismissError')}
          >
            <Icon name="close" size={14} />
          </button>
        </div>
      )}
      {notice && (
        <div className="flex items-center justify-between gap-2 rounded border border-hairline bg-surface-container-low px-2 py-1 font-body text-body-sm text-on-surface">
          <span>{notice.message}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="text-on-surface-variant hover:text-on-surface"
            aria-label={t('pluginUi.dismissNotice')}
          >
            <Icon name="close" size={14} />
          </button>
        </div>
      )}
      <UiNodeView
        node={rootNode}
        values={values}
        busyAction={busyAction}
        compact={compact}
        onValueChange={(key, val, actionId) => {
          setValues((prev) => ({ ...prev, [key]: val }));
          if (actionId) void dispatchAction(actionId, { [key]: val });
        }}
        onAction={(actionId) => void dispatchAction(actionId)}
      />
    </div>
  );
});
