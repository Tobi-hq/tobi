/**
 * IntelligentWidgetCard — renders an offline, strictly sandboxed interactive
 * HTML/SVG/JS widget (`<iframe sandbox="allow-scripts">`) inline inside the
 * conversation stream or full-width inside the right-hand Inspector.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { WidgetPayload } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { collectThemeTokens } from '../plugins/sandboxedWebviewHelpers';
import { Icon, cx } from '../ui';
import {
  buildExportableWidgetHtml,
  buildWidgetSrcDoc,
  buildWidgetThemePayload,
} from './widgetSandboxHtml';

export interface IntelligentWidgetCardProps {
  widget: WidgetPayload;
  mode?: 'inline' | 'inspector';
  onOpenInInspector?: (widget: WidgetPayload) => void;
  onSendWidgetPrompt?: (text: string) => void;
}

const MIN_INLINE_HEIGHT = 140;
const MAX_INLINE_HEIGHT = 720;

/** Sandboxed interactive HTML/SVG/JS widget card with live theme sync and prompt bridge. */
export const IntelligentWidgetCard = memo(function IntelligentWidgetCard({
  widget,
  mode = 'inline',
  onOpenInInspector,
  onSendWidgetPrompt,
}: IntelligentWidgetCardProps) {
  const { t } = useI18n();
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [expandSeq, setExpandSeq] = useState(0);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  const initialHeight = useMemo(() => {
    const raw = widget.height;
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      return Math.max(MIN_INLINE_HEIGHT, Math.min(MAX_INLINE_HEIGHT, Math.round(raw)));
    }
    return 320;
  }, [widget.height]);

  const [height, setHeight] = useState<number>(initialHeight);

  const srcDoc = useMemo(() => {
    const { theme, tokens } = collectThemeTokens();
    return buildWidgetSrcDoc({
      widgetId: widget.widget_id,
      html: widget.html,
      theme,
      tokens,
    });
    // Re-sample live theme tokens on mount, widget change, or re-expand without reloading while mounted.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [widget.html, widget.widget_id, expandSeq]);

  const pushLiveTheme = useCallback(() => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    const { theme, tokens } = collectThemeTokens();
    const mapped = buildWidgetThemePayload(theme, tokens);
    // Sandbox="allow-scripts" iframes have opaque "null" origin; identity is verified by window ref.
    win.postMessage({ type: 'tobi:theme', ...mapped }, '*');
  }, []);

  const useElectronWidgetProtocol = typeof window !== 'undefined' && Boolean(window.tobi);

  const pushWidgetDoc = useCallback(() => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    const { theme, tokens } = collectThemeTokens();
    const freshDoc = buildWidgetSrcDoc({
      widgetId: widget.widget_id,
      html: widget.html,
      theme,
      tokens,
    });
    win.postMessage(
      { type: 'tobi:widget:render', widgetId: widget.widget_id, html: freshDoc },
      '*',
    );
  }, [widget.html, widget.widget_id]);

  const handleIframeLoad = useCallback(() => {
    if (useElectronWidgetProtocol) {
      pushWidgetDoc();
      pushLiveTheme();
    } else {
      pushLiveTheme();
    }
  }, [pushLiveTheme, pushWidgetDoc, useElectronWidgetProtocol]);

  useEffect(() => {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return undefined;
    const obs = new MutationObserver(() => pushLiveTheme());
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'style', 'data-theme'],
    });
    return () => obs.disconnect();
  }, [pushLiveTheme]);

  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      if (ev.source !== iframeRef.current?.contentWindow) return;
      const d = ev.data as Record<string, unknown> | null;
      if (!d || typeof d !== 'object') return;
      if (d.type === 'tobi:widget:ready') {
        pushWidgetDoc();
        return;
      }
      if (d.widgetId !== widget.widget_id) return;

      if (d.type === 'tobi:widget:resize' && typeof d.height === 'number' && Number.isFinite(d.height)) {
        const clamped = Math.max(MIN_INLINE_HEIGHT, Math.min(MAX_INLINE_HEIGHT, Math.ceil(d.height)));
        setHeight((prev) => (Math.abs(prev - clamped) >= 2 ? clamped : prev));
        return;
      }

      if (d.type === 'tobi:widget:send_prompt' && typeof d.text === 'string') {
        const text = d.text.trim();
        if (text && text.length <= 4000) {
          onSendWidgetPrompt?.(text);
        }
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [onSendWidgetPrompt, pushWidgetDoc, widget.widget_id]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const handleCopy = useCallback(() => {
    void navigator.clipboard?.writeText(widget.html);
    setCopied(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => {
      setCopied(false);
      copyTimerRef.current = null;
    }, 1500);
  }, [widget.html]);

  const handleExport = useCallback(() => {
    const { theme, tokens } = collectThemeTokens();
    const doc = buildExportableWidgetHtml({
      title: widget.title,
      html: widget.html,
      theme,
      tokens,
    });
    const blob = new Blob([doc], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const slug = widget.title
      .toLowerCase()
      .replace(/[^a-z0-9\u4e00-\u9fa5_-]+/gi, '-')
      .replace(/^-+|-+$/g, '') || 'widget';
    a.href = url;
    a.download = `${slug}.html`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }, [widget.html, widget.title]);

  const isInspector = mode === 'inspector';

  return (
    <div
      className={cx(
        'overflow-hidden rounded-xl border border-hairline bg-surface-container-low/50',
        isInspector && 'flex min-h-0 flex-1 flex-col rounded-none border-0 bg-surface-container-lowest',
      )}
    >
      <div className="flex items-center justify-between gap-2 border-b border-hairline/70 bg-surface-container-low/80 px-4 py-2">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <Icon name="auto_awesome" size={15} className="shrink-0 text-primary" />
          <span className="truncate font-label text-label-md text-on-surface">{widget.title}</span>
          <span className="shrink-0 rounded-md border border-hairline bg-surface-container px-2 py-0 font-label text-label-sm text-on-surface-variant">
            {t('widget.badge')}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {!isInspector && onOpenInInspector && (
            <button
              type="button"
              onClick={() => onOpenInInspector(widget)}
              aria-label={t('widget.openInInspector')}
              title={t('widget.openInInspector')}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="open_in_new" size={14} />
            </button>
          )}
          <button
            type="button"
            onClick={handleCopy}
            aria-label={copied ? t('widget.copiedHtml') : t('widget.copyHtml')}
            title={copied ? t('widget.copiedHtml') : t('widget.copyHtml')}
            className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name={copied ? 'check' : 'content_copy'} size={14} />
          </button>
          <button
            type="button"
            onClick={handleExport}
            aria-label={t('widget.exportHtml')}
            title={t('widget.exportHtml')}
            className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="download" size={14} />
          </button>
          {!isInspector && (
            <button
              type="button"
              onClick={() => {
                setCollapsed((v) => {
                  if (v) setExpandSeq((s) => s + 1);
                  return !v;
                });
              }}
              aria-label={collapsed ? t('widget.expand') : t('widget.collapse')}
              title={collapsed ? t('widget.expand') : t('widget.collapse')}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name={collapsed ? 'expand_less' : 'expand_more'} size={15} />
            </button>
          )}
        </div>
      </div>

      {!collapsed && (
        <div className={cx('w-full bg-surface-container-lowest', isInspector && 'min-h-0 flex-1')}>
          <iframe
            key={widget.widget_id}
            ref={iframeRef}
            title={widget.title}
            sandbox="allow-scripts"
            referrerPolicy="no-referrer"
            src={
              useElectronWidgetProtocol
                ? `tobi-widget://sandbox/${encodeURIComponent(widget.widget_id)}`
                : undefined
            }
            srcDoc={useElectronWidgetProtocol ? undefined : srcDoc}
            onLoad={handleIframeLoad}
            style={isInspector ? undefined : { height: `${height}px` }}
            className={cx(
              'block w-full border-0 bg-transparent',
              isInspector && 'h-full min-h-[420px]',
            )}
          />
        </div>
      )}
    </div>
  );
});
