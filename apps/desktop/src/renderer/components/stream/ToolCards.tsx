/**
 * Collapsible tool-call group (`ToolGroup`) and barrel re-exports for `ToolRow`,
 * `countToolCalls`, and `summarizeToolGroup`.
 */
import { memo, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ActivityEvent,
  PluginUiViewDescriptor,
  SlotConflict,
  ToolCallItem,
} from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import type { PlanDocument } from '../inspector/FilesPanes';
import { PluginSlotHost, resolveSlotEntries } from '../plugins/PluginSlotHost';
import { ExpandChevron, Expandable, Icon } from '../ui';
import { ToolResultCards } from './ToolResultCards';
import { ToolRow } from './ToolRow';
import { ViewedImagesStrip, extractViewedImages } from './ViewedImagesStrip';
import {
  EMPTY_TOOL_ARGS,
  countToolCalls,
  formatLocalizedToolSummary,
  groupHeaderIcon,
  isImageTool,
  isToolCallCancelled,
  isToolCallFailed,
  isToolCallRunning,
  summarizeToolGroup,
} from './toolClassify';

export { ToolRow, countToolCalls, summarizeToolGroup };

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a collapsible summary of consecutive tool calls with status badges. */
export const ToolGroup = memo(function ToolGroup({
  calls,
  client,
  threadId,
  slotEntries = [],
  slotConflicts = [],
  activity,
  onOpenPlanDoc,
  onOpenFile,
}: {
  calls: ToolCallItem[];
  client: TobiRpcClient;
  threadId: string;
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  activity?: ActivityEvent | null;
  onOpenPlanDoc?: (doc: PlanDocument) => void;
  onOpenFile?: (relPath: string) => void;
}) {
  const { t } = useI18n();
  const hasCustomRenderer = useMemo(
    () =>
      slotEntries.length > 0 &&
      calls.some(
        (c) => resolveSlotEntries(slotEntries, 'conversation.tool_call', 'keyed', c.tool_name).length > 0,
      ),
    [calls, slotEntries],
  );
  const [open, setOpen] = useState(hasCustomRenderer);
  const [everOpened, setEverOpened] = useState(hasCustomRenderer);
  const summaryText = useMemo(
    () => formatLocalizedToolSummary(calls, (k, v) => t(k as MsgKey, v)),
    [calls, t],
  );
  const headerIcon = useMemo(() => groupHeaderIcon(calls), [calls]);
  const viewedImages = useMemo(() => extractViewedImages(calls), [calls]);
  const isOnlyImageViews =
    calls.length > 0 && viewedImages.length > 0 && calls.every((c) => isImageTool(c));
  const running = calls.some((c) => isToolCallRunning(c));
  const hasFailed = !running && calls.some((c) => isToolCallFailed(c));
  const hasCancelled = !running && calls.some((c) => isToolCallCancelled(c));

  const toggleOpen = () => {
    setOpen((v) => {
      const next = !v;
      if (next) setEverOpened(true);
      return next;
    });
  };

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
        className="inline-flex max-w-full items-center gap-2 self-start rounded px-1 py-1 -ml-1 text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface"
      >
        <Icon name={headerIcon} size={15} className="shrink-0 text-on-surface-variant/80" />
        <span className="truncate font-body text-body-sm tabular-nums">{summaryText}</span>
        <ExpandChevron open={open} size={14} className="shrink-0 text-on-surface-variant/75" />
        {running && (
          <Icon name="progress_activity" size={13} spin className="text-status-running shrink-0" />
        )}
        {hasFailed && (
          <span className="inline-flex items-center gap-1 rounded-full bg-diff-del-bg px-2 py-0 leading-4 font-label text-[11px] text-diff-del">
            <Icon name="error" size={12} />
            <span>{t('stream.toolFailed' as MsgKey)}</span>
          </span>
        )}
        {hasCancelled && (
          <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0 leading-4 font-label text-[11px] text-amber-600 dark:text-amber-400">
            <Icon name="cancel" size={12} />
            <span>{t('stream.toolCancelled' as MsgKey)}</span>
          </span>
        )}
      </button>

      <Expandable open={open}>
        {(open || everOpened) && (
          <div className="ml-2 flex flex-col gap-1 border-l border-hairline/70 pl-3">
            {calls.map((c) => (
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
                  arguments: c.arguments ?? EMPTY_TOOL_ARGS,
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
      <ToolResultCards calls={calls} onOpenFile={onOpenFile} />
    </div>
  );
});
