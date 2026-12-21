/**
 * ThreadView — centre agent pane: memoized breadcrumb header, isolated
 * `ThreadStreamPane`, and bottom floating `Composer`.
 *
 * When `streamStore` is supplied, `ThreadView` itself does not subscribe to
 * high-frequency `rows` updates: only `ThreadStreamPane` (and `LiveTpsBadge`
 * inside `Composer`) re-render during token streaming.
 */
import { memo, useCallback, useMemo, useSyncExternalStore, type ComponentProps } from 'react';
import type { Telemetry } from '../../rpc/protocol';
import { useI18n } from '../i18n';
import type { StreamRow, StreamStore } from '../state/stream';
import { Composer } from './Composer';
import { QueuedMessagesBar } from './composer/QueuedMessagesBar';
import { useLiveTps } from './composer/useLiveTps';
import { PluginSlotHost, entryLayer, resolveSlotEntries } from './plugins/PluginSlotHost';
import { PlanChecklistBar } from './stream/PlanReviewCard';
import { QuestionCard } from './stream/QuestionCard';
import { SecretPromptCard } from './stream/SecretPromptCard';
import { Icon, IconButton } from './ui';
import type { PromptStore } from './app/promptStore';
import { ThreadHeader } from './app/ThreadHeader';
import { ThreadStreamPane } from './app/ThreadStreamPane';
import type { ThreadViewProps } from './app/threadViewTypes';

const EMPTY_ROWS: StreamRow[] = [];

function LegacyComposerWithTps({
  streamRows,
  running,
  telemetry,
  threadId,
  ...composerProps
}: {
  streamRows: StreamRow[];
  running: boolean;
  telemetry?: Telemetry | null;
  threadId: string;
} & ComponentProps<typeof Composer>) {
  const tpsInfo = useLiveTps(streamRows, running, telemetry, threadId);
  return <Composer {...composerProps} running={running} telemetry={telemetry} threadId={threadId} tpsInfo={tpsInfo} />;
}

const NOOP_SUBSCRIBE = () => () => {};
const EMPTY_STRING = () => '';

function IsolatedThreadComposer({
  promptStore,
  prompt,
  onPromptChange,
  streamStore,
  streamRows,
  running,
  telemetry,
  threadId,
  ...rest
}: {
  promptStore?: PromptStore;
  prompt?: string;
  onPromptChange?: (next: string) => void;
  streamStore?: StreamStore;
  streamRows?: StreamRow[];
  running: boolean;
  telemetry?: Telemetry | null;
  threadId: string;
} & Omit<ComponentProps<typeof Composer>, 'value' | 'onChange' | 'streamStore' | 'running' | 'telemetry' | 'threadId'>) {
  const subscribedValue = useSyncExternalStore(
    promptStore ? promptStore.subscribe : NOOP_SUBSCRIBE,
    promptStore ? promptStore.get : EMPTY_STRING,
    promptStore ? promptStore.get : EMPTY_STRING,
  );
  const value = promptStore ? subscribedValue : (prompt ?? '');
  const onChange = useCallback(
    (next: string) => {
      if (promptStore) promptStore.set(next);
      onPromptChange?.(next);
    },
    [promptStore, onPromptChange],
  );
  if (streamStore) {
    return (
      <Composer
        {...rest}
        value={value}
        onChange={onChange}
        streamStore={streamStore}
        running={running}
        telemetry={telemetry}
        threadId={threadId}
      />
    );
  }
  return (
    <LegacyComposerWithTps
      {...rest}
      value={value}
      onChange={onChange}
      streamRows={streamRows ?? EMPTY_ROWS}
      running={running}
      telemetry={telemetry}
      threadId={threadId}
    />
  );
}

