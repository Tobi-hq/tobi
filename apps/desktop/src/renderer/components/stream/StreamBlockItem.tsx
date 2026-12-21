/**
 * Memoized block wrapper for `StreamView`, isolating per-block callback closures
 * and `content-visibility: auto` height measurement from sibling stream updates.
 */
import { memo, useCallback, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ActivityEvent,
  PluginUiViewDescriptor,
  SlotConflict,
  WidgetPayload,
} from '../../../rpc/protocol';
import { formatAttachmentToken } from '../InlineComposerEditor';
import type { PlanDocument } from '../inspector/FilesPanes';
import { AssistantMessage, StreamRowView } from './MarkdownView';
import { PromptBubble } from './PromptBubble';
import { ToolGroup } from './ToolCards';
import { TurnFilesModifiedCard, type TurnReviewRequest } from './TurnFilesModifiedCard';
import { WorkLogGroup } from './WorkLogGroup';
import type { DisplayBlock } from './shareImage';

/** Renders a single memoized `DisplayBlock` with optional virtualization measurement. */
export const StreamBlockItem = memo(function StreamBlockItem({
  block,
  turnPrompt,
  turnStartedAtMs,
  turnDurationMs,
  precededByWorkLog,
  isFinal,
  isReplayTarget,
  highlighted,
  virtualized,
  estHeight,
  registerBlockEl,
  client,
  threadId,
  slotEntries,
  slotConflicts,
  activity,
  onPin,
  onFork,
  onRetry,
  onDismissCommandOutput,
  onRunCommand,
  onRequestUndo,
  onOpenPlanDoc,
  onOpenFile,
  onOpenWidget,
  onSendWidgetPrompt,
  onReviewTurn,
  onOpenMenu,
}: {
  block: DisplayBlock;
  turnPrompt: string;
  turnStartedAtMs?: number;
  turnDurationMs?: number;
  precededByWorkLog: boolean;
  isFinal: boolean;
  isReplayTarget: boolean;
  highlighted: boolean;
  virtualized: boolean;
  estHeight: number;
  registerBlockEl: (blockId: string, el: HTMLDivElement | null) => void;
  client: TobiRpcClient;
  threadId: string;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  activity?: ActivityEvent | null;
  onPin: (segmentId: string, pinned: boolean) => void | Promise<void>;
  onFork?: (mode: 'current' | 'worktree', fromTurnId?: string) => void;
  onRetry?: (promptText: string) => void;
  onDismissCommandOutput?: (id: string) => void;
  onRunCommand?: (rawCmd: string) => void;
  onRequestUndo?: (turnId: string) => void;
  onOpenPlanDoc?: (doc: PlanDocument) => void;
  onOpenFile?: (relPath: string) => void;
  onOpenWidget?: (widget: WidgetPayload) => void;
  onSendWidgetPrompt?: (text: string) => void;
  onReviewTurn?: (req: TurnReviewRequest) => void;
  onOpenMenu: (e: React.MouseEvent, fullText: string, promptText: string) => void;
}) {
  const handlePromptMenu = useCallback(
    (e: React.MouseEvent) => {
      if (block.kind !== 'prompt') return;
      const fallback =
        block.text || (block.attachments?.map((a) => formatAttachmentToken(a)).join(' ') ?? '');
      onOpenMenu(e, fallback, fallback);
    },
    [block, onOpenMenu],
  );

  const handleWorkLogMenu = useCallback(
    (e: React.MouseEvent, txt: string) => onOpenMenu(e, txt, turnPrompt),
    [onOpenMenu, turnPrompt],
  );

  const handleAssistantMenu = useCallback(
    (e: React.MouseEvent) => {
      if (block.kind !== 'assistant') return;
      onOpenMenu(e, block.text, turnPrompt);
    },
    [block, onOpenMenu, turnPrompt],
  );

  const handleFork = useCallback(
    (mode: 'current' | 'worktree') => {
      if (block.kind !== 'assistant') return;
      onFork?.(mode, block.turnId || undefined);
    },
    [block, onFork],
  );

  const handleRetry = useCallback(() => {
    onRetry?.(turnPrompt);
  }, [onRetry, turnPrompt]);

  const refCallback = useCallback(
    (el: HTMLDivElement | null) => {
      if (virtualized) registerBlockEl(block.id, el);
    },
    [virtualized, registerBlockEl, block.id],
  );

  let content: ReactNode = null;
  switch (block.kind) {
    case 'prompt':
      content = (
        <PromptBubble
          text={block.text}
          attachments={block.attachments}
          blockId={block.id}
          turnId={block.turnId}
          flightId={block.flightId}
          source={block.source}
          client={client}
          threadId={threadId}
          highlighted={highlighted}
          onRequestUndo={onRequestUndo}
          onOpenFile={onOpenFile}
          onContextMenu={handlePromptMenu}
        />
      );
      break;
    case 'work_log':
      content = (
        <WorkLogGroup
          steps={block.steps}
          running={block.running}
          startedAtMs={turnStartedAtMs}
          client={client}
          threadId={threadId}
          slotEntries={slotEntries}
          slotConflicts={slotConflicts}
          activity={activity}
          onContextMenu={handleWorkLogMenu}
          onOpenPlanDoc={onOpenPlanDoc}
          onOpenFile={onOpenFile}
        />
      );
      break;
    case 'tools':
      content = (
        <ToolGroup
          calls={block.calls}
          client={client}
          threadId={threadId}
          slotEntries={slotEntries}
          slotConflicts={slotConflicts}
          activity={activity}
          onOpenPlanDoc={onOpenPlanDoc}
          onOpenFile={onOpenFile}
        />
      );
      break;
    case 'assistant':
      content = (
        <AssistantMessage
          text={block.text}
          reasoning={block.reasoning}
          streaming={block.streaming}
          showActions={isFinal}
          durationMs={isFinal ? turnDurationMs : undefined}
          precededByWorkLog={isFinal && precededByWorkLog}
          replayTarget={isReplayTarget}
          onFork={isFinal && onFork ? handleFork : undefined}
          onRetry={isFinal && onRetry && turnPrompt.trim() ? handleRetry : undefined}
          onContextMenu={handleAssistantMenu}
          onOpenLocalLink={onOpenFile}
        />
      );
      break;
    case 'row':
      content = (
        <StreamRowView
          row={block.row}
          client={client}
          threadId={threadId}
          onPin={onPin}
          onDismissCommandOutput={onDismissCommandOutput}
          onRunCommand={onRunCommand}
          onOpenWidget={onOpenWidget}
          onSendWidgetPrompt={onSendWidgetPrompt}
        />
      );
      break;
    case 'turn_files_summary':
      content = (
        <TurnFilesModifiedCard
          turnId={block.turnId}
          turnPrompt={block.turnPrompt}
          files={block.files}
          onReviewTurn={onReviewTurn}
        />
      );
      break;
  }

  if (!content) return null;
  if (!virtualized) return content;

  return (
    <div
      ref={refCallback}
      className="flex min-w-0 flex-col"
      style={{
        contentVisibility: 'auto',
        containIntrinsicSize: `auto ${estHeight}px`,
      }}
    >
      {content}
    </div>
  );
});
