/**
 * TelemetryTraceExport — Pure-RPC "Export Diagnostic Trace" action strip
 * inside `TelemetryDrawer`, invoking `trace.export` and downloading a browser
 * `Blob` in JSON or Markdown format.
 */
import { useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import { Icon, useFeedback } from '../ui';

type TraceFormat = 'json' | 'markdown';

function triggerBrowserBlobDownload(content: string, filename: string, mimeType: string): void {
  if (typeof document === 'undefined' || typeof URL === 'undefined') return;
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Compact JSON / Markdown diagnostic trace export row for `TelemetryDrawer`. */
export function TelemetryTraceExport({
  client,
  threadId,
}: {
  client: TobiRpcClient;
  threadId: string;
}) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [busyFormat, setBusyFormat] = useState<TraceFormat | null>(null);

  const exportTrace = async (format: TraceFormat) => {
    if (busyFormat) return;
    setBusyFormat(format);
    try {
      const res = (await client.call(
        'trace.export' as never,
        { thread_id: threadId, format } as never,
      )) as { content?: string };
      const content = typeof res?.content === 'string' ? res.content : '';
      if (!content) {
        throw new Error('empty trace payload');
      }
      const ext = format === 'markdown' ? 'md' : 'json';
      const mime =
        format === 'markdown'
          ? 'text/markdown;charset=utf-8'
          : 'application/json;charset=utf-8';
      const shortId = threadId.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 16) || 'thread';
      triggerBrowserBlobDownload(content, `tobi-trace-${shortId}.${ext}`, mime);
      toast(
        t('workbench.exportTraceSuccess' as MsgKey, {
          format: format === 'markdown' ? 'Markdown' : 'JSON',
        } as never),
        { tone: 'success' },
      );
    } catch (e) {
      toast(
        t('workbench.exportTraceError' as MsgKey, {
          error: e instanceof Error ? e.message : String(e),
        } as never),
        { tone: 'error' },
      );
    } finally {
      setBusyFormat(null);
    }
  };

  return (
    <section className="border-t border-hairline pt-inset-sm flex items-center justify-between gap-rel-related">
      <div className="flex items-center gap-rel-related min-w-0">
        <Icon name="download" size={14} className="shrink-0 text-on-surface-variant" />
        <span className="truncate font-label text-label-sm text-on-surface-variant">
          {t('workbench.exportTrace' as MsgKey)}
        </span>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          disabled={busyFormat !== null}
          onClick={() => void exportTrace('json')}
          className="inline-flex h-6 items-center gap-1 rounded border border-hairline bg-surface-container-low px-2 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container disabled:opacity-50"
        >
          {busyFormat === 'json' && <Icon name="progress_activity" size={12} spin />}
          <span>{t('workbench.exportTraceJson' as MsgKey)}</span>
        </button>
        <button
          type="button"
          disabled={busyFormat !== null}
          onClick={() => void exportTrace('markdown')}
          className="inline-flex h-6 items-center gap-1 rounded border border-hairline bg-surface-container-low px-2 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container disabled:opacity-50"
        >
          {busyFormat === 'markdown' && <Icon name="progress_activity" size={12} spin />}
          <span>{t('workbench.exportTraceMarkdown' as MsgKey)}</span>
        </button>
      </div>
    </section>
  );
}
