/**
 * SideQuestionPane — Antigravity-aligned ephemeral `/btw` side-channel chat.
 *
 * Reuses `StreamView` (compact) and `Composer` (compact) so markdown,
 * reasoning blocks, read-only tool calls, `@mentions`, and quote chips behave
 * identically to the main conversation without ever mutating the canonical
 * thread ledger or `horizon_step`.
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type {
  ProviderSummary,
  ThreadEventParams,
  TurnAttachment,
} from '../../rpc/protocol';
import { applyEvent, initialState, type StreamState } from '../state/stream';
import { useI18n } from '../i18n';
import { Composer } from './Composer';
import { StreamView } from './StreamView';
import { EmptyState, Icon, ScrollArea, cx } from './ui';

/** Ephemeral `/btw` side-question request payload passed from App/Inspector. */
export interface SideQuestionRequest {
  prefill?: string;
  autoSubmit?: boolean;
  nonce: number;
}

interface Props {
  client: TobiRpcClient;
  threadId: string;
  workspaceRoot?: string;
  active: boolean;
  providers?: ProviderSummary[];
  defaultProvider?: string;
  defaultModel?: string;
  sendShortcut?: 'enter' | 'ctrl-enter';
  vimMode?: boolean;
  request?: SideQuestionRequest | null;
  onOpenBrowser?: () => void;
  onOpenPlugins?: () => void;
}

