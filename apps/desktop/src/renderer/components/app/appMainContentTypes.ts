/**
 * Prop type definitions for `AppMainContent`.
 */
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import type { ConnectOptions, TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  ActivityEvent,
  CommandDescriptor,
  CommandExecuteResult,
  Effort,
  PluginUiViewDescriptor,
  ProjectSummary,
  ProviderSummary,
  SandboxBackendInfo,
  SandboxEnforcementInfo,
  SlotConflict,
  SubagentRunRecord,
  Telemetry,
  Thread,
  ThreadSummary,
  TurnAttachment,
  WidgetPayload,
} from '../../../rpc/protocol';
import type { StreamShellState, StreamStore } from '../../state/stream';
import type { PaletteScope } from '../CommandPalette';
import type { AgentMode, ExecEnv, SecurityTier } from '../Composer';
import type { QueuedMessage } from '../composer/QueuedMessagesBar';
import type { InspectorTabRequest } from '../Inspector';
import type { PlanDocument } from '../inspector/FilesPanes';
import type { NavView } from '../LeftRail';
import type { PluginsInitialFocus } from '../plugins/usePluginsState';
import type { WorkspaceOption } from '../NewConversationView';
import type { RunningAgentThread } from '../RunningAgentsPopover';
import type { useSplitPanes } from './useSplitPanes';
import type { PromptStore } from './promptStore';

