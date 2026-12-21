/**
 * Stream state types, shell metadata projection, and initial state factory.
 *
 * Pure renderer types with zero Node/Electron dependencies. Separates high-
 * frequency `rows` updates from low-frequency `StreamShellState` so root app
 * shell components avoid re-rendering during token streaming.
 */
import type {
  ActivityToolKind,
  AssistantMessageItem,
  CommandExecuteResult,
  ErrorItem,
  FoldedSegmentItem,
  PendingApproval,
  PendingPlanApproval,
  PendingQuestion,
  PendingSecretPrompt,
  PlanStepItem,
  PluginUiItem,
  TelemetryItem,
  ToolCallItem,
  Turn,
  TurnAttachment,
  TurnStatus,
  WidgetItem,
} from '../../../rpc/protocol';

export type StreamRow =
  | {
      type: 'prompt';
      text: string;
      turnId: string;
      optimistic?: boolean;
      clientKey?: string;
      flightId?: string;
      attachments?: TurnAttachment[];
      timestamp?: string;
      startedAtMs?: number;
      durationMs?: number;
      step?: number;
      source?: string;
    }
  | { type: 'assistant'; item: AssistantMessageItem }
  | { type: 'tool_call'; item: ToolCallItem }
  | { type: 'folded'; item: FoldedSegmentItem }
  | { type: 'telemetry'; item: TelemetryItem }
  | { type: 'plugin_ui'; item: PluginUiItem }
  | { type: 'widget'; item: WidgetItem }
  | { type: 'error'; item: ErrorItem }
  | { type: 'approval'; approval: PendingApproval }
  | { type: 'command_output'; command: string; text: string; data?: CommandExecuteResult; id: string }
  | {
      type: 'notice';
      text: string;
      level: 'info' | 'warn';
      noticeKey?:
        | 'stream.threadReloaded'
        | 'stream.turnCancelled'
        | 'stream.turnFailed'
        | 'stream.turnInterruptedRestart';
    };

export interface StreamState {
  rows: StreamRow[];
  /** item_id -> index into rows, for in-place delta/complete patching. */
  index: Record<string, number>;
  pendingApprovals: Record<string, PendingApproval>;
  planGoal: string;
  planSteps: PlanStepItem[];
  pendingPlanApproval: PendingPlanApproval | null;
  pendingQuestion: PendingQuestion | null;
  pendingSecretPrompt: PendingSecretPrompt | null;
  activeTurn: { turn_id: string; status: TurnStatus } | null;
  turns: Turn[];
  headSeq: number;
}

export interface StreamShellState {
  pendingApprovals: Record<string, PendingApproval>;
  planGoal: string;
  planSteps: PlanStepItem[];
  pendingPlanApproval: PendingPlanApproval | null;
  pendingQuestion: PendingQuestion | null;
  pendingSecretPrompt: PendingSecretPrompt | null;
  activeTurn: { turn_id: string; status: TurnStatus } | null;
  turns: Turn[];
  activeToolKind: ActivityToolKind | null;
}

export interface TerminalLine {
  id: string;
  text: string;
  tone: 'normal' | 'add' | 'del' | 'muted';
}

/** Create an empty initial stream state for a thread. */
export function initialState(): StreamState {
  return {
    rows: [],
    index: {},
    pendingApprovals: {},
    planGoal: '',
    planSteps: [],
    pendingPlanApproval: null,
    pendingQuestion: null,
    pendingSecretPrompt: null,
    activeTurn: null,
    turns: [],
    headSeq: 0,
  };
}
