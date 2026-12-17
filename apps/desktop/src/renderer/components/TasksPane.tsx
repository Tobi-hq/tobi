/**
 * TasksPane — Pure-RPC Background Shell Tasks monitor inside Inspector's
 * right-hand workbench. (Swarm & Subagents live in the dedicated `swarm` tab.)
 */
import { memo, useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type { BackgroundTaskRecord } from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { ShellTaskCard } from './panes/ShellTaskCard';
import { DelayedSkeleton, EmptyState, Icon, ScrollArea } from './ui';

interface Props {
  client: TobiRpcClient;
  threadId: string;
  rootThreadId?: string;
  refreshToken?: number;
}

/** Workbench panel listing active and finished background shell tasks for a thread. */
export const TasksPane = memo(function TasksPane({
  client,
  threadId,
  rootThreadId,
  refreshToken = 0,
}: Props) {
  const { t } = useI18n();
  const effectiveRootId = rootThreadId || threadId;
  const [tasks, setTasks] = useState<BackgroundTaskRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);
  const [logsByTask, setLogsByTask] = useState<Record<string, string>>({});
  const [logsBusyId, setLogsBusyId] = useState<string | null>(null);
  const [stdinDraftByTask, setStdinDraftByTask] = useState<Record<string, string>>({});
  const [busyIds, setBusyIds] = useState<Record<string, boolean>>({});

  const loadTasks = useCallback(async () => {
    setError(null);
    try {
      const res = await client.call('task.list', {
        thread_id: effectiveRootId,
        include_finished: true,
      });
      setTasks(Array.isArray(res.tasks) ? res.tasks : []);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [client, effectiveRootId]);

  useEffect(() => {
    setLoading(true);
    void loadTasks();
  }, [loadTasks, refreshToken]);

  const fetchLogs = useCallback(
    async (taskId: string) => {
      setLogsBusyId(taskId);
      try {
        const res = await client.call('task.logs', { task_id: taskId, tail_lines: 120 });
        setLogsByTask((prev) => ({ ...prev, [taskId]: res.output || '' }));
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setLogsByTask((prev) => ({ ...prev, [taskId]: `[error] ${msg}` }));
      } finally {
        setLogsBusyId((cur) => (cur === taskId ? null : cur));
      }
    },
    [client],
  );

  useEffect(() => {
    if (!expandedTaskId) return undefined;
    void fetchLogs(expandedTaskId);
    const active = tasks.find((tk) => tk.task_id === expandedTaskId)?.status === 'running';
    if (!active) return undefined;
    const id = window.setInterval(() => {
      void fetchLogs(expandedTaskId);
    }, 1500);
    return () => window.clearInterval(id);
  }, [expandedTaskId, fetchLogs, tasks]);

  const runningCount = useMemo(
    () => tasks.filter((tk) => tk.status === 'running').length,
    [tasks],
  );

  const killTask = async (taskId: string) => {
    setBusyIds((prev) => ({ ...prev, [taskId]: true }));
    try {
      await client.call('task.kill', { task_id: taskId });
      await loadTasks();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyIds((prev) => ({ ...prev, [taskId]: false }));
    }
  };

  const sendInput = async (taskId: string) => {
    const val = stdinDraftByTask[taskId] ?? '';
    if (!val) return;
    setBusyIds((prev) => ({ ...prev, [taskId]: true }));
    try {
      await client.call('task.send_input', { task_id: taskId, input: val });
      setStdinDraftByTask((prev) => ({ ...prev, [taskId]: '' }));
      await fetchLogs(taskId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyIds((prev) => ({ ...prev, [taskId]: false }));
    }
  };

  return (
    <div
      role="tabpanel"
      aria-label={t('workbench.tasks')}
      className="flex min-h-0 flex-1 flex-col overflow-hidden bg-surface-container-lowest"
    >
      <div className="flex items-center justify-between gap-rel-related border-b border-hairline bg-surface-container-low/60 px-inset-md py-inset-xs">
        <div className="flex items-center gap-rel-related">
          <h2 className="font-label text-label-md font-medium text-on-surface">
            {t('tasks.shellSection')}
          </h2>
          <span className="rounded-full bg-surface-container px-inset-xs py-0 leading-5 font-code text-code-sm text-on-surface-variant tabular-nums">
            {tasks.length}
          </span>
        </div>
        <div className="flex items-center gap-2">
          {runningCount > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full border border-hairline bg-surface-container px-2 py-0 font-label text-label-sm text-on-surface tabular-nums">
              <Icon name="progress_activity" size={12} spin className="text-status-running" />
              {t('tasks.runningCount', { count: runningCount })}
            </span>
          )}
          <button
            type="button"
            onClick={() => void loadTasks()}
            aria-label={t('tasks.refresh')}
            title={t('tasks.refresh')}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="refresh" size={14} />
          </button>
        </div>
      </div>

      {error && (
        <div className="border-b border-hairline bg-diff-del-bg px-inset-md py-inset-xs font-body text-body-sm text-diff-del">
          {error}
        </div>
      )}

      {loading && tasks.length === 0 ? (
        <DelayedSkeleton loading rows={4} variant="list" />
      ) : tasks.length === 0 ? (
        <EmptyState
          icon="terminal"
          title={t('tasks.emptyTitle')}
          description={t('tasks.emptyDesc')}
        />
      ) : (
        <ScrollArea
          axis="y"
          noEndClearance
          className="flex min-h-0 flex-1 flex-col"
          viewportClassName="flex min-h-0 flex-1 flex-col gap-rel-related p-inset-md"
        >
          {tasks.map((tk) => (
            <ShellTaskCard
              key={tk.task_id}
              task={tk}
              expanded={expandedTaskId === tk.task_id}
              busy={Boolean(busyIds[tk.task_id])}
              logsText={logsByTask[tk.task_id]}
              logsBusy={logsBusyId === tk.task_id}
              stdinDraft={stdinDraftByTask[tk.task_id] ?? ''}
              onToggleLogs={() =>
                setExpandedTaskId((cur) => (cur === tk.task_id ? null : tk.task_id))
              }
              onRefreshLogs={() => void fetchLogs(tk.task_id)}
              onKill={() => void killTask(tk.task_id)}
              onStdinChange={(next) =>
                setStdinDraftByTask((prev) => ({ ...prev, [tk.task_id]: next }))
              }
              onSendStdin={() => void sendInput(tk.task_id)}
            />
          ))}
        </ScrollArea>
      )}
    </div>
  );
});
