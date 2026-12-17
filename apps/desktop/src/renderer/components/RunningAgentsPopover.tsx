/**
 * RunningAgentsPopover — interactive top-right pill listing all active
 * conversation agents and background subagent runs across threads.
 * Supports one-click thread switching, opening the tasks pane, and cancelling
 * running turns or subagents.
 */
import { memo, useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import type { SubagentRunRecord } from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { Icon, IconButton, ScrollArea, cx } from './ui';

/** Active thread entry displayed in `RunningAgentsPopover`. */
export interface RunningAgentThread {
  threadId: string;
  title: string;
  project: string;
  turnId?: string | null;
  isCurrent?: boolean;
}

interface Props {
  runningThreads: RunningAgentThread[];
  runningSubagents: SubagentRunRecord[];
  threadTitles?: Record<string, string>;
  onSelectThread: (threadId: string) => void;
  onStopThread: (threadId: string, turnId?: string | null) => Promise<void> | void;
  onOpenSubagent?: (threadId: string) => void;
  onStopSubagent: (runId: string) => Promise<void> | void;
  onOpenTasks?: () => void;
  onRefresh?: () => void;
}

/** Top-right running agents pill and interactive thread/subagent popover. */
export const RunningAgentsPopover = memo(function RunningAgentsPopover({
  runningThreads,
  runningSubagents,
  threadTitles = {},
  onSelectThread,
  onStopThread,
  onOpenSubagent,
  onStopSubagent,
  onOpenTasks,
  onRefresh,
}: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ right: number; top: number } | null>(null);
  const [stoppingKeys, setStoppingKeys] = useState<Record<string, boolean>>({});
  const triggerRef = useRef<HTMLButtonElement>(null);
  const portalRef = useRef<HTMLDivElement>(null);

  const totalCount = runningThreads.length + runningSubagents.length;

  const close = useCallback(() => setOpen(false), []);

  useEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    const updatePos = () => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (!rect) return;
      setPos({
        right: Math.max(12, window.innerWidth - rect.right),
        top: rect.bottom + 8,
      });
    };
    updatePos();
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || portalRef.current?.contains(target)) {
        return;
      }
      close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close();
    };
    window.addEventListener('resize', updatePos);
    window.addEventListener('scroll', updatePos, true);
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('resize', updatePos);
      window.removeEventListener('scroll', updatePos, true);
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [close, open]);

  if (totalCount === 0 && !open) {
    return null;
  }

  const handleStop = async (key: string, fn: () => Promise<void> | void) => {
    if (stoppingKeys[key]) return;
    setStoppingKeys((prev) => ({ ...prev, [key]: true }));
    try {
      await fn();
    } finally {
      setStoppingKeys((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => {
          setOpen((v) => {
            const next = !v;
            if (next) onRefresh?.();
            return next;
          });
        }}
        className={cx(
          'app-no-drag flex items-center gap-rel-related rounded-full border border-hairline bg-surface-container px-inset-sm py-inset-micro transition-colors hover:bg-surface-container-high',
          open && 'bg-surface-container-high',
        )}
      >
        <Icon name="progress_activity" size={14} spin={totalCount > 0} className="text-status-running" />
        <span className="font-label text-label-sm text-on-surface tabular-nums">
          {totalCount === 1
            ? t('thread.agentRunning', { count: totalCount })
            : t('thread.agentsRunning', { count: totalCount })}
        </span>
        <Icon
          name="keyboard_arrow_down"
          size={14}
          className={cx('text-on-surface-variant transition-transform duration-150', open && 'rotate-180')}
        />
      </button>

      {open &&
        pos &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={portalRef}
            role="dialog"
            aria-label={t('thread.runningAgentsTitle')}
            style={
              {
                position: 'fixed',
                right: pos.right,
                top: pos.top,
                '--tobi-origin': 'top right',
                '--tobi-enter-y': '-6px',
              } as CSSProperties
            }
            className="tobi-popover-in app-no-drag z-[70] w-80 max-w-[calc(100vw-24px)] overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest shadow-popover"
          >
            <div className="flex items-center justify-between border-b border-hairline px-inset-sm py-inset-xs">
              <span className="font-label text-label-md text-on-surface">
                {t('thread.runningAgentsTitle')}
              </span>
              <span className="rounded-full bg-surface-container px-inset-xs py-0 leading-5 font-label text-label-sm text-on-surface-variant tabular-nums">
                {totalCount}
              </span>
            </div>

            <ScrollArea axis="y" variant="menu" viewportClassName="max-h-80 p-inset-xs">
              {totalCount === 0 ? (
                <div className="px-inset-sm py-inset-md text-center font-body text-body-sm text-on-surface-variant">
                  {t('thread.noRunningAgents')}
                </div>
              ) : (
                <div className="flex flex-col gap-rel-related">
                  {runningThreads.length > 0 && (
                    <div className="flex flex-col gap-rel-tight">
                      <div className="px-inset-xs py-inset-micro font-label text-label-sm text-on-surface-variant">
                        {t('thread.runningThreadsSection')}
                      </div>
                      {runningThreads.map((item) => {
                        const key = `thread:${item.threadId}`;
                        const stopping = Boolean(stoppingKeys[key]);
                        return (
                          <div
                            key={key}
                            className="flex items-center gap-rel-tight rounded-lg px-inset-xs py-inset-xs transition-colors hover:bg-surface-container"
                          >
                            <button
                              type="button"
                              onClick={() => {
                                close();
                                if (!item.isCurrent) onSelectThread(item.threadId);
                              }}
                              className="flex min-w-0 flex-1 items-center gap-rel-related text-left"
                            >
                              <Icon
                                name="progress_activity"
                                size={14}
                                spin
                                className="shrink-0 text-status-running"
                              />
                              <div className="flex min-w-0 flex-1 flex-col">
                                <div className="flex items-center gap-rel-tight">
                                  <span className="truncate font-label text-label-md text-on-surface">
                                    {item.title}
                                  </span>
                                  {item.isCurrent && (
                                    <span className="shrink-0 rounded bg-surface-container-high px-inset-xs py-0 leading-4 font-label text-label-sm text-on-surface-variant">
                                      {t('thread.currentThreadTag')}
                                    </span>
                                  )}
                                </div>
                                <span className="truncate font-body text-body-sm text-on-surface-variant">
                                  {item.project}
                                </span>
                              </div>
                            </button>
                            <IconButton
                              icon={stopping ? 'progress_activity' : 'stop_circle'}
                              spinning={stopping}
                              size={16}
                              label={t('thread.stopAgent')}
                              disabled={stopping}
                              onClick={() =>
                                void handleStop(key, () => onStopThread(item.threadId, item.turnId))
                              }
                              className="h-7 w-7 shrink-0 text-on-surface-variant hover:text-error"
                            />
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {runningSubagents.length > 0 && (
                    <div className="flex flex-col gap-rel-tight">
                      <div className="px-inset-xs py-inset-micro font-label text-label-sm text-on-surface-variant">
                        {t('thread.runningSubagentsSection')}
                      </div>
                      {runningSubagents.map((run) => {
                        const key = `subagent:${run.run_id}`;
                        const stopping = Boolean(stoppingKeys[key]);
                        const parentTitle = threadTitles[run.thread_id];
                        const targetTid = run.child_thread_id || run.thread_id;
                        const needsApproval = (run.pending_approvals_count ?? 0) > 0;
                        return (
                          <div
                            key={key}
                            className="flex items-center gap-rel-tight rounded-lg px-inset-xs py-inset-xs transition-colors hover:bg-surface-container"
                          >
                            <button
                              type="button"
                              onClick={() => {
                                close();
                                (onOpenSubagent ?? onSelectThread)(targetTid);
                              }}
                              className="flex min-w-0 flex-1 items-center gap-rel-related text-left"
                            >
                              <Icon
                                name="account_tree"
                                size={14}
                                className={cx(
                                  'shrink-0',
                                  needsApproval ? 'text-warning' : 'text-status-running',
                                )}
                              />
                              <div className="flex min-w-0 flex-1 flex-col">
                                <div className="flex items-center gap-rel-tight">
                                  <span className="truncate font-label text-label-md text-on-surface">
                                    {run.name ? `@${run.name}` : run.role || run.profile}
                                  </span>
                                  {run.current_tool && (
                                    <span className="shrink-0 rounded bg-surface-container-high px-inset-micro py-0 font-code text-code-sm text-on-surface-variant">
                                      {run.current_tool}
                                    </span>
                                  )}
                                  {needsApproval && (
                                    <span className="shrink-0 rounded bg-warning-container px-inset-micro py-0 font-label text-label-sm text-on-warning-container">
                                      {t('thread.needsApproval')}
                                    </span>
                                  )}
                                </div>
                                <span className="truncate font-body text-body-sm text-on-surface-variant">
                                  {parentTitle ? `${parentTitle} · ${run.goal}` : run.goal}
                                </span>
                              </div>
                            </button>
                            <IconButton
                              icon={stopping ? 'progress_activity' : 'stop_circle'}
                              spinning={stopping}
                              size={16}
                              label={t('thread.stopAgent')}
                              disabled={stopping}
                              onClick={() => void handleStop(key, () => onStopSubagent(run.run_id))}
                              className="h-7 w-7 shrink-0 text-on-surface-variant hover:text-error"
                            />
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </ScrollArea>

            {onOpenTasks && (
              <div className="border-t border-hairline p-inset-xs">
                <button
                  type="button"
                  onClick={() => {
                    close();
                    onOpenTasks();
                  }}
                  className="flex w-full items-center justify-center gap-rel-related rounded-lg px-inset-sm py-inset-xs font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container"
                >
                  <Icon name="playlist_play" size={14} className="text-on-surface-variant" />
                  <span>{t('thread.viewTasksPane')}</span>
                </button>
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
});
