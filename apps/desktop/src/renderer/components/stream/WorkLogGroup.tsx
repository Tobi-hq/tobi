/**
 * Collapsible work-log container grouping intermediate tool calls and agent
 * narration within a single turn.
 *
 * Uses `React.memo`, lazy-mounts its expanded step list, and distinguishes
 * `cancelled` / `failed` / `running` tool call states cleanly.
 */
import { memo, useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ActivityEvent,
  PluginUiViewDescriptor,
  SlotConflict,
} from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import type { PlanDocument } from '../inspector/FilesPanes';
import { PluginSlotHost, resolveSlotEntries } from '../plugins/PluginSlotHost';
import { ExpandChevron, Expandable, Icon } from '../ui';
import { AssistantMessage } from './MarkdownView';
import { ToolRow } from './ToolCards';
import { ToolResultCards } from './ToolResultCards';
import { ViewedImagesStrip, extractViewedImages } from './ViewedImagesStrip';
import type { WorkStep } from './shareImage';
import {
  formatLocalizedToolSummary,
  formatTurnDuration,
  groupHeaderIcon,
  isImageTool,
  isToolCallCancelled,
  isToolCallFailed,
  isToolCallRunning,
} from './toolClassify';

// ---------------------------------------------------------------------------
// Helpers & Memoized Step Subcomponent
// ---------------------------------------------------------------------------

function summarizeLivePreview(steps: WorkStep[]): string {
  for (let i = steps.length - 1; i >= 0; i -= 1) {
    const s = steps[i];
    if (s.kind === 'tools') {
      const runningCalls = s.calls.filter((c) => isToolCallRunning(c));
      const active =
        runningCalls[runningCalls.length - 1] ??
        s.calls[s.calls.length - 1];
      if (!active) continue;
      const args = active.arguments ?? {};
      const detail =
        (typeof args.command === 'string' && args.command) ||
        (typeof args.path === 'string' && args.path) ||
        (typeof args.file_path === 'string' && args.file_path) ||
        (typeof args.pattern === 'string' && args.pattern) ||
        '';
      const clean = detail.replace(/\s+/g, ' ').trim();
      const base = clean ? `${active.tool_name}: ${clean}` : active.tool_name;
      return runningCalls.length > 1 ? `[×${runningCalls.length}] ${base}` : base;
    }
    const line = s.text.replace(/\s+/g, ' ').trim();
    if (line) return line;
  }
  return '';
}