/** Primary conversation view hosting `ThreadHeader`, `ThreadStreamPane`, and `Composer`. */
export const ThreadView = memo(function ThreadView({
  project,
  title,
  rows,
  streamStore,
  client,
  threadId,
  sandboxBackend,
  parentThreadId,
  parentThreadTitle,
  subagentMeta,
  onBackToParent,
  workspaceRoot,
  running,
  disabled = false,
  runningBackgroundCount = 0,
  runningThreads = [],
  runningSubagents = [],
  threadTitlesById = {},
  onSelectRunningThread,
  onStopRunningThread,
  onOpenSubagent,
  onStopSubagent,
  onRefreshRunningAgents,
  onOpenTasks,
  prompt,
  onPromptChange,
  promptStore,
  queuedMessages = [],
  pendingDraft,
  onQueueMessage,
  onSendQueuedNow,
  onEditQueued,
  onRemoveQueued,
  onRecallLastQueued,
  onSend,
  onCancel,
  tier,
  onTierChange,
  llmAutoApprove = false,
  onToggleLlmAutoApprove,
  approverModelLabel,
  env,
  onEnvChange,
  model,
  provider,
  providers,
  onSelectModel,
  reasoningEffort,
  onSelectReasoningEffort,
  telemetry,
  onPin,
  onOpenTelemetry,
  telemetryOpen,
  onCloseTelemetry,
  onFork,
  onRenameTitle,
  onCompact,
  onOpenCommands,
  onConfigureRemote,
  railControls,
  inspectorOpen,
  onToggleInspector,
  onAttach,
  onOpenBrowser,
  onOpenContextDetails,
  onOpenPlugins,
  onQuoteText,
  onSideQuestion,
  onViewChanges,
  onReviewTurn,
  onDismissCommandOutput,
  onRunCommand,
  composerFocusTrigger = 0,
  pendingQuote,
  error,
  onDismissError,
  banner,
  onDismissBanner,
  vimMode,
  sendShortcut,
  commands,
  onRunSlashCommand,
  onRequestUndo,
  sandboxBackends = [],
  sandboxEnforcement,
  agentMode = 'normal',
  onAgentModeChange,
  planGoal = '',
  planSteps = [],
  pendingPlanApproval = null,
  pendingQuestion = null,
  pendingSecretPrompt = null,
  onViewPlanInSidebar,
  onOpenPlanDoc,
  onOpenFile,
  onOpenWidget,
  onSendWidgetPrompt,
  showWindowControls = true,
  isSplitPane = false,
  isFocusedPane = true,
  onSplitRight,
  onSplitDown,
  onReplaceWithNew,
  onClosePane,
  slotEntries = [],
  slotConflicts = [],
  activity,
  onPluginNotify,
}: ThreadViewProps) {
  const { t } = useI18n();

  const statusHudViews = useMemo(
    () => resolveSlotEntries(slotEntries, 'status_bar.right', 'list').filter((v) => entryLayer(v) === 'declarative'),
    [slotEntries],
  );
  const statusBarLeft = useMemo(
    () => resolveSlotEntries(slotEntries, 'status_bar.left', 'list'),
    [slotEntries],
  );

  const handleRetry = useCallback((p: string) => onSend(undefined, p), [onSend]);

  const sharedComposerProps = {
    onSend,
    onQueueMessage,
    pendingDraft,
    onCancel,
    running,
    disabled,
    focusTrigger: composerFocusTrigger,
    pendingQuote,
    tier,
    onTierChange,
    llmAutoApprove,
    onToggleLlmAutoApprove,
    approverModelLabel,
    env,
    onEnvChange,
    onConfigureRemote,
    sandboxEnforcement,
    model,
    provider,
    providers,
    onSelectModel,
    reasoningEffort,
    onSelectReasoningEffort,
    telemetry,
    onAttach,
    onOpenCommands,
    onOpenBrowser,
    onOpenContextDetails,
    onOpenPlugins,
    onOpenFile,
    onOpenTelemetry,
    telemetryOpen,
    onCloseTelemetry,
    vimMode,
    sendShortcut,
    commands,
    hasActiveThread: true,
    onRunSlashCommand,
    sandboxBackends,
    agentMode,
    onAgentModeChange,
    client,
    threadId,
    workspaceRoot,
    statusHudViews,
    slotEntries,
    slotConflicts,
    activity,
    onPluginNotify,
  };

  return (
    <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-surface-container-lowest">
      <ThreadHeader
        project={project}
        title={title}
        client={client}
        threadId={threadId}
        sandboxBackend={sandboxBackend}
        parentThreadId={parentThreadId}
        parentThreadTitle={parentThreadTitle}
        subagentMeta={subagentMeta}
        onBackToParent={onBackToParent}
        railControls={railControls}
        slotEntries={slotEntries}
        slotConflicts={slotConflicts}
        statusHudViews={statusHudViews}
        runningBackgroundCount={runningBackgroundCount}
        runningThreads={runningThreads}
        runningSubagents={runningSubagents}
        threadTitlesById={threadTitlesById}
        inspectorOpen={inspectorOpen}
        showWindowControls={showWindowControls}
        isSplitPane={isSplitPane}
        isFocusedPane={isFocusedPane}
        onSplitRight={onSplitRight}
        onSplitDown={onSplitDown}
        onReplaceWithNew={onReplaceWithNew}
        onClosePane={onClosePane}
        onSelectRunningThread={onSelectRunningThread}
        onStopRunningThread={onStopRunningThread}
        onOpenSubagent={onOpenSubagent}
        onStopSubagent={onStopSubagent}
        onRefreshRunningAgents={onRefreshRunningAgents}
        onOpenTasks={onOpenTasks}
        onToggleInspector={onToggleInspector}
        onRenameTitle={onRenameTitle}
        onFork={onFork}
        onCompact={onCompact}
        onOpenTelemetry={onOpenTelemetry}
        onPluginNotify={onPluginNotify}
      />

      <ThreadStreamPane
        streamStore={streamStore}
        rows={rows}
        client={client}
        threadId={threadId}
        title={title}
        running={running}
        slotEntries={slotEntries}
        slotConflicts={slotConflicts}
        activity={activity}
        pendingPlanApproval={pendingPlanApproval}
        banner={banner}
        onDismissBanner={onDismissBanner}
        onPin={onPin}
        onOpenTelemetry={onOpenTelemetry}
        onFork={onFork}
        onRetry={!running ? handleRetry : undefined}
        onQuoteText={onQuoteText}
        onSideQuestion={onSideQuestion}
        onViewChanges={onViewChanges}
        onReviewTurn={onReviewTurn}
        onDismissCommandOutput={onDismissCommandOutput}
        onRunCommand={onRunCommand}
        onRequestUndo={onRequestUndo}
        onOpenPlanDoc={onOpenPlanDoc}
        onOpenFile={onOpenFile}
        onOpenWidget={onOpenWidget}
        onSendWidgetPrompt={onSendWidgetPrompt}
        onViewPlanInSidebar={onViewPlanInSidebar}
      />

      <div className="mx-auto w-full max-w-[1200px] shrink-0 px-inset-xl pb-inset-lg pt-inset-sm lg:px-inset-2xl">
        {planSteps.length > 0 && <PlanChecklistBar goal={planGoal} steps={planSteps} running={running} />}
        {pendingQuestion && (
          <QuestionCard
            key={pendingQuestion.question_id}
            question={pendingQuestion}
            client={client}
            threadId={threadId}
          />
        )}
        {pendingSecretPrompt && (
          <SecretPromptCard
            key={pendingSecretPrompt.prompt_id}
            prompt={pendingSecretPrompt}
            client={client}
            threadId={threadId}
          />
        )}
        {queuedMessages.length > 0 && onSendQueuedNow && onEditQueued && onRemoveQueued && onRecallLastQueued && (
          <QueuedMessagesBar
            messages={queuedMessages}
            running={running}
            onSendNow={onSendQueuedNow}
            onEdit={onEditQueued}
            onRemove={onRemoveQueued}
            onRecallLast={onRecallLastQueued}
          />
        )}
        {error && (
          <div
            role="alert"
            className="mb-rel-related flex items-center gap-rel-related rounded-lg border border-error/30 bg-error-container/70 px-inset-sm py-inset-xs"
          >
            <Icon name="error_outline" size={15} className="shrink-0 text-error" />
            <span className="min-w-0 flex-1 select-text font-body text-body-sm text-on-error-container selectable">
              {error}
            </span>
            {onDismissError && (
              <IconButton icon="close" label={t('common.dismiss')} onClick={onDismissError} size={14} />
            )}
          </div>
        )}
        <IsolatedThreadComposer
          {...sharedComposerProps}
          promptStore={promptStore}
          prompt={prompt}
          onPromptChange={onPromptChange}
          streamStore={streamStore}
          streamRows={rows}
        />
      </div>

      {(statusBarLeft.length > 0 || statusHudViews.length > 0) && (
        <footer className="flex shrink-0 items-center justify-between gap-rel-sibling border-t border-hairline bg-surface-container-low px-inset-md py-inset-micro">
          <PluginSlotHost
            client={client}
            entries={statusBarLeft}
            conflicts={slotConflicts}
            slot="status_bar.left"
            mode="list"
            threadId={threadId}
            compact
            onNotify={onPluginNotify}
            className="flex-row items-center gap-2"
          />
          <PluginSlotHost
            client={client}
            entries={statusHudViews}
            conflicts={slotConflicts}
            slot="status_bar.right"
            mode="list"
            threadId={threadId}
            compact
            onNotify={onPluginNotify}
            className="flex-row items-center gap-2 md:hidden"
          />
        </footer>
      )}
    </main>
  );
});
