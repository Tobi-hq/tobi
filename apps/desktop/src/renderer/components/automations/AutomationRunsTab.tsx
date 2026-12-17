/**
 * AutomationRunsTab — Review Inbox & Run History split pane displaying filtered
 * runs, worktree branch metadata, honest cost telemetry, and unified diff preview.
 */
import { memo } from 'react';
import type {
  AutomationRunSummary,
  GitDiffResult,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, DelayedSkeleton, Delta, EmptyState, ScrollArea, Tag, cx } from '../ui';
import { UnifiedDiffBox } from './AutomationSupportModals';
import {
  formatHonestRunCost,
  formatRunTimestamp,
  isRunActive,
  runStatusLabel,
  runStatusTone,
  triggerLabel,
  type RunFilter,
} from './automationsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationRunsTabProps {
  runFilter: RunFilter;
  setRunFilter: (f: RunFilter) => void;
  visibleRuns: AutomationRunSummary[];
  selectedRunId: string | null;
  setSelectedRunId: (id: string) => void;
  activeDetail: AutomationRunSummary | null;
  selectedRunDetail:
    | { run: AutomationRunSummary; diff?: GitDiffResult | null; diffLoading?: boolean }
    | null
    | undefined;
  runActionBusy: string | null;
  handleRunAction: (action: 'apply' | 'discard' | 'cancel', run: AutomationRunSummary) => Promise<void>;
  onOpenThread?: (threadId: string) => Promise<void> | void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Split run-list and inspector tab for reviewing and applying automation runs. */
