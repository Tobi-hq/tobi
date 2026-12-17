/**
 * SwarmMembersTab — Antigravity-inspired Members directory showing active
 * Coordinator/Workers at top and a collapsible Exited/Completed archive below,
 * with `#seq` jump-to-board links and inline follow-up support.
 */
import { memo, useMemo, useState } from 'react';
import { useI18n } from '../../../i18n';
import { Markdown } from '../../stream/MarkdownView';
import { Button, EmptyState, Icon, ScrollArea, cx } from '../../ui';
import { SwarmAvatar } from './SwarmAvatar';
import type { SwarmMemberNode } from './swarmModel';

interface Props {
  members: SwarmMemberNode[];
  onOpenThread: (threadId: string) => void;
  onJumpToSeq: (seq: number) => void;
  onCancelRun: (runId: string) => Promise<void> | void;
  onSendFollowUp?: (runId: string, message: string) => Promise<void> | void;
}

/** Active & exited Swarm roster with quick drill-in and follow-up actions. */
export const SwarmMembersTab = memo(function SwarmMembersTab({
  members,
  onOpenThread,
  onJumpToSeq,
  onCancelRun,
  onSendFollowUp,
}: Props) {
  const { t } = useI18n();
  const [query, setQuery] = useState('');
  const [exitedExpanded, setExitedExpanded] = useState(true);
  const [replyOpenId, setReplyOpenId] = useState<string | null>(null);
  const [expandedResultId, setExpandedResultId] = useState<string | null>(null);
  const [replyDrafts, setReplyDrafts] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return members;
    return members.filter((m) =>
      `${m.handle} ${m.role} ${m.profile} ${m.goal} ${m.lastPostPreview}`
        .toLowerCase()
        .includes(q),
    );
  }, [members, query]);

  const activeMembers = useMemo(
    () => filtered.filter((m) => m.isCoordinator || m.status === 'running'),
    [filtered],
  );
  const exitedMembers = useMemo(
    () => filtered.filter((m) => !m.isCoordinator && m.status !== 'running'),
    [filtered],
  );

  const handleFollowUp = async (runId: string) => {
    const clean = (replyDrafts[runId] ?? '').trim();
    if (!clean || !onSendFollowUp || busyId === runId) return;
    setBusyId(runId);
    try {
      await onSendFollowUp(runId, clean);
      setReplyDrafts((prev) => ({ ...prev, [runId]: '' }));
      setReplyOpenId(null);
    } finally {
      setBusyId((cur) => (cur === runId ? null : cur));
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Search Pill */}
      <div className="border-b border-hairline px-inset-md py-inset-sm">
        <div className="flex items-center gap-rel-related rounded-full border border-hairline bg-surface-container-low/70 px-inset-sm py-inset-micro focus-within:border-primary">
          <Icon name="search" size={14} className="shrink-0 text-on-surface-variant" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('swarm.searchMembers')}
            className="min-w-0 flex-1 bg-transparent font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="text-on-surface-variant hover:text-on-surface"
              aria-label={t('common.dismiss')}
            >
              <Icon name="close" size={13} />
            </button>
          )}
        </div>
      </div>

      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex min-h-0 flex-1 flex-col gap-rel-sibling px-inset-md py-inset-sm"
      >
        {filtered.length === 0 ? (
          <EmptyState
            icon="person_search"
            title={t('swarm.noMatchingMembers')}
            description={t('swarm.emptyDesc')}
          />
        ) : (
          <>
            {/* Active Coordinator + Running Workers */}
            <div className="flex flex-col gap-2">
              {activeMembers.map((m) => {
                const isRunning = m.status === 'running';
                const statusLabel = m.isCoordinator
                  ? `${t('swarm.coordinatorLabel')} · ${isRunning ? t('swarm.workingStatus') : t('swarm.doneStatus')}`
                  : `${m.profile} · ${t('swarm.workingStatus')}`;

                return (
                  <div
                    key={m.runId || m.handle}
                    className="flex flex-col gap-2 rounded-xl border border-hairline bg-surface-container-lowest p-3 shadow-xs transition-colors hover:border-outline-variant"
                  >
                    <div className="flex items-start gap-3">
                      <SwarmAvatar
                        handle={m.handle}
                        isCoordinator={m.isCoordinator}
                        size="lg"
                        statusDot={isRunning ? 'running' : 'done'}
                      />
                      <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
                        <div className="flex items-baseline justify-between gap-rel-related">
                          <div className="flex min-w-0 items-baseline gap-rel-related">
                            <button
                              type="button"
                              onClick={() => onOpenThread(m.threadId)}
                              className="truncate font-code text-code-sm font-semibold text-on-surface hover:text-primary hover:underline"
                            >
                              {m.displayName}
                            </button>
                            <span
                              className={cx(
                                'truncate font-label text-label-sm',
                                isRunning ? 'text-primary' : 'text-on-surface-variant',
                              )}
                            >
                              {statusLabel}
                            </span>
                          </div>
                          <div className="flex shrink-0 items-center gap-1 font-code text-code-sm text-on-surface-variant tabular-nums">
                            {m.model && <span className="max-w-[110px] truncate">{m.model}</span>}
                            {m.model && m.lastSeq !== null && <span>·</span>}
                            {m.lastSeq !== null && (
                              <button
                                type="button"
                                onClick={() => onJumpToSeq(m.lastSeq as number)}
                                className="hover:text-primary hover:underline"
                              >
                                #{m.lastSeq}
                              </button>
                            )}
                          </div>
                        </div>

                        <p className="truncate font-body text-body-sm text-on-surface-variant">
                          {isRunning && m.currentTool
                            ? t('tasks.runningTool', { tool: m.currentTool })
                            : m.lastPostPreview || m.goal || t('swarm.doneStatus')}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center justify-end gap-rel-related">
                      <button
                        type="button"
                        onClick={() => onOpenThread(m.threadId)}
                        className="inline-flex h-6 items-center gap-1 rounded-md border border-hairline bg-surface-container-low px-2 font-label text-label-sm text-on-surface hover:border-primary hover:bg-surface-container"
                      >
                        <Icon name="chat" size={12} className="text-primary" />
                        <span>{t('swarm.openThread')}</span>
                      </button>
                      {!m.isCoordinator && isRunning && m.runId && (
                        <button
                          type="button"
                          onClick={() => void onCancelRun(m.runId as string)}
                          className="inline-flex h-6 items-center gap-1 rounded-md border border-hairline bg-surface-container-low px-2 font-label text-label-sm text-diff-del hover:bg-diff-del-bg"
                        >
                          <Icon name="stop_circle" size={12} />
                          <span>{t('tasks.cancel')}</span>
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Collapsible Exited / Completed Members */}
            {exitedMembers.length > 0 && (
              <section className="flex flex-col gap-rel-related pt-rel-tight">
                <button
                  type="button"
                  onClick={() => setExitedExpanded((v) => !v)}
                  className="flex items-center justify-between px-1 py-1 font-label text-label-sm text-on-surface-variant hover:text-on-surface"
                >
                  <span>
                    {t('swarm.exitedSection')} {exitedMembers.length}
                  </span>
                  <Icon
                    name={exitedExpanded ? 'expand_less' : 'expand_more'}
                    size={16}
                  />
                </button>

                {exitedExpanded && (
                  <div className="flex flex-col divide-y divide-hairline/60">
                    {exitedMembers.map((m) => {
                      const runId = m.runId || m.handle;
                      const replyOpen = replyOpenId === runId;
                      const resultExpanded = expandedResultId === runId;
                      const hasResult = Boolean(m.resultText || m.error);
                      return (
                        <div key={runId} className="flex flex-col gap-rel-related py-inset-sm">
                          <div className="flex items-start gap-rel-sibling">
                            <SwarmAvatar
                              handle={m.handle}
                              size="md"
                              muted
                              statusDot={m.status === 'failed' ? 'failed' : null}
                            />
                            <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
                              <div className="flex items-baseline justify-between gap-rel-related">
                                <div className="flex min-w-0 items-baseline gap-rel-related">
                                  <button
                                    type="button"
                                    onClick={() => onOpenThread(m.threadId)}
                                    className="shrink-0 font-code text-code-sm font-medium text-on-surface hover:text-primary hover:underline"
                                  >
                                    {m.displayName}
                                  </button>
                                  <span className="truncate font-body text-body-sm text-on-surface-variant">
                                    {m.role !== m.handle ? m.role : m.goal}
                                  </span>
                                </div>
                                <div className="flex shrink-0 items-center gap-1 font-code text-code-sm text-on-surface-variant tabular-nums">
                                  {m.model && <span className="max-w-[96px] truncate">{m.model}</span>}
                                  {m.model && m.lastSeq !== null && <span>·</span>}
                                  {m.lastSeq !== null && (
                                    <button
                                      type="button"
                                      onClick={() => onJumpToSeq(m.lastSeq as number)}
                                      className="hover:text-primary hover:underline"
                                    >
                                      #{m.lastSeq}
                                    </button>
                                  )}
                                </div>
                              </div>
                              <div className="flex items-center justify-between gap-2">
                                <p className="min-w-0 flex-1 truncate font-body text-body-sm text-on-surface-variant">
                                  {m.lastPostPreview || t('swarm.doneStatus')}
                                </p>
                                <div className="flex shrink-0 items-center gap-rel-related">
                                  {hasResult && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setExpandedResultId((cur) => (cur === runId ? null : runId))
                                      }
                                      className="font-label text-label-sm text-on-surface-variant hover:text-primary"
                                      title={t('tasks.resultToggle')}
                                    >
                                      <Icon
                                        name={resultExpanded ? 'expand_less' : 'expand_more'}
                                        size={15}
                                      />
                                    </button>
                                  )}
                                  {m.runId && onSendFollowUp && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setReplyOpenId((cur) => (cur === runId ? null : runId))
                                      }
                                      className="font-label text-label-sm text-on-surface-variant hover:text-primary"
                                      title={t('tasks.followUpPlaceholder')}
                                    >
                                      <Icon name="reply" size={14} />
                                    </button>
                                  )}
                                </div>
                              </div>
                            </div>
                          </div>

                          {resultExpanded && hasResult && (
                            <ScrollArea
                              axis="both"
                              variant="compact"
                              noEndClearance
                              className="ml-11 rounded-lg border border-hairline bg-surface-container-low/60"
                              viewportClassName="max-h-56 p-inset-sm text-body-sm text-on-surface selectable [overflow-wrap:anywhere]"
                            >
                              {m.error ? (
                                <pre className="whitespace-pre-wrap break-words font-code text-code-sm text-diff-del">
                                  {`[error] ${m.error}`}
                                </pre>
                              ) : (
                                <Markdown text={m.resultText || ''} />
                              )}
                            </ScrollArea>
                          )}

                          {replyOpen && m.runId && onSendFollowUp && (
                            <form
                              onSubmit={(e) => {
                                e.preventDefault();
                                void handleFollowUp(m.runId as string);
                              }}
                              className="flex items-center gap-rel-related pl-11"
                            >
                              <input
                                value={replyDrafts[m.runId] ?? ''}
                                onChange={(e) =>
                                  setReplyDrafts((prev) => ({
                                    ...prev,
                                    [m.runId as string]: e.target.value,
                                  }))
                                }
                                placeholder={t('tasks.followUpPlaceholder')}
                                disabled={busyId === m.runId}
                                className="min-w-0 flex-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                              />
                              <Button
                                type="submit"
                                size="sm"
                                variant="secondary"
                                loading={busyId === m.runId}
                                disabled={!(replyDrafts[m.runId] ?? '').trim() || busyId === m.runId}
                                className="h-7 px-2 text-label-sm"
                              >
                                {t('tasks.sendFollowUp')}
                              </Button>
                            </form>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            )}
          </>
        )}
      </ScrollArea>
    </div>
  );
});
