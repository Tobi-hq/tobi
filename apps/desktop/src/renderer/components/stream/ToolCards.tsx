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
import {
  EMPTY_TOOL_ARGS,
  countToolCalls,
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
  const summaryText = useMemo(() => summarizeToolGroup(calls), [calls]);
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

  return (
    <div className="flex flex-col gap-gutter-xs">
      <button
        type="button"
        onClick={toggleOpen}
        aria-expanded={open}
        className="inline-flex items-center gap-gutter-2xs self-start rounded px-gutter-2xs py-gutter-2xs -ml-gutter-2xs text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container-low hover:text-on-surface"
      >
        <ExpandChevron open={open} size={16} />
        <span className="font-label text-label-md tabular-nums">{summaryText}</span>
        {running && (
          <Icon name="progress_activity" size={13} spin className="text-status-running" />
        )}
        {hasFailed && (
          <span className="inline-flex items-center gap-rel-tight rounded-full bg-diff-del-bg px-inset-xs py-0 leading-4 font-label text-[11px] text-diff-del">
            <Icon name="error" size={12} />
            <span>{t('stream.toolFailed' as MsgKey)}</span>
          </span>
        )}
        {hasCancelled && (
          <span className="inline-flex items-center gap-rel-tight rounded-full bg-amber-500/15 px-inset-xs py-0 leading-4 font-label text-[11px] text-amber-600 dark:text-amber-400">
            <Icon name="cancel" size={12} />
            <span>{t('stream.toolCancelled' as MsgKey)}</span>
          </span>
        )}
      </button>

      <Expandable open={open}>
        {(open || everOpened) && (
          <div className="flex flex-col gap-gutter-xs border-l border-hairline pl-gutter-sm ml-gutter-xs">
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
      <ToolResultCards calls={calls} onOpenFile={onOpenFile} />
    </div>
  );
});
