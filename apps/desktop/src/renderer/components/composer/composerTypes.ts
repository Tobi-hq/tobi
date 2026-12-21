/**
 * Shared prop types for `Composer` to keep the main component concise.
 */
import type {
  ActivityEvent,
  CommandDescriptor,
  Effort,
  PluginUiViewDescriptor,
  ProviderSummary,
  SandboxBackendInfo,
  SlotConflict,
  Telemetry,
  TurnAttachment,
} from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import type { AgentMode, ExecEnv, SandboxEnforcementInfo, SecurityTier } from './composerMeta';
import type { LiveTpsInfo, LiveTpsStreamSource } from './useLiveTps';

export interface ComposerProps {
  value: string;
  onChange: (next: string) => void;
  onSend: (attachments?: TurnAttachment[], promptText?: string) => void;
  onQueueMessage?: (text: string, attachments?: TurnAttachment[]) => void;
  onCancel?: () => void;
  running?: boolean;
  disabled?: boolean;
  tier: SecurityTier;
  onTierChange: (next: SecurityTier) => void;
  llmAutoApprove?: boolean;
  onToggleLlmAutoApprove?: (next: boolean) => void;
  approverModelLabel?: string;
  env?: ExecEnv;
  onEnvChange?: (next: ExecEnv) => void;
  onConfigureRemote?: () => void;
  sandboxEnforcement?: SandboxEnforcementInfo | null;
  model?: string;
  provider?: string | null;
  providers?: ProviderSummary[];
  onSelectModel?: (provider: string | undefined, model: string) => void;
  reasoningEffort?: Effort | 'default';
  onSelectReasoningEffort?: (effort: Effort | 'default') => void;
  telemetry?: Telemetry | null;
  tpsInfo?: LiveTpsInfo | null;
  streamStore?: LiveTpsStreamSource | null;
  placeholder?: string;
  rows?: number;
  focusTrigger?: number;
  pendingQuote?: { nonce: number; text: string } | null;
  pendingDraft?: { nonce: number; text: string; attachments?: TurnAttachment[] } | null;
  onAttach?: () => void;
  onOpenCommands?: () => void;
  onOpenTelemetry?: () => void;
  telemetryOpen?: boolean;
  onCloseTelemetry?: () => void;
  error?: string | null;
  vimMode?: boolean;
  sendShortcut?: 'enter' | 'ctrl-enter';
  commands?: CommandDescriptor[];
  hasActiveThread?: boolean;
  onRunSlashCommand?: (rawInput: string) => void;
  client?: TobiRpcClient;
  threadId?: string | null;
  workspaceRoot?: string | null;
  onOpenBrowser?: () => void;
  onOpenContextDetails?: () => void;
  onOpenPlugins?: () => void;
  onOpenFile?: (path: string) => void;
  statusHudViews?: PluginUiViewDescriptor[];
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  activity?: ActivityEvent | null;
  onPluginNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
  sandboxBackends?: SandboxBackendInfo[];
  agentMode?: AgentMode;
  onAgentModeChange?: (next: AgentMode) => void;
  compact?: boolean;
}
