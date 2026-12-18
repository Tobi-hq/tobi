/**
 * Plan-mode checklist bar above the composer and interactive plan approval card
 * shown inline at the bottom of `ThreadView`.
 */
import { memo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { PendingPlanApproval, PlanStepItem } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, ExpandChevron, Expandable, Icon, ScrollArea, ScrollableTextarea, cx } from '../ui';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function stepIcon(
  status: PlanStepItem['status'],
  running: boolean,
): { name: string; cls: string; spin?: boolean } {
  switch (status) {
    case 'done':
      return { name: 'check_circle', cls: 'text-status-add' };
    case 'in_progress':
      if (!running) {
        return { name: 'pause_circle', cls: 'text-on-surface-variant' };
      }
      return { name: 'progress_activity', cls: 'text-status-running', spin: true };
    case 'abandoned':
      return { name: 'cancel', cls: 'text-on-surface-variant/60' };
    case 'pending':
    default:
      return { name: 'radio_button_unchecked', cls: 'text-on-surface-variant' };
  }
}

// ---------------------------------------------------------------------------
// Components
// ---------------------------------------------------------------------------

/** Collapsible plan step checklist bar pinned above the prompt composer. */
export const PlanChecklistBar = memo(function PlanChecklistBar({
  goal,
  steps,
  running = false,
}: {
  goal?: string;
  steps: PlanStepItem[];
  running?: boolean;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [everOpened, setEverOpened] = useState(false);
  const [dismissedSig, setDismissedSig] = useState<string | null>(null);

  if (!steps || steps.length === 0) return null;

  const sig = `${goal ?? ''}::${steps.map((s) => `${s.index}:${s.status}:${s.title}`).join('|')}`;
  if (dismissedSig === sig) return null;

  const doneCount = steps.filter((s) => s.status === 'done').length;
  const activeStep = steps.find((s) => s.status === 'in_progress');

  return (
    <div className="mb-2 rounded-xl border border-hairline bg-surface-container-low/80 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() =>
            setOpen((v) => {
              const next = !v;
              if (next) setEverOpened(true);
              return next;
            })
          }
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-rel-related text-left"
        >
          <ExpandChevron open={open} size={14} />
          <Icon name="assignment" size={14} className="shrink-0 text-on-surface-variant" />
          <span className="truncate font-label text-label-md text-on-surface">
            {goal || t('plan.checklistTitle')}
          </span>
          {!open && activeStep && (
            <span className="truncate font-body text-body-sm text-on-surface-variant">
              · {activeStep.title}
            </span>
          )}
        </button>
        <div className="flex shrink-0 items-center gap-1">
          <span className="font-code text-code-sm tabular-nums text-on-surface-variant">
            {doneCount}/{steps.length}
          </span>
          {!running && (
            <button
              type="button"
              aria-label={t('common.dismiss')}
              title={t('common.dismiss')}
              onClick={() => setDismissedSig(sig)}
              className="inline-flex h-5 w-5 items-center justify-center rounded text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="close" size={13} />
            </button>
          )}
        </div>
      </div>

      <Expandable open={open}>
        {(open || everOpened) && (
          <ScrollArea
            axis="y"
            variant="compact"
            noEndClearance
            className="mt-2 border-t border-hairline/70"
            viewportClassName="flex max-h-40 flex-col gap-1 pt-2"
          >
            {steps.map((s) => {
              const ic = stepIcon(s.status, running);
              return (
                <div key={`${s.index}:${s.title}`} className="flex items-start gap-rel-related">
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon name={ic.name} size={14} spin={ic.spin} className={ic.cls} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <span
                      className={cx(
                        'font-body text-body-sm',
                        s.status === 'abandoned'
                          ? 'line-through text-on-surface-variant/60'
                          : s.status === 'done'
                            ? 'text-on-surface-variant'
                            : 'text-on-surface',
                      )}
                    >
                      {s.title}
                    </span>
                    {s.detail && (
                      <p className="font-body text-body-sm text-on-surface-variant/80">{s.detail}</p>
                    )}
                  </div>
                </div>
              );
            })}
          </ScrollArea>
        )}
      </Expandable>
    </div>
  );
});

