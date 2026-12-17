/**
 * Non-tool `StreamRow` dispatcher (`folded`, `plugin_ui`, `approval`, `error`,
 * `command_output`, `notice`, `assistant`).
 */
import { memo, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { WidgetPayload } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import type { StreamRow } from '../../state/stream';
import { CommandResultCard } from '../CommandResultCard';
import { FoldedChip } from '../FoldedChip';
import { DeclarativeUiRenderer } from '../plugins/DeclarativeUiRenderer';
import { SandboxedWebview } from '../plugins/SandboxedWebview';
import { Icon } from '../ui';
import { AssistantMessage } from './AssistantMessage';
import { IntelligentWidgetCard } from './IntelligentWidgetCard';

/** Renders a selectable error banner with a one-click copy action. */
function ErrorRowBanner({
  message,
  code,
}: {
  message: string;
  code?: string | number;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  const fullText = code !== undefined ? `Error · ${message} (${code})` : `Error · ${message}`;

  const handleCopy = () => {
    void navigator.clipboard?.writeText(fullText);
    setCopied(true);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      setCopied(false);
      timerRef.current = null;
    }, 1500);
  };

  return (
    <div className="flex items-start gap-rel-related rounded border border-hairline bg-diff-del-bg px-inset-sm py-inset-xs">
      <span className="inline-flex h-5 shrink-0 items-center">
        <Icon name="error" size={15} className="text-diff-del" />
      </span>
      <span className="min-w-0 flex-1 font-body text-body-sm text-on-surface selectable break-words">
        <span className="font-label text-label-sm text-diff-del">Error · </span>
        {message}
        {code !== undefined && (
          <span className="font-code text-code-sm text-on-surface-variant"> ({code})</span>
        )}
      </span>
      <button
        type="button"
        onClick={handleCopy}
        aria-label={t('stream.copy')}
        title={t('stream.copy')}
        className="ml-2 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
      >
        <Icon name={copied ? 'check' : 'content_copy'} size={14} />
      </button>
    </div>
  );
}

/** Renders a single non-tool `StreamRow` entry. */
export const StreamRowView = memo(function StreamRowView({
  row,
  client,
  threadId,
  onPin,
  onDismissCommandOutput,
  onRunCommand,
  onOpenWidget,
  onSendWidgetPrompt,
}: {
  row: StreamRow;
  client: TobiRpcClient;
  threadId: string;
  onPin: (segmentId: string, pinned: boolean) => void;
  onDismissCommandOutput?: (id: string) => void;
  onRunCommand?: (rawCmd: string) => void;
  onOpenWidget?: (widget: WidgetPayload) => void;
  onSendWidgetPrompt?: (text: string) => void;
}) {
  const { t } = useI18n();
  switch (row.type) {
    case 'folded':
      return (
        <FoldedChip item={row.item} client={client} threadId={threadId} onPin={onPin} />
      );

    case 'telemetry':
      return null;

    case 'plugin_ui':
      return (
        <div className="flex flex-col gap-gutter-xs rounded-lg border border-hairline bg-surface-container-low/60 p-gutter-sm">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1 min-w-0">
              <Icon name="widgets" size={15} className="text-on-surface-variant shrink-0" />
              <span className="font-title text-title-sm text-on-surface truncate">
                {row.item.title ?? row.item.view_id}
              </span>
            </div>
            <span className="font-code text-code-sm text-on-surface-variant shrink-0">
              {row.item.plugin_id}
            </span>
          </div>
          {row.item.layer === 'webview' ? (
            <SandboxedWebview
              client={client}
              pluginId={row.item.plugin_id}
              viewId={row.item.view_id}
              slot="thread_item"
              threadId={threadId}
              title={row.item.title ?? row.item.view_id}
              minHeight={240}
            />
          ) : (
            <DeclarativeUiRenderer
              client={client}
              pluginId={row.item.plugin_id}
              viewId={row.item.view_id}
              threadId={threadId}
              initialTree={row.item.tree ?? null}
            />
          )}
        </div>
      );

    case 'widget':
      return (
        <IntelligentWidgetCard
          widget={row.item.widget}
          onOpenInInspector={onOpenWidget}
          onSendWidgetPrompt={onSendWidgetPrompt}
        />
      );

    case 'approval':
      return (
        <div className="flex items-center gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs">
          <Icon name="shield" size={15} className="text-on-surface-variant" />
          <span className="font-body text-body-sm text-on-surface">
            Approval requested for{' '}
            <code className="rounded-sm bg-surface-container px-gutter-2xs font-code text-code-sm">
              {row.approval.tool_name}
            </code>{' '}
            — resolve in the dialog.
          </span>
        </div>
      );

    case 'error':
      return <ErrorRowBanner message={row.item.error.message} code={row.item.error.code} />;

    case 'command_output':
      return (
        <CommandResultCard
          command={row.command}
          text={row.text}
          data={row.data}
          onPin={onPin}
          onRunCommand={onRunCommand}
          onDismiss={onDismissCommandOutput ? () => onDismissCommandOutput(row.id) : undefined}
        />
      );

    case 'notice':
      return (
        <div className="flex items-center gap-gutter-xs rounded bg-surface-container-low px-gutter-sm py-gutter-2xs">
          <Icon
            name={row.level === 'warn' ? 'warning' : 'info'}
            size={14}
            className="text-on-surface-variant"
          />
          <span className="font-body text-body-sm text-on-surface-variant selectable">
            {row.noticeKey ? t(row.noticeKey) : row.text}
          </span>
        </div>
      );

    case 'assistant':
      return (
        <AssistantMessage
          text={row.item.text ?? ''}
          reasoning={row.item.reasoning}
          streaming={row.item.status === 'delta'}
        />
      );

    default:
      return null;
  }
});
