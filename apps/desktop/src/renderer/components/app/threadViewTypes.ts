/**
 * Prop type definitions for `ThreadView`.
 */
import type { ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ActivityEvent,
  CommandDescriptor,
  Effort,
  PendingPlanApproval,
  PendingQuestion,
  PendingSecretPrompt,
  PlanStepItem,
  PluginUiViewDescriptor,
  ProviderSummary,
  SandboxBackendInfo,
  SandboxEnforcementInfo,
  SlotConflict,
  SubagentRunRecord,
  SubagentThreadMeta,
  Telemetry,
  TurnAttachment,
  WidgetPayload,
} from '../../../rpc/protocol';
import type { StreamRow, StreamStore } from '../../state/stream';
import type { AgentMode, ExecEnv, SecurityTier } from '../Composer';
import type { QueuedMessage } from '../composer/QueuedMessagesBar';
import type { PlanDocument } from '../inspector/FilesPanes';
import type { TurnReviewRequest } from '../stream/TurnFilesModifiedCard';
import type { RunningAgentThread } from '../RunningAgentsPopover';
import type { PromptStore } from './promptStore';

export interface ThreadViewProps {
  project: string;
  title: string;
  rows?: StreamRow[];
  streamStore?: StreamStore;
  client: TobiRpcClient;
  threadId: string;
  sandboxBackend?: string | null;
  parentThreadId?: string | null;
  parentThreadTitle?: string;
  subagentMeta?: SubagentThreadMeta | null;
  onBackToParent?: (parentThreadId: string) => void;
  workspaceRoot?: string | null;
  running: boolean;
  disabled?: boolean;
  runningBackgroundCount?: number;
  runningThreads?: RunningAgentThread[];
  runningSubagents?: SubagentRunRecord[];
  threadTitlesById?: Record<string, string>;
  onSelectRunningThread?: (threadId: string) => void;
  onStopRunningThread?: (threadId: string, turnId?: string | null) => Promise<void> | void;
  onOpenSubagent?: (threadId: string) => void;
  onStopSubagent?: (runId: string) => Promise<void> | void;
  onRefreshRunningAgents?: () => void;
  onOpenTasks?: () => void;
  prompt?: string;
  onPromptChange?: (next: string) => void;
  promptStore?: PromptStore;
  queuedMessages?: QueuedMessage[];
  pendingDraft?: { nonce: number; text: string; attachments?: TurnAttachment[] } | null;
  onQueueMessage?: (text: string, attachments?: TurnAttachment[]) => void;
  onSendQueuedNow?: (id: string) => void;
  onEditQueued?: (id: string) => void;
  onRemoveQueued?: (id: string) => void;
  onRecallLastQueued?: () => void;
  onSend: (attachments?: TurnAttachment[], promptText?: string) => void;
  onCancel: () => void;
  tier: SecurityTier;
  onTierChange: (next: SecurityTier) => void;
  llmAutoApprove?: boolean;
  onToggleLlmAutoApprove?: (next: boolean) => void;
  approverModelLabel?: string;
  env: ExecEnv;
  onEnvChange: (next: ExecEnv) => void;
  model?: string;
  provider?: string | null;
  providers?: ProviderSummary[];
  onSelectModel?: (provider: string | undefined, model: string) => void;
  reasoningEffort?: Effort | 'default';
  onSelectReasoningEffort?: (effort: Effort | 'default') => void;
  telemetry?: Telemetry | null;
  onPin: (segmentId: string, pinned: boolean) => void | Promise<void>;
  onOpenTelemetry: () => void;
  telemetryOpen?: boolean;
  onCloseTelemetry?: () => void;
  onFork: (mode: 'current' | 'worktree', fromTurnId?: string) => void;
  onRenameTitle?: (nextTitle: string) => void;
  onCompact?: () => void;
  onOpenCommands?: () => void;
  onConfigureRemote?: () => void;
  railControls?: ReactNode;
  inspectorOpen?: boolean;
  onToggleInspector?: () => void;
  onAttach?: () => void;
  onOpenBrowser?: () => void;
  onOpenContextDetails?: () => void;
  onOpenPlugins?: () => void;
  onQuoteText?: (quotedText: string) => void;
  onSideQuestion?: (quotedText: string) => void;
  onViewChanges?: () => void;
  onReviewTurn?: (req: TurnReviewRequest) => void;
  onDismissCommandOutput?: (id: string) => void;
  onRunCommand?: (rawCmd: string) => void;
  composerFocusTrigger?: number;
  pendingQuote?: { nonce: number; text: string } | null;
  error?: string | null;
  onDismissError?: () => void;
  banner?: string | null;
  onDismissBanner?: () => void;
  vimMode?: boolean;
  sendShortcut?: 'enter' | 'ctrl-enter';
  commands?: CommandDescriptor[];
  onRunSlashCommand?: (rawInput: string) => void;
  onRequestUndo?: (turnId: string) => void;
  sandboxBackends?: SandboxBackendInfo[];
  sandboxEnforcement?: SandboxEnforcementInfo | null;
  agentMode?: AgentMode;
  onAgentModeChange?: (next: AgentMode) => void;
  planGoal?: string;
  planSteps?: PlanStepItem[];
  pendingPlanApproval?: PendingPlanApproval | null;
  pendingQuestion?: PendingQuestion | null;
  pendingSecretPrompt?: PendingSecretPrompt | null;
  onViewPlanInSidebar?: () => void;
  onOpenPlanDoc?: (doc: PlanDocument) => void;
  onOpenFile?: (relPath: string) => void;
  onOpenWidget?: (widget: WidgetPayload) => void;
  onSendWidgetPrompt?: (text: string) => void;
  showWindowControls?: boolean;
  isSplitPane?: boolean;
  isFocusedPane?: boolean;
  onSplitRight?: () => void;
  onSplitDown?: () => void;
  onReplaceWithNew?: () => void;
  onClosePane?: () => void;
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  activity?: ActivityEvent | null;
  onPluginNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
}