export interface AppMainContentProps {
  view: NavView;
  showThread: boolean;
  client: TobiRpcClient;
  thread: Thread | null;
  streamStore: StreamStore;
  shell: StreamShellState;
  recentThreads: ThreadSummary[];
  visibleThreads?: ThreadSummary[];
  visibleWorkspaces: string[];
  resolvedWorkspaceRoot: string;
  activeWorkspaceRoot: string;
  activeManagedProject: ProjectSummary | null;
  workspaceOptions: WorkspaceOption[];
  pluginsFocus: PluginsInitialFocus | null;
  telemetry: Telemetry | null;
  telemetryOpen: boolean;
  setTelemetryOpen: Dispatch<SetStateAction<boolean>>;
  railControls: ReactNode;
  serverReloadSeq?: number;
  setServerReloadSeq: Dispatch<SetStateAction<number>>;
  refreshExtensions: () => Promise<void>;
  refreshProviders?: () => Promise<void>;
  onOpenProviderSettings?: (providerId: string) => void;
  handleSwitchThread: (
    nextThreadId: string,
    meta?: CommandExecuteResult | { archived_parent_thread_id?: string | null },
  ) => Promise<void>;
  handleThreadsReloaded?: (
    reloaded: Array<{
      old_thread_id: string;
      new_thread_id: string;
      archived_parent_thread_id?: string | null;
    }>,
    activeThreadId?: string | null,
  ) => Promise<void>;
  archivedThreadIds?: string[];
  activePluginView: PluginUiViewDescriptor | null;
  setBanner: Dispatch<SetStateAction<string | null>>;
  banner: string | null;
  connectionError?: string | null;
  composerError?: string | null;
  onDismissComposerError?: () => void;
  resumeThread: (threadId: string, recordHistory?: boolean) => Promise<void>;
  running: boolean;
  runningBackgroundCount: number;
  runningAgentThreads: RunningAgentThread[];
  runningSubagents: SubagentRunRecord[];
  threadTitlesById: Record<string, string>;
  stopAgentThread: (threadId: string, turnId?: string | null) => Promise<void>;
  stopSubagentRun: (runId: string) => Promise<void>;
  openSubagentThread: (threadId: string) => Promise<void>;
  refreshRunningAgents: () => void;
  planDoc: PlanDocument | null;
  onOpenPlanDoc: (doc: PlanDocument) => void;
  widgetDoc: WidgetPayload | null;
  onOpenWidget: (widget: WidgetPayload) => void;
  onSendWidgetPrompt: (text: string) => void;
  openInspectorTab: (
    kind: InspectorTabRequest['kind'],
    prefill?: string,
    filePath?: string,
    autoSubmit?: boolean,
    reviewTurn?: InspectorTabRequest['reviewTurn'],
  ) => void;
  promptStore: PromptStore;
  setPrompt: Dispatch<SetStateAction<string>>;
  queuedMessages: QueuedMessage[];
  pendingDraft: { nonce: number; text: string; attachments?: TurnAttachment[] } | null;
  onQueueMessage: (text: string, attachments?: TurnAttachment[]) => void;
  onSendQueuedNow: (id: string) => void;
  onEditQueued: (id: string) => void;
  onRemoveQueued: (id: string) => void;
  onRecallLastQueued: () => void;
  sendTurn: (raw?: string, attachments?: TurnAttachment[]) => Promise<void>;
  cancelTurn: () => Promise<void>;
  tier: SecurityTier;
  changeTier: (next: SecurityTier) => Promise<void>;
  llmAutoApprove: boolean;
  toggleLlmAutoApprove: (next: boolean) => Promise<void>;
  approverModelLabel?: string;
  env: ExecEnv;
  setEnv: Dispatch<SetStateAction<ExecEnv>>;
  setRemoteModalOpen: Dispatch<SetStateAction<boolean>>;
  setRemoteError: Dispatch<SetStateAction<string | null>>;
  remoteEndpoint: string;
  selectedModel: string | undefined;
  selectedProvider: string | undefined;
  providers: ProviderSummary[];
  selectModel: (provName: string | undefined, modelName: string) => Promise<void>;
  reasoningEffort: Effort | 'default';
  selectReasoningEffort: (next: Effort | 'default') => Promise<void>;
  agentMode: AgentMode;
  selectAgentMode: (next: AgentMode) => Promise<void>;
  onRequestUndo: (turnId: string) => void;
  onPin: (segmentId: string, pinned: boolean) => Promise<void>;
  forkThreadById: (threadId: string, mode: 'current' | 'worktree', fromTurnId?: string) => Promise<void>;
  renameThreadById: (threadId: string, nextTitle: string) => Promise<void>;
  openPalette: (scope?: PaletteScope) => void;
  inspectorOpen: boolean;
  setInspectorOpen: Dispatch<SetStateAction<boolean>>;
  addProjectFolder: () => Promise<void>;
  setView: Dispatch<SetStateAction<NavView>>;
  quoteIntoPrompt: (quotedText: string) => void;
  askSideQuestion: (quotedText: string) => void;
  dismissCommandOutput: (id: string) => void;
  runSlashCommand: (rawInput: string) => Promise<void>;
  threadComposerFocusSeq: number;
  newConvFocusSeq: number;
  setNewConvFocusSeq: Dispatch<SetStateAction<number>>;
  pendingQuote: { nonce: number; text: string } | null;
  vimMode: boolean;
  sendShortcut: 'enter' | 'ctrl-enter';
  inspectorKeepAliveLimit?: number;
  allCommands: CommandDescriptor[];
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  activity: ActivityEvent;
  diffRefresh: number;
  tasksRefreshToken: number;
  inspectorTabRequest: InspectorTabRequest | null;
  transportStatus: TransportStatus;
  statusText: string;
  connecting: boolean;
  opening: boolean;
  restartingServer: boolean;
  ensureConnected: (options?: ConnectOptions) => Promise<boolean>;
  restartBackend: () => Promise<void>;
  setActiveWorkspaceRoot: Dispatch<SetStateAction<string>>;
  setActiveProjectId: Dispatch<SetStateAction<string | null>>;
  openWorkspace: (
    workspaceRoot: string,
    initialPrompt?: string,
    projectIdOverride?: string | null,
    initialAttachments?: TurnAttachment[],
    opts?: { displayPrompt?: string; planMode?: boolean; goalMode?: boolean },
  ) => Promise<void>;
  pickFolder: () => Promise<string | null>;
  sandboxBackends: SandboxBackendInfo[];
  selectedSandboxBackend: string | undefined;
  setSelectedSandboxBackend: Dispatch<SetStateAction<string | undefined>>;
  sandboxEnforcement?: SandboxEnforcementInfo | null;
  managedProjects: ProjectSummary[];
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  split: ReturnType<typeof useSplitPanes>;
  onOpenAutomationSettings?: () => void;
  onOpenTiboPlugin?: () => void;
}
