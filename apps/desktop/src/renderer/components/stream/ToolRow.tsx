/**
 * Single tool invocation line (`ToolRow`) with distinct status badges
 * (`cancelled`, `failed`, `running`), lazy-mounted expandable detail card,
 * and `React.memo` isolation.
 */
import { memo, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ToolCallItem } from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import type { PlanDocument } from '../inspector/FilesPanes';
import { Delta, ExpandChevron, Expandable, Icon, MiddleTruncate, cx } from '../ui';
import { PlanToolCard } from './PlanToolCard';
import {
  EditToolCard,
  GenericToolCard,
  ReadOrSearchToolCard,
  RunToolCard,
} from './ToolDetailCards';
import {
  EMPTY_TOOL_ARGS,
  classifyTool,
  deltaOfTool,
  isListTool,
  isSearchTool,
  isToolCallCancelled,
  isToolCallFailed,
  isToolCallRunning,
  lineRangeOfTool,
  pathOfTool,
  runPurposeOfTool,
  scopeOfTool,
  strOr,
  tryParseJsonRecord,
} from './toolClassify';

/** Renders a single tool invocation row and lazy-mounts its expanded detail card. */
export const ToolRow = memo(function ToolRow({
  call,
  client,
  threadId,
  onOpenPlanDoc,
  onOpenFile,
}: {
  call: ToolCallItem;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenPlanDoc?: (doc: PlanDocument) => void;
  onOpenFile?: (relPath: string) => void;
}) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const [everExpanded, setEverExpanded] = useState(false);
  const [copiedCmd, setCopiedCmd] = useState(false);

  const kind = classifyTool(call.tool_name);
  const searchTool = isSearchTool(call.tool_name);
  const listTool = isListTool(call.tool_name);
  const target = pathOfTool(call);
  const secondaryScope = scopeOfTool(call, target);
  const lineRange = kind === 'read' && !searchTool && !listTool ? lineRangeOfTool(call) : null;
  const delta = deltaOfTool(call);

  const isRunning = isToolCallRunning(call);
  const isCancelled = isToolCallCancelled(call);
  const isFailed = isToolCallFailed(call);

  const args = call.arguments ?? EMPTY_TOOL_ARGS;
  const planName = kind === 'plan' ? call.tool_name.toLowerCase() : '';
  const parsedPlanOut = useMemo(
    () => (kind === 'plan' ? tryParseJsonRecord(call.stdout) : null),
    [kind, call.stdout],
  );
  const planDecision = parsedPlanOut ? strOr(parsedPlanOut.decision) : null;
  const planSummaryBadge = useMemo(() => {
    if (kind !== 'plan') return null;
    if (planName === 'update_plan') {
      const goal = strOr(parsedPlanOut?.goal) ?? strOr(args.goal);
      const rawSteps = Array.isArray(parsedPlanOut?.steps)
        ? parsedPlanOut.steps
        : Array.isArray(args.steps)
          ? args.steps
          : [];
      const done = rawSteps.filter(
        (s) => s && typeof s === 'object' && (s as Record<string, unknown>).status === 'done',
      ).length;
      return {
        text: goal,
        pill: rawSteps.length > 0 ? `${done}/${rawSteps.length}` : null,
        pillTone: 'neutral' as const,
      };
    }
    if (planName === 'exit_plan_mode') {
      const title = strOr(args.title);
      let pill: string | null = null;
      let pillTone: 'ok' | 'warn' | 'muted' | 'neutral' = 'neutral';
      if (planDecision === 'approve') {
        pill = t('plan.decisionApproved');
        pillTone = 'ok';
      } else if (planDecision === 'revise') {
        pill = t('plan.decisionRevise');
        pillTone = 'warn';
      } else if (planDecision === 'reject') {
        pill = t('plan.decisionRejected');
        pillTone = 'muted';
      } else if (isRunning) {
        pill = t('plan.decisionPending');
        pillTone = 'warn';
      }
      return { text: title, pill, pillTone };
    }
    if (planName === 'enter_plan_mode') {
      const reason = strOr(args.reason);
      const modeOn =
        typeof parsedPlanOut?.plan_mode === 'boolean' ? parsedPlanOut.plan_mode : true;
      return {
        text: reason,
        pill: modeOn ? t('plan.modeEnabled') : t('plan.modeDisabled'),
        pillTone: modeOn ? ('ok' as const) : ('muted' as const),
      };
    }
    return null;
  }, [kind, planName, parsedPlanOut, args, planDecision, isRunning, t]);

  const verb =
    kind === 'plan'
      ? planName === 'enter_plan_mode'
        ? t('plan.toolEnter')
        : planName === 'update_plan'
          ? t('plan.toolUpdate')
          : planName === 'exit_plan_mode'
            ? t('plan.toolExit')
            : call.tool_name
      : kind === 'edit'
        ? 'Edited'
        : kind === 'run'
          ? isRunning
            ? t('stream.verbRunning')
            : t('stream.verbRan')
          : searchTool
            ? 'Searched'
            : listTool
              ? 'Listed'
              : kind === 'read'
                ? 'Read'
                : call.tool_name;
  const icon =
    kind === 'plan'
      ? 'assignment'
      : kind === 'edit'
        ? 'edit'
        : kind === 'run'
          ? 'terminal'
          : searchTool
            ? 'search'
            : listTool
              ? 'folder_open'
              : kind === 'read'
                ? 'description'
                : 'extension';

  const runPurpose = kind === 'run' ? runPurposeOfTool(call) : null;
  const cmd =
    kind === 'run'
      ? typeof args.command === 'string'
        ? args.command
        : typeof args.cmd === 'string'
          ? args.cmd
          : null
      : null;

  const hasEditContent =
    kind === 'edit' &&
    (Boolean(call.stdout) ||
      typeof args.patch === 'string' ||
      typeof args.diff === 'string' ||
      typeof args.content === 'string' ||
      typeof args.new_str === 'string');

  const hasReadOutput = kind === 'read' && !searchTool && !listTool && Boolean(call.stdout);
  const hasOutput = Boolean(call.stdout || call.stderr);
  const otherEntries = useMemo(
    () =>
      kind === 'other'
        ? Object.entries(args).filter(([, v]) => v !== undefined && v !== null && v !== '')
        : [],
    [args, kind],
  );
  const hasDetail =
    kind === 'run'
      ? cmd !== null || hasOutput
      : kind === 'edit'
        ? hasEditContent || Boolean(call.stderr)
        : kind === 'read'
          ? hasOutput
          : otherEntries.length > 0 || hasOutput;

  const planSoftReject =
    planName === 'exit_plan_mode' && (planDecision === 'reject' || planDecision === 'revise');
  const showErrorIcon = isFailed && !planSoftReject;

  const copyCommand = () => {
    if (!cmd) return;
    void navigator.clipboard?.writeText(cmd);
    setCopiedCmd(true);
    window.setTimeout(() => setCopiedCmd(false), 1200);
  };

  return (
    <div className="flex flex-col gap-gutter-2xs">
      <button
        type="button"
        disabled={!hasDetail}
        aria-expanded={hasDetail ? expanded : undefined}
        onClick={() => {
          if (!hasDetail) return;
          setExpanded((v) => {
            const next = !v;
            if (next) setEverExpanded(true);
            return next;
          });
        }}
        className={cx(
          'flex min-w-0 w-full items-center gap-gutter-xs text-left rounded px-gutter-2xs py-0 -mx-gutter-2xs',
          hasDetail && 'hover:bg-surface-container-low cursor-pointer',
          !hasDetail && 'cursor-default',
        )}
      >
        <Icon name={icon} size={16} className="text-on-surface-variant shrink-0" />
        <span className="font-body text-body-sm text-on-surface-variant shrink-0">{verb}</span>
        {kind === 'plan' && planSummaryBadge?.text && (
          <span className="min-w-0 truncate text-body-sm text-on-surface max-w-[360px]">
            {planSummaryBadge.text}
          </span>
        )}
        {kind === 'plan' && planSummaryBadge?.pill && (
          <span
            className={cx(
              'shrink-0 rounded-full px-inset-xs py-0 leading-5 font-label text-[11px] tabular-nums',
              planSummaryBadge.pillTone === 'ok' && 'bg-diff-add-bg text-diff-add',
              planSummaryBadge.pillTone === 'warn' && 'bg-status-running/15 text-status-running',
              planSummaryBadge.pillTone === 'muted' && 'bg-surface-container text-on-surface-variant',
              planSummaryBadge.pillTone === 'neutral' && 'bg-surface-container-low text-on-surface-variant',
            )}
          >
            {planSummaryBadge.pill}
          </span>
        )}
        {kind === 'run' && runPurpose ? (
          <span
            title={runPurpose}
            className="min-w-0 truncate font-body text-body-sm text-on-surface max-w-[460px]"
          >
            {runPurpose}
          </span>
        ) : (
          kind !== 'plan' &&
          target && (
            <code className="inline-flex min-w-0 max-w-[380px] rounded-sm bg-surface-container-low px-gutter-2xs font-code text-code-sm text-on-surface">
              {kind === 'read' || kind === 'edit' ? (
                <MiddleTruncate text={target} mode="path" className="max-w-full" />
              ) : (
                <span className="truncate">{target}</span>
              )}
            </code>
          )
        )}
        {lineRange && (
          <span className="rounded-sm bg-surface-container px-1 py-0 font-code text-[11px] text-on-surface-variant tabular-nums shrink-0">
            {lineRange}
          </span>
        )}
        {secondaryScope && (
          <span
            title={secondaryScope}
            className="min-w-0 shrink truncate whitespace-nowrap max-w-[260px] font-code text-[11px] text-on-surface-variant"
          >
            {secondaryScope}
          </span>
        )}
        {delta && <Delta add={delta.add} del={delta.del} />}
        {kind === 'run' && call.exit_code != null && call.exit_code !== 0 && (
          <span className="font-code text-code-sm text-diff-del shrink-0">exit {call.exit_code}</span>
        )}
        {isCancelled && (
          <span className="inline-flex shrink-0 items-center gap-rel-tight rounded-full bg-amber-500/15 px-inset-xs py-0 leading-4 font-label text-[11px] text-amber-600 dark:text-amber-400">
            <Icon name="cancel" size={12} />
            <span>{t('stream.toolCancelled' as MsgKey)}</span>
          </span>
        )}
        {showErrorIcon && (
          <span className="inline-flex shrink-0 items-center gap-rel-tight rounded-full bg-diff-del-bg px-inset-xs py-0 leading-4 font-label text-[11px] text-diff-del">
            <Icon name="error" size={12} />
            <span>{t('stream.toolFailed' as MsgKey)}</span>
          </span>
        )}
        {isRunning && (
          <Icon name="progress_activity" size={13} spin className="text-status-running shrink-0" />
        )}
        {hasDetail && (
          <ExpandChevron open={expanded} size={14} className="ml-auto text-on-surface-variant" />
        )}
      </button>

      {hasDetail && (
        <Expandable open={expanded}>
          {(expanded || everExpanded) && (
            <div className="ml-5">
              {kind === 'plan' && (
                <PlanToolCard
                  toolName={call.tool_name}
                  args={args}
                  stdout={call.stdout}
                  stderr={call.stderr}
                  status={call.status}
                  onOpenPlanDoc={onOpenPlanDoc}
                />
              )}
              {kind === 'run' && (
                <RunToolCard
                  cmd={cmd}
                  args={args}
                  stdout={call.stdout}
                  stderr={call.stderr}
                  exitCode={call.exit_code}
                  completed={call.status === 'completed'}
                  cancelled={isCancelled}
                  failed={isFailed}
                  copiedCmd={copiedCmd}
                  onCopyCmd={copyCommand}
                />
              )}
              {kind === 'edit' && (
                <EditToolCard
                  args={args}
                  stdout={call.stdout}
                  stderr={call.stderr}
                  filePath={target || undefined}
                  client={client}
                  threadId={threadId}
                  onOpenFile={onOpenFile}
                />
              )}
              {kind === 'read' && (
                <ReadOrSearchToolCard
                  isCodeRead={hasReadOutput}
                  args={args}
                  stdout={call.stdout}
                  stderr={call.stderr}
                />
              )}
              {kind === 'other' && (
                <GenericToolCard args={otherEntries} stdout={call.stdout} stderr={call.stderr} />
              )}
            </div>
          )}
        </Expandable>
      )}
    </div>
  );
});
