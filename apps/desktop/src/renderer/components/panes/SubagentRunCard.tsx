/**
 * SubagentRunCard — interactive first-class child-thread subagent card inside
 * `TasksPane`. Supports opening the subagent's live `ThreadView`, inspecting
 * rendered Markdown results, sending quick follow-ups, and cancelling runs.
 */
import { useState } from 'react';
import type { SubagentRunRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Markdown } from '../stream/MarkdownView';
import { Button, Icon, ScrollArea, Tag, cx } from '../ui';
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

  return (
    <div
      className={cx(
        'flex flex-col gap-rel-related rounded-xl border p-inset-sm transition-colors',
        isActiveThread
          ? 'border-primary bg-surface-container/60'
          : 'border-hairline bg-surface-container-low/50',
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-1">
            <Icon
              name={isRunning ? 'progress_activity' : 'smart_toy'}
              size={14}
              spin={isRunning}
              className={isRunning ? 'text-status-running' : 'text-on-surface-variant'}
            />
            {childTid && onOpenConversation ? (
              <button
                type="button"
                onClick={() => onOpenConversation(childTid)}
                className="truncate font-code text-code-sm font-medium text-on-surface hover:text-primary hover:underline"
              >
                {displayHandle}
              </button>
            ) : (
              <span className="font-code text-code-sm font-medium text-on-surface">
                {displayHandle}
              </span>
            )}
            <Tag tone="neutral">{run.profile}</Tag>
            <Tag tone={taskStatusTone(run.status)}>{run.status}</Tag>
            {run.workspace_mode === 'worktree' && <Tag tone="neutral">worktree</Tag>}
            {isActiveThread && <Tag tone="running">{t('thread.currentThreadTag')}</Tag>}
            {typeof run.duration_s === 'number' && (
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                {run.duration_s.toFixed(1)}s
              </span>
            )}
            {(run.tool_calls_count ?? 0) > 0 && (
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                · {t('tasks.toolCallsCount', { count: run.tool_calls_count ?? 0 })}
              </span>
            )}
            {(run.turns_count ?? 1) > 1 && (
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                · {t('tasks.turnsCount', { count: run.turns_count ?? 1 })}
              </span>
            )}
          </div>

          {run.current_tool && isRunning && (
            <div className="flex items-center gap-1 font-code text-code-sm text-status-running">
              <Icon name="build" size={12} />
              <span>{t('tasks.runningTool', { tool: run.current_tool })}</span>
            </div>
          )}

          {needsApproval && childTid && onOpenConversation && (
            <button
              type="button"
              onClick={() => onOpenConversation(childTid)}
              className="inline-flex w-fit items-center gap-rel-tight rounded-md border border-warning/40 bg-warning-container/70 px-inset-xs py-0 leading-5 font-label text-label-sm text-on-warning-container hover:bg-warning-container"
            >
              <Icon name="verified_user" size={12} />
              <span>{t('thread.needsApproval')}</span>
            </button>
          )}

          <p className="font-body text-body-sm text-on-surface selectable [overflow-wrap:anywhere]">{run.goal}</p>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {childTid && onOpenConversation && (
            <button
              type="button"
              onClick={() => onOpenConversation(childTid)}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface hover:border-primary hover:bg-surface-container"
              title={t('tasks.openConversation')}
            >
              <Icon name="chat" size={13} className="text-primary" />
              <span>{t('tasks.openConversation')}</span>
            </button>
          )}
          {(run.result_text || run.error) && (
            <button
              type="button"
              onClick={onToggleResult}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface hover:bg-surface-container"
            >
              <Icon name={expanded ? 'expand_less' : 'expand_more'} size={14} />
              <span>{t('tasks.resultToggle')}</span>
            </button>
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
          className="rounded-md border border-hairline bg-surface-container-lowest"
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