/** Interactive plan approval card allowing approve, revise-with-feedback, or reject via RPC. */
export const PlanReviewCard = memo(function PlanReviewCard({
  approval,
  client,
  threadId,
  onOpenPlanDoc,
}: {
  approval: PendingPlanApproval;
  client: TobiRpcClient;
  threadId: string;
  onOpenPlanDoc?: () => void;
}) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const [reviseOpen, setReviseOpen] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState<string | null>(null);

  async function resolve(decision: 'approve' | 'revise' | 'reject', note?: string) {
    setBusy(true);
    setError(null);
    try {
      await client.call('plan.resolve', {
        thread_id: threadId,
        approval_id: approval.approval_id,
        decision,
        feedback: note?.trim() ? note.trim() : undefined,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mb-0 rounded-2xl border border-hairline bg-surface-container-lowest shadow-popover overflow-hidden">
      <div className="flex items-start gap-rel-sibling px-inset-md py-inset-sm">
        <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Icon name="assignment" size={15} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-rel-related">
            <span className="font-title text-title-sm text-on-surface truncate">
              {approval.title || t('plan.reviewTitle')}
            </span>
            <span className="shrink-0 rounded-full border border-hairline bg-surface-container px-inset-xs py-0 leading-5 font-label text-[11px] text-on-surface-variant">
              {t('plan.awaitingApproval')}
            </span>
          </div>
          {approval.summary && (
            <p className="mt-rel-tight line-clamp-2 font-body text-body-sm text-on-surface-variant">
              {approval.summary}
            </p>
          )}
        </div>
      </div>

      {reviseOpen && (
        <div className="border-t border-hairline bg-surface-container-low/40 px-inset-md py-inset-sm">
          <ScrollableTextarea
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && !busy) {
                e.preventDefault();
                setReviseOpen(false);
                setFeedback('');
              } else if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !busy && feedback.trim()) {
                e.preventDefault();
                void resolve('revise', feedback);
              }
            }}
            placeholder={t('plan.revisePlaceholder')}
            rows={2}
            disabled={busy}
            autoFocus
            className="w-full resize-none rounded-lg border border-hairline bg-surface-container-lowest px-3 py-2 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
          />
        </div>
      )}

      {error && (
        <div className="border-t border-hairline px-inset-md py-inset-xs font-body text-body-sm text-error">
          {error}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-rel-related border-t border-hairline bg-surface-container-low/40 px-inset-md py-inset-sm">
        <div className="flex min-w-0 flex-1 items-center">
          {onOpenPlanDoc ? (
            <Button
              variant="ghost"
              size="sm"
              icon="description"
              title={approval.plan_file || 'plan.md'}
              onClick={onOpenPlanDoc}
            >
              {t('plan.viewInSidebar')}
            </Button>
          ) : (
            <span
              title={approval.plan_file || 'plan.md'}
              className="min-w-0 truncate font-code text-code-sm text-on-surface-variant"
            >
              {approval.plan_file ? approval.plan_file : 'plan.md'}
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {reviseOpen ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => {
                  setReviseOpen(false);
                  setFeedback('');
                }}
              >
                {t('common.back')}
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={busy}
                disabled={busy || !feedback.trim()}
                onClick={() => void resolve('revise', feedback)}
              >
                {t('plan.sendRevisions')}
              </Button>
            </>
          ) : (
            <>
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => void resolve('reject')}
              >
                {t('plan.reject')}
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={busy}
                onClick={() => setReviseOpen(true)}
              >
                {t('plan.requestChanges')}
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={busy}
                disabled={busy}
                onClick={() => void resolve('approve')}
              >
                {t('plan.approveAndExecute')}
              </Button>
            </>
          )}
        </div>
      </div>
    </div>
  );
});