const WorkLogNarration = memo(function WorkLogNarration({
  step,
  onContextMenu,
}: {
  step: Extract<WorkStep, { kind: 'narration' }>;
  onContextMenu?: (e: React.MouseEvent, text: string) => void;
}) {
  const handleContextMenu = useCallback(
    (e: React.MouseEvent) => onContextMenu?.(e, step.text),
    [onContextMenu, step.text],
  );
  return (
    <div className="opacity-85">
      <AssistantMessage
        text={step.text}
        reasoning={step.reasoning}
        streaming={step.streaming}
        showActions={false}
        subdued
        onContextMenu={onContextMenu ? handleContextMenu : undefined}
      />
    </div>
  );
});

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a collapsible work-log accordion summarizing intermediate turn steps. */
export const WorkLogGroup = memo(function WorkLogGroup({
  steps,
  running,
  startedAtMs,
  client,
  threadId,
  slotEntries = [],
  slotConflicts = [],
  activity,
  onContextMenu,
  onOpenPlanDoc,
  onOpenFile,
}: {
  steps: WorkStep[];
  running: boolean;
  startedAtMs?: number;
  client: TobiRpcClient;
  threadId: string;
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  activity?: ActivityEvent | null;
  onContextMenu?: (e: React.MouseEvent, text: string) => void;
  onOpenPlanDoc?: (doc: PlanDocument) => void;
  onOpenFile?: (relPath: string) => void;
}) {
  const { t } = useI18n();
  const hasCustomRenderer = useMemo(
    () =>
      slotEntries.length > 0 &&
      steps.some(
        (s) =>
          s.kind === 'tools' &&
          s.calls.some(
            (c) =>
              resolveSlotEntries(slotEntries, 'conversation.tool_call', 'keyed', c.tool_name).length > 0,
          ),
      ),
    [slotEntries, steps],
  );
  const [open, setOpen] = useState(hasCustomRenderer);
  const [everOpened, setEverOpened] = useState(hasCustomRenderer);
  const [liveElapsedMs, setLiveElapsedMs] = useState<number>(() =>
    running && typeof startedAtMs === 'number' ? Math.max(0, Date.now() - startedAtMs) : 0,
  );

  useEffect(() => {
    if (!running || typeof startedAtMs !== 'number') return undefined;
    const tick = () => setLiveElapsedMs(Math.max(0, Date.now() - startedAtMs));
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [running, startedAtMs]);

  const { allCalls, narrationCount, hasFailed, hasCancelled } = useMemo(() => {
    const calls = [];
    let notes = 0;
    let failed = false;
    let cancelled = false;
    for (const s of steps) {
      if (s.kind === 'tools') {
        for (const c of s.calls) {
          calls.push(c);
          if (isToolCallFailed(c)) failed = true;
          else if (isToolCallCancelled(c)) cancelled = true;
        }
      } else {
        notes += 1;
      }
    }
    return { allCalls: calls, narrationCount: notes, hasFailed: failed, hasCancelled: cancelled };
  }, [steps]);

  const headerSummary = useMemo(() => {
    const toolSummary =
      allCalls.length > 0
        ? formatLocalizedToolSummary(allCalls, (k, v) => t(k as MsgKey, v))
        : '';
    const notePart =
      narrationCount > 0 ? t('stream.workLogNotes', { count: narrationCount }) : '';
    if (toolSummary && notePart) return `${toolSummary} · ${notePart}`;
    return toolSummary || notePart || t('stream.workLogRunning');
  }, [allCalls, narrationCount, t]);

  const headerIcon = useMemo(() => groupHeaderIcon(allCalls), [allCalls]);
  const viewedImages = useMemo(() => extractViewedImages(allCalls), [allCalls]);
  const isOnlyImageViews =
    narrationCount === 0 &&
    allCalls.length > 0 &&
    viewedImages.length > 0 &&
    allCalls.every((c) => isImageTool(c));

  const livePreview = useMemo(
    () => (running && !open ? summarizeLivePreview(steps) : ''),
    [open, running, steps],
  );

  const toggleOpen = () => {
    setOpen((v) => {
      const next = !v;
      if (next) setEverOpened(true);
      return next;
    });
  };

  const isOnlyAskUserQuestion =
    narrationCount === 0 &&
    allCalls.length > 0 &&
    allCalls.every((c) => c.tool_name === 'ask_user_question');

  if (isOnlyAskUserQuestion) {
    const lastCall = allCalls[allCalls.length - 1];
    const rawQs = lastCall?.arguments?.questions;
    const qCount = Array.isArray(rawQs) && rawQs.length > 0 ? rawQs.length : 1;
    const stillRunning = running || (lastCall ? isToolCallRunning(lastCall) : false);
    if (stillRunning) {
      return (
        <div className="flex flex-col gap-1 py-1 font-body text-body-sm text-on-surface-variant">
          <span>{t('question.askingStatus', { count: qCount })}</span>
          <span>{t('question.waitingForInput')}</span>
        </div>
      );
    }
    const skipped = lastCall
      ? lastCall.ok === false || isToolCallFailed(lastCall) || isToolCallCancelled(lastCall)
      : false;
    return (
      <div className="py-1 font-body text-body-sm text-on-surface-variant">
        <span>{skipped ? t('question.skippedStatus') : t('question.answeredStatus', { count: qCount })}</span>
      </div>
    );
  }

  const isOnlyRenderWidget =
    narrationCount === 0 &&
    allCalls.length > 0 &&
    allCalls.every((c) => c.tool_name === 'render_widget');

  if (isOnlyRenderWidget) {
    const lastCall = allCalls[allCalls.length - 1];
    const stillRunning = running || (lastCall ? isToolCallRunning(lastCall) : false);
    if (stillRunning) {
      return (
        <div className="py-1 font-body text-body-sm text-on-surface-variant">
          <span>{t('widget.generatingStatus')}</span>
        </div>
      );
    }
    const failedOrCancelled = lastCall
      ? lastCall.ok === false || isToolCallFailed(lastCall) || isToolCallCancelled(lastCall)
      : false;
    if (!failedOrCancelled) {
      return null;
    }
  }

  if (isOnlyImageViews) {
    return (
      <div className="flex flex-col gap-1 py-1">
        <ViewedImagesStrip
          images={viewedImages}
          client={client}
          threadId={threadId}
          defaultOpen
          showHeader
        />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1 py-1">
      <button
        type="button"
        onClick={toggleOpen}
        aria-expanded={open}
        className="inline-flex max-w-full items-center gap-2 self-start rounded px-1 py-1 -ml-1 text-left text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface"
      >
        <Icon name={headerIcon} size={15} className="shrink-0 text-on-surface-variant/80" />
        <span className="truncate font-body text-body-sm tabular-nums">{headerSummary}</span>
        <ExpandChevron open={open} size={14} className="shrink-0 text-on-surface-variant/75" />
        {!running && hasFailed && (
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-diff-del-bg px-2 py-0 leading-4 font-label text-[11px] text-diff-del">
            <Icon name="error" size={12} />
            <span>{t('stream.toolFailed' as MsgKey)}</span>
          </span>
        )}
        {!running && hasCancelled && (
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0 leading-4 font-label text-[11px] text-amber-600 dark:text-amber-400">
            <Icon name="cancel" size={12} />
            <span>{t('stream.toolCancelled' as MsgKey)}</span>
          </span>
        )}
        {running && (
          <span className="inline-flex shrink-0 items-center gap-1 font-label text-[11px] tabular-nums text-on-surface-variant/80">
            <Icon name="progress_activity" size={13} spin className="shrink-0 text-status-running" />
            {typeof startedAtMs === 'number' && (
              <span>{formatTurnDuration(liveElapsedMs, true)}</span>
            )}
          </span>
        )}
      </button>

      {livePreview && (
        <div className="ml-2 border-l border-hairline/70 pl-3 font-code text-code-sm text-on-surface-variant/85 truncate">
          {livePreview}
        </div>
      )}

      <Expandable open={open}>
        {(open || everOpened) && (
          <div className="mt-1 ml-2 flex flex-col gap-1 border-l border-hairline/70 pl-3">
            {steps.map((s) =>
              s.kind === 'tools' ? (
                <div key={s.id} className="flex flex-col gap-1">
                  {s.calls.map((c) => (
                    <PluginSlotHost
                      key={c.item_id}
                      client={client}
                      entries={slotEntries}
                      conflicts={slotConflicts}
                      slot="conversation.tool_call"
                      mode="keyed"
                      slotKey={c.tool_name}
                      threadId={threadId}
                      activity={activity}
                      renderParams={{
                        tool_name: c.tool_name,
                        item_id: c.item_id,
                        turn_id: c.turn_id,
                        status: c.status,
                        arguments: c.arguments ?? {},
                        stdout: c.stdout,
                        stderr: c.stderr,
                        ok: c.ok,
                        exit_code: c.exit_code,
                      }}
                      fallback={
                        <ToolRow
                          call={c}
                          client={client}
                          threadId={threadId}
                          onOpenPlanDoc={onOpenPlanDoc}
                          onOpenFile={onOpenFile}
                        />
                      }
                    />
                  ))}
                </div>
              ) : (
                <WorkLogNarration key={s.id} step={s} onContextMenu={onContextMenu} />
              ),
            )}
          </div>
        )}
      </Expandable>
      {viewedImages.length > 0 && (
        <div className="mt-1">
          <ViewedImagesStrip
            images={viewedImages}
            client={client}
            threadId={threadId}
            defaultOpen
            showHeader
          />
        </div>
      )}
      <ToolResultCards calls={allCalls} onOpenFile={onOpenFile} />
    </div>
  );
});
