/**
 * ShellTaskCard — background shell process card with status tag, expandable
 * live log viewer, stdin input bar, and kill button inside `TasksPane`.
 */
import type { BackgroundTaskRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, ScrollArea, Tag, cx } from '../ui';

/** Resolve semantic Tag tone for a task or subagent status string. */
export function taskStatusTone(status: string): 'add' | 'del' | 'neutral' {
  if (status === 'completed') return 'add';
  if (status === 'failed' || status === 'killed' || status === 'cancelled') return 'del';
  return 'neutral';
}

/** Card displaying a single background shell process with log & stdin controls. */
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
  const isRunning = tk.status === 'running';

  return (
    <div className="flex flex-col gap-2 rounded-xl border border-hairline bg-surface-container-low/50 p-2">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-1">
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
            <span className="font-code text-code-sm font-medium text-on-surface">{tk.task_id}</span>
            <Tag tone={taskStatusTone(tk.status)}>{tk.status}</Tag>
            {tk.is_daemon && <Tag tone="neutral">{t('tasks.daemonBadge')}</Tag>}
            {tk.pid != null && (
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                PID {tk.pid}
              </span>
            )}
            {typeof tk.duration_s === 'number' && (
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                {tk.duration_s.toFixed(1)}s
              </span>
            )}
          </div>
          <code className="font-code text-code-sm text-on-surface break-all selectable">
            {tk.command}
          </code>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={onToggleLogs}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface hover:bg-surface-container"
          >
            <Icon name="article" size={13} />
            <span>{expanded ? t('tasks.hideLogs') : t('tasks.viewLogs')}</span>
          </button>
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
        <div className="flex flex-col gap-2 border-t border-hairline pt-2">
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
            className="rounded-md border border-hairline bg-surface-container-lowest"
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