export const AutomationRunsTab = memo(function AutomationRunsTab({
  runFilter,
  setRunFilter,
  visibleRuns,
  selectedRunId,
  setSelectedRunId,
  activeDetail,
  selectedRunDetail,
  runActionBusy,
  handleRunAction,
  onOpenThread,
}: AutomationRunsTabProps) {
  const { t } = useI18n();
  return (
        <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[336px_1fr]">
          <ScrollArea
            axis="y"
            variant="menu"
            viewportAriaLabel={t('automations.runsAriaLabel')}
            className="flex min-h-0 flex-col border-r border-hairline"
            viewportClassName="flex flex-1 flex-col gap-gutter-sm p-gutter-md"
          >
            <div className="inline-flex flex-wrap items-center gap-gutter-2xs self-start rounded border border-hairline bg-surface-container p-gutter-2xs">
              {(
                [
                  ['all', t('automations.filterAll')],
                  ['review', t('automations.filterReview')],
                  ['awaiting', t('automations.filterAwaiting')],
                  ['running', t('automations.filterRunning')],
                  ['failed', t('automations.filterFailed')],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setRunFilter(value)}
                  className={cx(
                    'rounded-sm px-2 py-gutter-2xs font-label text-label-sm',
                    'transition-colors duration-state-change ease-state-change',
                    runFilter === value
                      ? 'bg-surface-container-lowest text-on-surface shadow-sm'
                      : 'text-on-surface-variant hover:text-on-surface',
                  )}
                >
                  {label}
                </button>
              ))}
            </div>

            {visibleRuns.length === 0 ? (
              <EmptyState
                icon="history"
                title={t('automations.noRunsTitle')}
                description={t('automations.noRunsDesc')}
              />
            ) : (
              <div className="flex flex-col divide-y divide-hairline">
                {visibleRuns.map((r) => (
                  <button
                    key={r.run_id}
                    type="button"
                    aria-current={selectedRunId === r.run_id}
                    onClick={() => setSelectedRunId(r.run_id)}
                    className={cx(
                      'flex flex-col gap-gutter-xs rounded p-gutter-sm text-left',
                      'transition-colors duration-state-change ease-state-change',
                      selectedRunId === r.run_id
                        ? 'bg-surface-container'
                        : 'hover:bg-surface-container-low',
                    )}
                  >
                    <span className="font-title text-title-sm text-on-surface truncate">
                      {r.automation_name ?? r.automation_id}
                    </span>
                    <span className="font-body text-body-sm text-on-surface-variant tabular-nums truncate">
                      {r.run_id} · {formatRunTimestamp(r.started_at)}
                    </span>
                    <div className="flex flex-wrap items-center gap-gutter-xs">
                      <Tag tone={runStatusTone(r.status)}>{runStatusLabel(r.status, t)}</Tag>
                      {r.diff_add || r.diff_del ? (
                        <Delta add={r.diff_add ?? 0} del={r.diff_del ?? 0} />
                      ) : null}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </ScrollArea>

          <ScrollArea
            axis="y"
            noEndClearance
            viewportAriaLabel={t('automations.inspectorAriaLabel')}
            className="flex min-w-0 min-h-0 flex-1 flex-col"
            viewportClassName="flex min-w-0 flex-1 flex-col gap-gutter-md p-gutter-lg"
          >
            {!activeDetail ? (
              <EmptyState
                icon="history"
                title={t('automations.selectRunTitle')}
                description={t('automations.selectRunDesc')}
              />
            ) : (
              <>
                <div className="flex items-start justify-between gap-gutter-md border-b border-hairline pb-gutter-md">
                  <div className="flex min-w-0 flex-1 flex-col gap-gutter-2xs">
                    <div className="flex flex-wrap items-center gap-gutter-xs">
                      <h2 className="font-headline text-headline-md text-on-surface truncate">
                        {activeDetail.automation_name ?? activeDetail.automation_id}
                      </h2>
                      <Tag tone={runStatusTone(activeDetail.status)}>
                        {runStatusLabel(activeDetail.status, t)}
                      </Tag>
                    </div>
                    <div className="flex flex-wrap items-center gap-gutter-xs font-body text-body-sm text-on-surface-variant tabular-nums">
                      <span>{t('automations.runNumber', { id: activeDetail.run_id })}</span>
                      <span>·</span>
                      <span>{triggerLabel(activeDetail.trigger_kind, t)}</span>
                      <span>·</span>
                      <span>{formatRunTimestamp(activeDetail.started_at)}</span>
                      {(activeDetail.worktree_branch ?? activeDetail.branch) && (
                        <>
                          <span>·</span>
                          <span className="font-code text-code-sm">
                            {t('automations.worktreeBranch', {
                              branch: activeDetail.worktree_branch ?? activeDetail.branch ?? '',
                            })}
                          </span>
                        </>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-gutter-sm font-code text-code-sm text-on-surface-variant tabular-nums">
                      <span>
                        {t('automations.costLabel', {
                          cost: formatHonestRunCost(activeDetail.cost_usd, activeDetail.pricing_source, t),
                        })}
                      </span>
                      {typeof activeDetail.total_tokens === 'number' && (
                        <span>{t('automations.tokensLabel', { tokens: activeDetail.total_tokens })}</span>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-gutter-xs">
                    {activeDetail.status === 'needs_review' && (
                      <>
                        <Button
                          variant="primary"
                          icon="check"
                          loading={runActionBusy === 'apply'}
                          disabled={runActionBusy !== null && runActionBusy !== 'apply'}
                          onClick={() => void handleRunAction('apply', activeDetail)}
                        >
                          {t('automations.applyChanges')}
                        </Button>
                        <Button
                          variant="danger"
                          icon="delete_outline"
                          loading={runActionBusy === 'discard'}
                          disabled={runActionBusy !== null && runActionBusy !== 'discard'}
                          onClick={() => void handleRunAction('discard', activeDetail)}
                        >
                          {t('automations.discardChanges')}
                        </Button>
                      </>
                    )}
                    {isRunActive(activeDetail.status) && (
                      <Button
                        variant="danger"
                        icon="stop"
                        loading={runActionBusy === 'cancel'}
                        disabled={runActionBusy !== null && runActionBusy !== 'cancel'}
                        onClick={() => void handleRunAction('cancel', activeDetail)}
                      >
                        {t('automations.cancelRun')}
                      </Button>
                    )}
                    {onOpenThread && activeDetail.thread_id && (
                      <Button
                        variant={activeDetail.status === 'needs_review' ? 'secondary' : 'primary'}
                        iconAfter="north_east"
                        onClick={() => {
                          if (activeDetail.thread_id) void onOpenThread(activeDetail.thread_id);
                        }}
                      >
                        {t('automations.openInConversation')}
                      </Button>
                    )}
                  </div>
                </div>

                {activeDetail.error_message && (
                  <div className="rounded border border-hairline bg-diff-del-bg px-gutter-md py-gutter-xs font-body text-body-sm text-diff-del">
                    <strong>{t('automations.errorLabel')}: </strong>
                    {activeDetail.error_message}
                  </div>
                )}

                {activeDetail.summary && (
                  <section className="flex flex-col gap-gutter-xs">
                    <h3 className="font-title text-title-sm text-on-surface">
                      {t('automations.summaryTitle')}
                    </h3>
                    <p className="rounded border border-hairline bg-surface-container-low px-gutter-md py-gutter-sm font-body text-body-md text-on-surface whitespace-pre-wrap selectable">
                      {activeDetail.summary}
                    </p>
                  </section>
                )}

                <section className="flex flex-col gap-gutter-xs">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-title text-title-sm text-on-surface">
                      {t('automations.diffPreviewTitle')}
                    </h3>
                    {activeDetail.diff_add || activeDetail.diff_del ? (
                      <Delta add={activeDetail.diff_add ?? 0} del={activeDetail.diff_del ?? 0} />
                    ) : null}
                  </div>
                  {selectedRunDetail?.diffLoading ? (
                    <DelayedSkeleton loading rows={8} variant="code" />
                  ) : selectedRunDetail?.diff?.diff ? (
                    <div className="flex flex-col gap-1">
                      <UnifiedDiffBox diff={selectedRunDetail.diff.diff} />
                      {selectedRunDetail.diff.truncated && (
                        <span className="font-body text-body-sm text-on-surface-variant">
                          {t('automations.diffTruncated')}
                        </span>
                      )}
                    </div>
                  ) : (
                    <div className="rounded border border-hairline bg-surface-container-low/60 px-gutter-md py-gutter-sm font-body text-body-sm text-on-surface-variant">
                      {t('automations.noDiffText')}
                    </div>
                  )}
                </section>
              </>
            )}
          </ScrollArea>
        </div>
  );
});
