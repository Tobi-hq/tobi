/**
 * ShellTaskCard — background shell process card with status tag, expandable
 * live log viewer, stdin input bar, and kill button inside `TasksPane`.
 */
import { useState } from 'react';
import type { BackgroundTaskRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, IconButton, MiddleTruncate, OverflowTooltip, ScrollArea, Tag, cx } from '../ui';

const LONG_COMMAND_CHARS = 96;

/** Resolve semantic Tag tone for a task or subagent status string. */
export function taskStatusTone(status: string): 'add' | 'del' | 'neutral' {
  if (status === 'completed') return 'add';
  if (status === 'failed' || status === 'killed' || status === 'cancelled') return 'del';
  return 'neutral';
}

/** Card displaying a single background shell process with collapsible command, logs & stdin controls. */
export function ShellTaskCard({
  task: tk,
  expanded,
  busy,
  logsText,
  logsBusy,
  stdinDraft,
  onToggleLogs,
  onRefreshLogs,
  onKill,
  onStdinChange,
  onSendStdin,
}: {
  task: BackgroundTaskRecord;
  expanded: boolean;
  busy: boolean;
  logsText?: string;
  logsBusy: boolean;
  stdinDraft: string;
  onToggleLogs: () => void;
  onRefreshLogs: () => void;
  onKill: () => void;
  onStdinChange: (next: string) => void;
  onSendStdin: () => void;
}) {
  const { t } = useI18n();
  const [commandExpanded, setCommandExpanded] = useState(false);
  const [copiedCmd, setCopiedCmd] = useState(false);
  const isRunning = tk.status === 'running';
  const rawCommand = tk.command || '';
  const isLongCommand = rawCommand.length > LONG_COMMAND_CHARS || rawCommand.includes('\n');

  const copyCommand = () => {
    if (!rawCommand) return;
    void navigator.clipboard?.writeText(rawCommand);
    setCopiedCmd(true);
    window.setTimeout(() => setCopiedCmd(false), 1200);
  };

  return (
    <div className="flex flex-col gap-2 rounded-xl bg-surface-container-low/70 p-3 transition-colors">
      {/* Row 1: Fixed corners — title/label top-left, status top-right */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {isRunning ? (
            <Icon name="progress_activity" size={14} spin className="shrink-0 text-status-running" />
          ) : (
            <Icon
              name={tk.status === 'completed' ? 'check_circle' : 'cancel'}
              size={14}
              className={cx(
                'shrink-0',
                tk.status === 'completed' ? 'text-diff-add' : 'text-diff-del',
              )}
            />
          )}
          {tk.label ? (
            <OverflowTooltip
              text={tk.label}
              className="min-w-0 flex-1 font-label text-label-md font-medium text-on-surface"
            />
          ) : (
            <MiddleTruncate
              text={tk.task_id}
              mode="id"
              className="min-w-0 flex-1 font-code text-code-sm font-medium text-on-surface"
            />
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {tk.is_daemon && <Tag tone="neutral">{t('tasks.daemonBadge')}</Tag>}
          <Tag tone={taskStatusTone(tk.status)}>{tk.status}</Tag>
        </div>
      </div>

      {/* Row 2: Command block — long commands collapse by default to save vertical space */}
      <div className="flex items-start gap-1 rounded-lg bg-surface-container-lowest/90 px-2 py-1">
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <code
            data-command-collapsed={isLongCommand && !commandExpanded ? 'true' : 'false'}
            className={cx(
              'font-code text-code-sm text-on-surface [overflow-wrap:anywhere] selectable',
              isLongCommand && !commandExpanded ? 'line-clamp-2' : 'whitespace-pre-wrap',
            )}
          >
            {rawCommand}
          </code>
          {isLongCommand && (
            <button
              type="button"
              aria-expanded={commandExpanded}
              onClick={() => setCommandExpanded((v) => !v)}
              className="inline-flex w-fit items-center gap-1 font-label text-label-sm text-primary hover:underline"
            >
              <Icon name={commandExpanded ? 'expand_less' : 'expand_more'} size={13} />
              <span>{commandExpanded ? t('tasks.collapseCommand') : t('tasks.expandCommand')}</span>
            </button>
          )}
        </div>
        <IconButton
          icon={copiedCmd ? 'check' : 'content_copy'}
          size={13}
          label={copiedCmd ? t('commandOutput.copied') : t('commandOutput.copy')}
          onClick={copyCommand}
          className="shrink-0"
        />
      </div>

      {/* Row 3: Fixed footer — ID/PID/duration bottom-left, actions bottom-right */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 font-code text-code-sm text-on-surface-variant tabular-nums">
          {tk.label && (
            <MiddleTruncate text={tk.task_id} mode="id" className="max-w-[120px]" />
          )}
          {tk.pid != null && <span className="whitespace-nowrap">PID {tk.pid}</span>}
          {typeof tk.duration_s === 'number' && (
            <span className="whitespace-nowrap">{tk.duration_s.toFixed(1)}s</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
            icon="article"
            onClick={onToggleLogs}
            className="h-7 px-2 text-label-sm"
          >
            {expanded ? t('tasks.hideLogs') : t('tasks.viewLogs')}
          </Button>
          {isRunning && (
            <Button
              size="sm"
              variant="danger"
              icon="stop_circle"
              loading={busy}
              onClick={onKill}
              className="h-7 px-2 text-label-sm"
            >
              {t('tasks.stop')}
            </Button>
          )}
        </div>
      </div>

      {expanded && (
        <div className="flex flex-col gap-2 border-t border-hairline/70 pt-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('tasks.logsHeader', { count: tk.total_lines ?? 0 })}
            </span>
            <Button
              size="sm"
              variant="ghost"
              icon="refresh"
              spinIcon
              loading={logsBusy}
              onClick={onRefreshLogs}
              className="h-6 px-2 text-label-sm"
            >
              {t('tasks.refresh')}
            </Button>
          </div>
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="rounded-lg bg-surface-container-lowest"
            viewportClassName="max-h-52 p-2"
          >
            <pre className="whitespace-pre-wrap break-words font-code text-code-sm text-on-surface selectable">
              {logsText || tk.tail_preview || t('tasks.noLogsYet')}
            </pre>
          </ScrollArea>
          {isRunning && (
            <div className="flex items-center gap-1">
              <input
                type="text"
                value={stdinDraft}
                onChange={(e) => onStdinChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    onSendStdin();
                  }
                }}
                placeholder={t('tasks.stdinPlaceholder')}
                className="h-7 min-w-0 flex-1 rounded-md border border-hairline bg-surface-container-lowest px-2 font-code text-code-sm text-on-surface placeholder:text-on-surface-variant focus:border-outline focus:outline-none"
              />
              <button
                type="button"
                disabled={busy || !stdinDraft}
                onClick={onSendStdin}
                className="h-7 rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface hover:bg-surface-container disabled:opacity-50"
              >
                {t('tasks.sendStdin')}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
