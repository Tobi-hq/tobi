/**
 * Plan-mode tool call detail card (`enter_plan_mode`, `update_plan`, `exit_plan_mode`).
 */
import { memo, useMemo } from 'react';
import type { ToolCallItem } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { AnsiText } from '../ansi';
import type { PlanDocument } from '../inspector/FilesPanes';
import { Icon, ScrollArea, cx } from '../ui';
import { Markdown } from './MarkdownView';
import { formatJsonIfValid, strOr, tryParseJsonRecord } from './toolClassify';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

interface ParsedPlanStep {
  title: string;
  status: string;
  detail?: string;
}

function normalizePlanSteps(raw: unknown): ParsedPlanStep[] {
  if (!Array.isArray(raw)) return [];
  const out: ParsedPlanStep[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const obj = item as Record<string, unknown>;
    const title = strOr(obj.title) ?? strOr(obj.name);
    if (!title) continue;
    const status = strOr(obj.status) ?? 'pending';
    const detail = strOr(obj.detail) ?? undefined;
    out.push({ title, status, detail });
  }
  return out;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/** Renders structured plan steps, review decisions, and plan markdown previews. */
export const PlanToolCard = memo(function PlanToolCard({
  toolName,
  args,
  stdout,
  stderr,
  status,
  onOpenPlanDoc,
}: {
  toolName: string;
  args: Record<string, unknown>;
  stdout?: string;
  stderr?: string;
  status?: ToolCallItem['status'];
  onOpenPlanDoc?: (doc: PlanDocument) => void;
}) {
  const { t } = useI18n();
  const n = toolName.toLowerCase();
  const parsed = useMemo(() => tryParseJsonRecord(stdout), [stdout]);

  if (n === 'update_plan') {
    const goal = strOr(parsed?.goal) ?? strOr(args.goal);
    const steps = normalizePlanSteps(parsed?.steps ?? args.steps);
    const done = steps.filter((s) => s.status === 'done').length;
    return (
      <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
        <div className="flex items-center justify-between gap-2 border-b border-hairline/70 bg-surface-container-low/70 px-3 py-2">
          <span className="min-w-0 truncate font-body text-body-sm font-medium text-on-surface">
            {goal ?? t('plan.checklistTitle')}
          </span>
          {steps.length > 0 && (
            <span className="shrink-0 rounded-full bg-surface-container px-inset-xs py-0 leading-5 font-label text-[11px] text-on-surface-variant tabular-nums">
              {t('plan.stepCount', { done, total: steps.length })}
            </span>
          )}
        </div>
        {steps.length > 0 && (
          <div className="flex flex-col gap-rel-related px-inset-sm py-inset-xs">
            {steps.map((step, idx) => {
              const isDone = step.status === 'done';
              const isActive = step.status === 'in_progress';
              const isCancelled = step.status === 'cancelled';
              const stepIcon = isDone
                ? 'check_circle'
                : isActive
                  ? 'progress_activity'
                  : isCancelled
                    ? 'cancel'
                    : 'radio_button_unchecked';
              return (
                <div key={`${idx}-${step.title}`} className="flex items-start gap-rel-related">
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon
                      name={stepIcon}
                      size={15}
                      spin={isActive}
                      className={cx(
                        isDone && 'text-diff-add',
                        isActive && 'text-status-running',
                        (isCancelled || (!isDone && !isActive)) && 'text-on-surface-variant',
                      )}
                    />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div
                      className={cx(
                        'font-body text-body-sm text-on-surface',
                        (isDone || isCancelled) && 'line-through text-on-surface-variant',
                      )}
                    >
                      {step.title}
                    </div>
                    {step.detail && (
                      <div className="font-body text-[12px] text-on-surface-variant break-words">
                        {step.detail}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {!parsed && stdout && (
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="border-t border-hairline/60"
            viewportClassName="max-h-48 p-3"
          >
            <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
              {formatJsonIfValid(stdout)}
            </pre>
          </ScrollArea>
        )}
        {stderr && (
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="border-t border-hairline/60 bg-diff-del-bg"
            viewportClassName="max-h-40 p-3"
          >
            <pre className="whitespace-pre-wrap font-code text-code-sm text-diff-del selectable">
              <AnsiText text={stderr} className="text-diff-del" />
            </pre>
          </ScrollArea>
        )}
      </div>
    );
  }

  if (n === 'exit_plan_mode') {
    const title = strOr(args.title) ?? t('plan.reviewTitle');
    const summary = strOr(args.summary);
    const planMd = strOr(args.plan);
    const decision = strOr(parsed?.decision);
    const feedback = strOr(parsed?.feedback);
    const planFile = strOr(parsed?.plan_file);
    const message = strOr(parsed?.message);

    let badgeLabel: string | null = null;
    let badgeTone = 'bg-surface-container text-on-surface-variant';
    if (decision === 'approve') {
      badgeLabel = t('plan.decisionApproved');
      badgeTone = 'bg-diff-add-bg text-diff-add';
    } else if (decision === 'revise') {
      badgeLabel = t('plan.decisionRevise');
      badgeTone = 'bg-status-running/15 text-status-running';
    } else if (decision === 'reject') {
      badgeLabel = t('plan.decisionRejected');
      badgeTone = 'bg-surface-container text-on-surface-variant';
    } else if (status !== 'completed') {
      badgeLabel = t('plan.decisionPending');
      badgeTone = 'bg-status-running/15 text-status-running';
    }

    return (
      <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline/70 bg-surface-container-low/70 px-3 py-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate font-body text-body-sm font-medium text-on-surface">
              {title}
            </span>
            {badgeLabel && (
              <span className={cx('shrink-0 rounded-full px-inset-xs py-0 leading-5 font-label text-[11px]', badgeTone)}>
                {badgeLabel}
              </span>
            )}
          </div>
          {planMd && onOpenPlanDoc && (
            <button
              type="button"
              onClick={() =>
                onOpenPlanDoc({
                  title,
                  path: planFile || 'plan.md',
                  content: planMd,
                })
              }
              className="inline-flex shrink-0 items-center gap-rel-tight rounded px-inset-xs py-inset-micro font-label text-[11px] text-on-surface-variant hover:bg-surface-container hover:text-on-surface transition-colors cursor-pointer"
            >
              <Icon name="description" size={13} />
              <span>{t('plan.viewInSidebar')}</span>
            </button>
          )}
        </div>

        {summary && (
          <div className="px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {summary}
          </div>
        )}

        {feedback && (
          <div className="mx-inset-sm mb-inset-xs rounded-md border border-hairline bg-surface-container-low/70 px-inset-sm py-inset-xs">
            <div className="font-label text-[11px] text-on-surface-variant">
              {t('plan.feedbackLabel')}
            </div>
            <div className="font-body text-body-sm text-on-surface whitespace-pre-wrap selectable">
              {feedback}
            </div>
          </div>
        )}

        {planMd && (
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="border-t border-hairline/60"
            viewportClassName="max-h-60 px-inset-sm py-inset-xs text-body-sm selectable"
          >
            <Markdown text={planMd} />
          </ScrollArea>
        )}

        {message && (
          <div className="border-t border-hairline/60 bg-surface-container-low/40 px-inset-sm py-inset-xs font-body text-[12px] text-on-surface-variant selectable">
            {message}
          </div>
        )}

        {!parsed && stdout && (
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="border-t border-hairline/60"
            viewportClassName="max-h-48 p-3"
          >
            <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
              {formatJsonIfValid(stdout)}
            </pre>
          </ScrollArea>
        )}

        {stderr && (
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="border-t border-hairline/60 bg-diff-del-bg"
            viewportClassName="max-h-40 p-3"
          >
            <pre className="whitespace-pre-wrap font-code text-code-sm text-diff-del selectable">
              <AnsiText text={stderr} className="text-diff-del" />
            </pre>
          </ScrollArea>
        )}
      </div>
    );
  }

  const reason = strOr(args.reason);
  const planMode = typeof parsed?.plan_mode === 'boolean' ? parsed.plan_mode : null;
  const message = strOr(parsed?.message);
  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
      <div className="flex items-center justify-between gap-2 border-b border-hairline/70 bg-surface-container-low/70 px-3 py-2">
        <span className="font-body text-body-sm font-medium text-on-surface">
          {t('plan.toolEnter')}
        </span>
        <span
          className={cx(
            'shrink-0 rounded-full px-inset-xs py-0 leading-5 font-label text-[11px]',
            planMode === false
              ? 'bg-surface-container text-on-surface-variant'
              : 'bg-diff-add-bg text-diff-add',
          )}
        >
          {planMode === false ? t('plan.modeDisabled') : t('plan.modeEnabled')}
        </span>
      </div>
      {(reason || message) && (
        <div className="flex flex-col gap-1 px-3 py-2 font-body text-body-sm text-on-surface-variant selectable">
          {reason && <div>{reason}</div>}
          {message && <div className="text-[12px]">{message}</div>}
        </div>
      )}
      {!parsed && stdout && (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="border-t border-hairline/60"
          viewportClassName="max-h-48 p-3"
        >
          <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
            {formatJsonIfValid(stdout)}
          </pre>
        </ScrollArea>
      )}
      {stderr && (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="border-t border-hairline/60 bg-diff-del-bg"
          viewportClassName="max-h-40 p-3"
        >
          <pre className="whitespace-pre-wrap font-code text-code-sm text-diff-del selectable">
            <AnsiText text={stderr} className="text-diff-del" />
          </pre>
        </ScrollArea>
      )}
    </div>
  );
});