/** Ephemeral read-only `/btw` side-channel chat pane sharing `StreamView` and `Composer`. */
export const SideQuestionPane = memo(function SideQuestionPane({
  client,
  threadId,
  workspaceRoot,
  active,
  providers = [],
  defaultProvider,
  defaultModel,
  sendShortcut = 'enter',
  vimMode = false,
  request,
  onOpenBrowser,
  onOpenPlugins,
}: Props) {
  const { t } = useI18n();
  const [stream, setStream] = useState<StreamState>(initialState);
  const [prompt, setPrompt] = useState('');
  const [running, setRunning] = useState(false);
  const [btwProvider, setBtwProvider] = useState<string | undefined>(defaultProvider);
  const [btwModel, setBtwModel] = useState<string | undefined>(defaultModel);
  const [pendingQuote, setPendingQuote] = useState<{ nonce: number; text: string } | null>(null);
  const [focusSeq, setFocusSeq] = useState(0);

  const activeBtwIdRef = useRef<string | null>(null);
  const historyRef = useRef<Record<string, unknown>[]>([]);
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const nearBottomRef = useRef(true);
  const [isScrolledUp, setIsScrolledUp] = useState(false);
  const lastHandledReqNonceRef = useRef(0);
  const providerRef = useRef(btwProvider);
  providerRef.current = btwProvider;
  const modelRef = useRef(btwModel);
  modelRef.current = btwModel;

  // Reset ephemeral state if the user switches threads; keep model synced unless customized.
  useEffect(() => {
    const activeId = activeBtwIdRef.current;
    activeBtwIdRef.current = null;
    if (activeId) {
      void client.call('context.btw.cancel', { btw_id: activeId }).catch(() => undefined);
    }
    setStream(initialState());
    setRunning(false);
    historyRef.current = [];
    setBtwProvider(defaultProvider);
    setBtwModel(defaultModel);
  }, [client, threadId]);

  useEffect(() => {
    setBtwProvider((prev) => prev ?? defaultProvider);
    setBtwModel((prev) => prev ?? defaultModel);
  }, [defaultModel, defaultProvider]);

  // Listen to live `btw.event` notifications and feed into `applyEvent`.
  useEffect(() => {
    const unsub = client.onNotification((msg) => {
      if (msg.method !== 'btw.event') return;
      const p = (msg.params ?? {}) as Record<string, unknown>;
      const btwId = typeof p.btw_id === 'string' ? p.btw_id : '';
      if (!btwId || btwId !== activeBtwIdRef.current) return;
      if (p.thread_id && p.thread_id !== threadId) return;
      const evt: ThreadEventParams = {
        thread_id: threadId,
        seq_id: typeof p.seq_id === 'number' ? p.seq_id : 1,
        replay: false,
        timestamp: typeof p.timestamp === 'string' ? p.timestamp : new Date().toISOString(),
        event: String(p.event ?? '') as ThreadEventParams['event'],
        payload:
          typeof p.payload === 'object' && p.payload !== null
            ? (p.payload as Record<string, unknown>)
            : {},
      };
      setStream((prev) => applyEvent(prev, evt));
    });
    return unsub;
  }, [client, threadId]);

  // Cancel any running side-channel request when this tab unmounts.
  useEffect(() => {
    return () => {
      const id = activeBtwIdRef.current;
      activeBtwIdRef.current = null;
      if (id) {
        void client.call('context.btw.cancel', { btw_id: id }).catch(() => undefined);
      }
    };
  }, [client]);

  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    nearBottomRef.current = true;
    setIsScrolledUp(false);
    if (smooth) {
      el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 72;
    nearBottomRef.current = nearBottom;
    setIsScrolledUp(!nearBottom && el.scrollHeight > el.clientHeight + 48);
  }, []);

  useEffect(() => {
    if (!active || !nearBottomRef.current) return;
    scrollToBottom(false);
  }, [active, scrollToBottom, stream.rows]);

  useEffect(() => {
    const content = contentRef.current;
    const el = scrollRef.current;
    if (!content || !el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => {
      if (nearBottomRef.current) {
        el.scrollTop = el.scrollHeight;
      }
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [threadId]);

  useEffect(() => {
    if (!active) return;
    const raf = requestAnimationFrame(() => setFocusSeq((n) => n + 1));
    return () => cancelAnimationFrame(raf);
  }, [active]);

  const sendSideQuestion = useCallback(
    async (atts?: TurnAttachment[], rawText?: string) => {
      const text = (rawText ?? prompt).trim();
      const hasAtts = Boolean(atts && atts.length > 0);
      if ((!text && !hasAtts) || activeBtwIdRef.current) return;

      const btwId = `btw_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
      activeBtwIdRef.current = btwId;
      if (rawText === undefined) {
        setPrompt('');
      }
      setRunning(true);
      setStream((prev) => ({
        ...prev,
        activeTurn: { turn_id: btwId, status: 'running' },
        rows: [
          ...prev.rows,
          {
            type: 'prompt',
            text,
            turnId: btwId,
            ...(hasAtts ? { attachments: atts } : {}),
          },
        ],
      }));

      try {
        const res = await client.call('context.btw', {
          thread_id: threadId,
          question: text,
          btw_id: btwId,
          history: historyRef.current,
          ...(hasAtts ? { attachments: atts } : {}),
          ...(providerRef.current ? { provider: providerRef.current } : {}),
          ...(modelRef.current ? { model: modelRef.current } : {}),
          allow_tools: true,
        });
        if (activeBtwIdRef.current === btwId && Array.isArray(res.messages)) {
          historyRef.current = [...historyRef.current, ...res.messages].slice(-40);
        }
      } catch (e) {
        if (activeBtwIdRef.current === btwId) {
          const msg = e instanceof Error ? e.message : String(e);
          setStream((prev) => {
            const hasErr = prev.rows.some(
              (r) => r.type === 'error' && r.item.turn_id === btwId,
            );
            if (hasErr) return { ...prev, activeTurn: null };
            return {
              ...prev,
              activeTurn: null,
              rows: [
                ...prev.rows,
                {
                  type: 'error',
                  item: {
                    item_id: `btw_err_${btwId}`,
                    turn_id: btwId,
                    kind: 'error',
                    status: 'completed',
                    error: { message: msg },
                  },
                },
              ],
            };
          });
        }
      } finally {
        if (activeBtwIdRef.current === btwId) {
          activeBtwIdRef.current = null;
          setRunning(false);
          setStream((prev) =>
            prev.activeTurn?.turn_id === btwId ? { ...prev, activeTurn: null } : prev,
          );
        }
      }
    },
    [client, prompt, threadId],
  );

  const handleCancel = useCallback(() => {
    const id = activeBtwIdRef.current;
    if (!id) return;
    void client.call('context.btw.cancel', { btw_id: id }).catch(() => undefined);
  }, [client]);

  const handleClear = useCallback(() => {
    const id = activeBtwIdRef.current;
    activeBtwIdRef.current = null;
    if (id) {
      void client.call('context.btw.cancel', { btw_id: id }).catch(() => undefined);
    }
    historyRef.current = [];
    setRunning(false);
    setStream(initialState());
  }, [client]);

  // Handle incoming `/btw <args>` or text-selection quote requests from Inspector/App.
  useEffect(() => {
    if (!request || !request.nonce || request.nonce === lastHandledReqNonceRef.current) return;
    lastHandledReqNonceRef.current = request.nonce;
    const prefill = request.prefill?.trim() ?? '';
    if (request.autoSubmit && prefill) {
      void sendSideQuestion(undefined, prefill);
      return;
    }
    if (prefill) {
      setPendingQuote((prev) => ({ nonce: (prev?.nonce ?? 0) + 1, text: prefill }));
    }
    setFocusSeq((n) => n + 1);
  }, [request, sendSideQuestion]);

  return (
    <div
      role="tabpanel"
      aria-label="Side Question"
      className={cx(
        'min-h-0 flex-1 flex-col bg-surface-container-lowest',
        active ? 'flex' : 'hidden',
      )}
    >
      {/* Top status bar: read-only badge + ephemeral banner + clear button */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-container-low px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="shrink-0 rounded-full border border-hairline bg-surface-container-lowest px-2 py-0 font-label text-label-sm text-on-surface-variant">
            {t('workbench.btwReadOnlyBadge')}
          </span>
          <span className="min-w-0 truncate font-body text-body-sm text-on-surface-variant">
            {t('workbench.btwBanner')}
          </span>
        </div>
        {stream.rows.length > 0 && (
          <button
            type="button"
            onClick={handleClear}
            className="shrink-0 rounded-md px-2 py-0 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            {t('workbench.btwClear')}
          </button>
        )}
      </div>

      {/* Main-style message stream */}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        <ScrollArea
          axis="y"
          viewportRef={scrollRef}
          onScroll={handleScroll}
          className="h-full"
          viewportClassName="h-full pr-inset-md"
        >
          {stream.rows.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center p-6">
              <EmptyState
                icon="chat_add_on"
                title={t('workbench.btwEmptyTitle')}
                description={t('workbench.btwEmptyDesc')}
              />
            </div>
          ) : (
            <div ref={contentRef}>
              <StreamView
                compact
                rows={stream.rows}
                client={client}
                threadId={threadId}
                running={running}
                onPin={() => undefined}
                onQuoteText={(quoted) => {
                  const clean = quoted.trim();
                  if (!clean) return;
                  setPendingQuote((prev) => ({ nonce: (prev?.nonce ?? 0) + 1, text: clean }));
                  setFocusSeq((n) => n + 1);
                }}
              />
            </div>
          )}
        </ScrollArea>
        {isScrolledUp && (
          <div className="pointer-events-none absolute bottom-3 left-1/2 z-20 -translate-x-1/2">
            <button
              type="button"
              onClick={() => scrollToBottom(true)}
              className="tobi-pill-in app-no-drag pointer-events-auto inline-flex items-center gap-1 rounded-full border border-hairline bg-surface-container-lowest/95 px-3 py-1 font-label text-label-sm text-on-surface shadow-popover backdrop-blur transition-colors hover:bg-surface-container"
            >
              <Icon name="arrow_downward" size={14} />
              <span>{t('stream.jumpToLatest')}</span>
            </button>
          </div>
        )}
      </div>

      {/* Unified Composer (compact mode: context `@`, model selector, send/stop) */}
      <div className="shrink-0 bg-surface-container-lowest px-3 pb-3 pt-1">
        <Composer
          compact
          value={prompt}
          onChange={setPrompt}
          onSend={(atts, text) => void sendSideQuestion(atts, text)}
          onCancel={handleCancel}
          running={running}
          tier="readonly"
          onTierChange={() => undefined}
          model={btwModel}
          provider={btwProvider}
          providers={providers}
          onSelectModel={(prov, mod) => {
            setBtwProvider(prov);
            setBtwModel(mod);
          }}
          placeholder={t('workbench.btwComposerPlaceholder')}
          rows={1}
          focusTrigger={focusSeq}
          pendingQuote={pendingQuote}
          vimMode={vimMode}
          sendShortcut={sendShortcut}
          client={client}
          threadId={threadId}
          workspaceRoot={workspaceRoot}
          onOpenBrowser={onOpenBrowser}
          onOpenPlugins={onOpenPlugins}
        />
      </div>
    </div>
  );
});
