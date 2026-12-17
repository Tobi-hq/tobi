/**
 * SwarmOverviewTab — Antigravity-inspired Swarm Overview tab displaying
 * collapsible task completion banner, grouped Thread progress, and Team Member cards.
 */
import { memo, useMemo, useState } from 'react';
import { useI18n } from '../../../i18n';
import { Icon, ScrollArea, Tag, cx } from '../../ui';
import { taskStatusTone } from '../ShellTaskCard';
import { SwarmAvatar } from './SwarmAvatar';
import { normalizePreviewText, type SwarmMemberNode } from './swarmModel';

interface Props {
  members: SwarmMemberNode[];
  onOpenThread: (threadId: string) => void;
  onOpenMembers: () => void;
}

/** Overview landing tab for an Agent Swarm session. */
export const SwarmOverviewTab = memo(function SwarmOverviewTab({
  members,
  onOpenThread,
  onOpenMembers,
}: Props) {
  const { t } = useI18n();
  const [tasksExpanded, setTasksExpanded] = useState(false);

  const workers = useMemo(() => members.filter((m) => !m.isCoordinator), [members]);
  const coordinator = useMemo(
    () => members.find((m) => m.isCoordinator) ?? members[0],
    [members],
  );
  const doneWorkers = useMemo(
    () => workers.filter((w) => w.status !== 'running'),
    [workers],
  );
  const allDone = workers.length > 0 && doneWorkers.length === workers.length;
  const anyRunning = members.some((m) => m.status === 'running');

  const profileGroups = useMemo(() => {
    const byProfile = new Map<string, SwarmMemberNode[]>();
    for (const w of workers) {
      const key = w.profile || 'worker';
      const arr = byProfile.get(key) ?? [];
      arr.push(w);
      byProfile.set(key, arr);
    }
    return Array.from(byProfile.entries()).map(([profile, group]) => {
      const done = group.filter((g) => g.status !== 'running').length;
      const running = group.some((g) => g.status === 'running');
      return { profile, total: group.length, done, running };
    });
  }, [workers]);

  return (
    <ScrollArea
      axis="y"
      noEndClearance
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="flex min-h-0 flex-1 flex-col gap-rel-section px-inset-md py-inset-md"
    >
      {workers.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-hairline bg-surface-container-low/40">
          <button
            type="button"
            onClick={() => setTasksExpanded((v) => !v)}
            className="flex w-full items-center justify-between gap-rel-related px-inset-sm py-inset-sm text-left transition-colors hover:bg-surface-container/60"
          >
            <div className="flex items-center gap-2">
              <Icon
                name={allDone ? 'check_circle' : 'progress_activity'}
                size={16}
                spin={!allDone && anyRunning}
                className={allDone ? 'text-diff-add' : 'text-status-running'}
              />
              <span className="font-label text-label-md font-medium text-on-surface tabular-nums">
                {t('swarm.tasksCompleted', { done: doneWorkers.length, total: workers.length })}
              </span>
            </div>
            <Icon
              name={tasksExpanded ? 'expand_less' : 'expand_more'}
              size={16}
              className="text-on-surface-variant"
            />
          </button>

          {tasksExpanded && (
            <div className="flex flex-col divide-y divide-hairline border-t border-hairline bg-surface-container-lowest/70">
              {workers.map((w) => (
                <button
                  key={w.runId || w.handle}
                  type="button"
                  onClick={() => onOpenThread(w.threadId)}
                  className="flex items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:bg-surface-container/50"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="shrink-0 font-code text-code-sm font-medium text-primary">
                      {w.displayName}
                    </span>
                    <span className="truncate font-body text-body-sm text-on-surface">
                      {normalizePreviewText(w.goal, 80)}
                    </span>
                  </div>
                  <Tag tone={taskStatusTone(w.status)}>{w.status}</Tag>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {profileGroups.length > 0 && (
        <section className="flex flex-col gap-2">
          <h3 className="font-label text-label-md font-medium text-on-surface">
            {t('swarm.threadsSection')}
          </h3>
          <div className="flex flex-col gap-2">
            {profileGroups.map((g) => {
              const pct = g.total > 0 ? Math.round((g.done / g.total) * 100) : 0;
              return (
                <button
                  key={g.profile}
                  type="button"
                  onClick={onOpenMembers}
                  className="flex items-center justify-between gap-rel-sibling rounded-xl border border-hairline bg-surface-container-lowest px-inset-sm py-inset-sm text-left transition-colors hover:border-outline-variant hover:bg-surface-container-low/50"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={cx(
                        'h-2 w-2 shrink-0 rounded-full',
                        g.running ? 'bg-status-running' : 'bg-diff-add',
                      )}
                    />
                    <span className="font-label text-label-md font-medium text-on-surface">
                      {g.profile}
                    </span>
                    <span className="font-body text-body-sm text-on-surface-variant">
                      {g.running ? t('swarm.workingStatus') : t('swarm.doneStatus')}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <div className="h-1.5 w-16 overflow-hidden rounded-full bg-surface-container">
                      <div
                        className="h-full rounded-full bg-diff-add transition-[width] duration-300"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                      {g.done}/{g.total}
                    </span>
                    <Icon name="chevron_right" size={15} className="text-on-surface-variant" />
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      )}

      <section className="flex flex-col gap-rel-sibling">
        <h3 className="font-label text-label-md font-medium text-on-surface">
          {t('swarm.teamMembersSection')}
        </h3>
        <div className="grid grid-cols-1 gap-rel-related sm:grid-cols-2">
          {coordinator && (
            <button
              type="button"
              onClick={() => onOpenThread(coordinator.threadId)}
              className="flex items-center gap-rel-sibling rounded-xl border border-hairline bg-surface-container-lowest p-inset-sm text-left transition-colors hover:border-outline-variant hover:bg-surface-container-low/60"
            >
              <SwarmAvatar
                handle={coordinator.handle}
                isCoordinator
                size="lg"
                statusDot={coordinator.status === 'running' ? 'running' : null}
              />
              <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
                <div className="flex items-center gap-rel-related">
                  <span className="truncate font-label text-label-md font-semibold text-on-surface">
                    {t('swarm.coordinatorLabel')}
                  </span>
                </div>
                <span className="truncate font-body text-body-sm text-on-surface-variant">
                  {coordinator.lastPostPreview ||
                    (coordinator.status === 'running'
                      ? t('swarm.workingStatus')
                      : t('swarm.doneStatus'))}
                </span>
              </div>
            </button>
          )}

          {workers.map((w) => {
            const isRunning = w.status === 'running';
            return (
              <button
                key={w.runId || w.handle}
                type="button"
                onClick={() => onOpenThread(w.threadId)}
                className="flex items-center gap-3 rounded-xl border border-hairline bg-surface-container-lowest p-3 text-left transition-colors hover:border-outline-variant hover:bg-surface-container-low/60"
              >
                <SwarmAvatar
                  handle={w.handle}
                  size="lg"
                  muted={!isRunning && w.status !== 'completed'}
                  statusDot={
                    isRunning
                      ? 'running'
                      : w.status === 'failed'
                        ? 'failed'
                        : 'done'
                  }
                />
                <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
                  <div className="flex items-center justify-between gap-rel-related">
                    <span className="truncate font-code text-code-sm font-semibold text-on-surface">
                      {w.displayName}
                    </span>
                    <Tag tone={taskStatusTone(w.status)}>{w.profile}</Tag>
                  </div>
                  <span className="truncate font-body text-body-sm text-on-surface-variant">
                    {isRunning && w.currentTool
                      ? t('tasks.runningTool', { tool: w.currentTool })
                      : w.lastPostPreview || normalizePreviewText(w.goal, 64)}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </section>
    </ScrollArea>
  );
});
