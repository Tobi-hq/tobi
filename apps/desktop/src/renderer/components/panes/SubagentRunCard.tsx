/**
 * SubagentRunCard — interactive first-class child-thread subagent card inside
 * `TasksPane`. Supports opening the subagent's live `ThreadView`, inspecting
 * rendered Markdown results, sending quick follow-ups, and cancelling runs.
 */
import { useState } from 'react';
import type { SubagentRunRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Markdown } from '../stream/MarkdownView';
import { Button, Icon, IconButton, OverflowTooltip, ScrollArea, Tag, Tooltip, cx } from '../ui';
import { taskStatusTone } from './ShellTaskCard';

/** Card displaying a single subagent child-thread run with drill-in navigation. */
export function SubagentRunCard({
  run,
  expanded,
  busy,
  isActiveThread = false,
  onToggleResult,
  onCancel,
  onOpenConversation,
  onSendFollowUp,
}: {
  run: SubagentRunRecord;
  expanded: boolean;
  busy: boolean;
  isActiveThread?: boolean;
  onToggleResult: () => void;
  onCancel: () => void;
  onOpenConversation?: (childThreadId: string) => void;
  onSendFollowUp?: (runId: string, message: string) => Promise<void> | void;
}) {
  const { t } = useI18n();
  const [followUpDraft, setFollowUpDraft] = useState('');
  const [sendingFollowUp, setSendingFollowUp] = useState(false);

  const isRunning = run.status === 'running';
  const childTid = run.child_thread_id;
  const needsApproval = (run.pending_approvals_count ?? 0) > 0;
  const displayHandle = run.name ? `@${run.name}` : run.role || run.profile;

  const submitFollowUp = async () => {
    const clean = followUpDraft.trim();
    if (!clean || !onSendFollowUp || sendingFollowUp) return;
    setSendingFollowUp(true);
    try {
      await onSendFollowUp(run.run_id, clean);
      setFollowUpDraft('');
    } finally {
      setSendingFollowUp(false);
    }
  };

  const secondaryTags: string[] = [];
  if (run.profile) secondaryTags.push(run.profile);
  if (run.workspace_mode === 'worktree') secondaryTags.push('worktree');
  if (isActiveThread) secondaryTags.push(t('thread.currentThreadTag'));
  const visibleSecondaryTag = secondaryTags[0] ?? null;
  const extraSecondaryTags = secondaryTags.slice(1);

  return (
    <div
      className={cx(
        'flex flex-col gap-2 rounded-xl p-3 transition-colors',
        isActiveThread
          ? 'bg-surface-container ring-1 ring-primary/40'
          : 'bg-surface-container-low/70 hover:bg-surface-container-low',
      )}
    >
      {/* Top row: handle top-left, status + capped tags top-right */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <Icon
            name={isRunning ? 'progress_activity' : 'smart_toy'}
            size={14}
            spin={isRunning}
            className={cx('shrink-0', isRunning ? 'text-status-running' : 'text-on-surface-variant')}
          />
          {childTid && onOpenConversation ? (
            <button
              type="button"
              onClick={() => onOpenConversation(childTid)}
              className="min-w-0 truncate text-left font-code text-code-sm font-medium text-on-surface hover:text-primary hover:underline"
            >
              <OverflowTooltip text={displayHandle} />
            </button>
          ) : (
            <OverflowTooltip
              text={displayHandle}
              className="min-w-0 font-code text-code-sm font-medium text-on-surface"
            />
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {visibleSecondaryTag && <Tag tone="neutral">{visibleSecondaryTag}</Tag>}
          {extraSecondaryTags.length > 0 && (
            <Tooltip label={extraSecondaryTags.join(' · ')}>
              <span className="rounded-full bg-surface-container px-2 py-0 font-label text-[11px] text-on-surface-variant tabular-nums">
                +{extraSecondaryTags.length}
              </span>
            </Tooltip>
          )}
          <Tag tone={taskStatusTone(run.status)}>{run.status}</Tag>
        </div>
      </div>

      {/* Body: active tool, approval banner, and goal */}
      <div className="flex min-w-0 flex-col gap-1">
        {run.current_tool && isRunning && (
          <div className="flex items-center gap-1 font-code text-code-sm text-status-running">
            <Icon name="build" size={12} className="shrink-0" />
            <OverflowTooltip text={t('tasks.runningTool', { tool: run.current_tool })} />
          </div>
        )}

        {needsApproval && childTid && onOpenConversation && (
          <button
            type="button"
            onClick={() => onOpenConversation(childTid)}
            className="inline-flex w-fit items-center gap-rel-tight rounded-md bg-warning-container/80 px-inset-xs py-0 leading-5 font-label text-label-sm text-on-warning-container hover:bg-warning-container"
          >
            <Icon name="verified_user" size={12} />
            <span>{t('thread.needsApproval')}</span>
          </button>
        )}

        <p className="line-clamp-3 font-body text-body-sm text-on-surface selectable [overflow-wrap:anywhere]">
          {run.goal}
        </p>
      </div>

      {/* Bottom row: aligned facts bottom-left, quiet actions bottom-right */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2 font-code text-code-sm text-on-surface-variant tabular-nums">
          {typeof run.duration_s === 'number' && (
            <span className="whitespace-nowrap">{run.duration_s.toFixed(1)}s</span>
          )}
          {(run.tool_calls_count ?? 0) > 0 && (
            <span className="whitespace-nowrap">
              {t('tasks.toolCallsCount', { count: run.tool_calls_count ?? 0 })}
            </span>
          )}
          {(run.turns_count ?? 1) > 1 && (
            <span className="whitespace-nowrap">
              {t('tasks.turnsCount', { count: run.turns_count ?? 1 })}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {childTid && onOpenConversation && (
            <IconButton
              icon="chat"
              size={14}
              label={t('tasks.openConversation')}
              onClick={() => onOpenConversation(childTid)}
            />
          )}
          {(run.result_text || run.error) && (
            <Button
              size="sm"
              variant="ghost"
              icon={expanded ? 'expand_less' : 'expand_more'}
              onClick={onToggleResult}
              className="h-7 px-2 text-label-sm"
            >
              {t('tasks.resultToggle')}
            </Button>
          )}
          {isRunning && (
            <Button
              size="sm"
              variant="danger"
              icon="cancel"
              loading={busy}
              onClick={onCancel}
              className="h-7 px-2 text-label-sm"
            >
              {t('tasks.cancel')}
            </Button>
          )}
        </div>
      </div>

      {expanded && (run.result_text || run.error) && (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="rounded-lg bg-surface-container-lowest"
          viewportClassName="max-h-64 p-inset-sm text-body-sm text-on-surface selectable"
        >
          {run.error ? (
            <pre className="whitespace-pre-wrap break-words font-code text-code-sm text-diff-del">
              {`[error] ${run.error}`}
            </pre>
          ) : (
            <Markdown text={run.result_text || ''} />
          )}
        </ScrollArea>
      )}

      {!isRunning && childTid && onSendFollowUp && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submitFollowUp();
          }}
          className="flex items-center gap-rel-related"
        >
          <input
            value={followUpDraft}
            onChange={(e) => setFollowUpDraft(e.target.value)}
            placeholder={t('tasks.followUpPlaceholder')}
            disabled={sendingFollowUp}
            className="min-w-0 flex-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
          />
          <Button
            type="submit"
            size="sm"
            variant="secondary"
            loading={sendingFollowUp}
            disabled={!followUpDraft.trim() || sendingFollowUp}
            className="h-7 px-2 text-label-sm"
          >
            {t('tasks.sendFollowUp')}
          </Button>
        </form>
      )}
    </div>
  );
}
