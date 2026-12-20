/**
 * JSON-RPC method map for thread, turn, command, context, approval,
 * workspace (`fs.*`, `git.*`, `archive.*`), mention, terminal, task, and
 * subagent operations.
 */
import type {
  ApprovalPolicy,
  ApprovalRule,
  BillingMode,
  Effort,
  ModelProfile,
  ProviderProtocol,
  SandboxPolicy,
  Thread,
} from './core';
import type {
  ApprovalResolveParams,
  ApprovalResolveResult,
  ArchiveGetParams,
  ArchiveGetResult,
  FsListParams,
  FsListResult,
  FsReadParams,
  FsReadResult,
  GitCommitParams,
  GitCommitResult,
  GitDiffParams,
  GitDiffResult,
  GitStatusParams,
  GitStatusResult,
  MentionResolveParams,
  MentionResolveResult,
  MentionSearchParams,
  MentionSearchResult,
  PlanResolveParams,
  PlanResolveResult,
  QuestionResolveParams,
  QuestionResolveResult,
  TerminalCloseParams,
  TerminalCreateParams,
  TerminalCreateResult,
  TerminalListResult,
  TerminalResizeParams,
  TerminalWriteParams,
  ThreadAttachParams,
  ThreadAttachResult,
  ThreadCreateParams,
  ThreadCreateResult,
  ThreadGetParams,
  ThreadGetResult,
  ThreadListParams,
  ThreadListResult,
  TurnAttachment,
  TurnCancelParams,
  TurnRollbackParams,
  TurnRollbackPreviewResult,
  TurnRollbackResult,
  TurnStartParams,
  TurnStartResult,
} from './threads';
import type {
  BackgroundTaskRecord,
  CommandExecuteParams,
  CommandExecuteResult,
  CommandListParams,
  CommandListResult,
  ContextFoldParams,
  ContextInspectParams,
  ContextInspectResult,
  ContextPinParams,
  SubagentRunRecord,
  SwarmMessageRecord,
  SwarmStatusResult,
  ThreadReloadParams,
  ThreadReloadResult,
  TraceExportParams,
  TraceExportResult,
} from './commands_providers';

export interface ThreadRpcMethodMap {
  'thread.create': { params: ThreadCreateParams; result: ThreadCreateResult };
  'thread.list': { params: ThreadListParams; result: ThreadListResult };
  'thread.get': { params: ThreadGetParams; result: ThreadGetResult };
  'thread.attach': { params: ThreadAttachParams; result: ThreadAttachResult };
  'thread.detach': { params: { thread_id: string }; result: { ok: boolean } };
  'thread.fork': {
    params: { thread_id: string; title?: string; from_turn_id?: string; worktree?: boolean };
    result: {
      thread_id: string;
      parent_thread_id: string;
      horizon_step: number;
      title?: string;
      workspace_root?: string;
      copied_turns?: number;
    };
  };
  'thread.rename': { params: { thread_id: string; title: string }; result: Thread };
  'thread.delete': {
    params: { thread_id: string };
    result: { ok: boolean; deleted: boolean; thread_id: string; sandbox_destroyed?: boolean };
  };
  'thread.reload': { params: ThreadReloadParams; result: ThreadReloadResult };
  'thread.reload_all': {
    params: {
      thread_ids?: string[];
      reload_plugins?: boolean;
      reload_static_prefix?: boolean;
      archive_parent?: boolean;
    };
    result: {
      reloaded: Array<{
        old_thread_id: string;
        new_thread_id: string;
        archived_parent_thread_id?: string | null;
      }>;
      skipped_running_ids: string[];
      failed: Array<{ thread_id: string; error: string }>;
      plugins_reloaded: boolean;
    };
  };
  'thread.configure': {
    params: {
      thread_id: string;
      provider?: string;
      model?: string;
      provider_protocol?: ProviderProtocol;
      profile?: ModelProfile;
      billing_mode?: BillingMode;
      effort?: Effort;
      reasoning_effort?: Effort | 'default';
      plan_mode?: boolean;
      goal_mode?: boolean;
      llm_auto_approve?: boolean;
      fast?: boolean;
      approval_policy?: ApprovalPolicy;
      sandbox_policy?: SandboxPolicy;
    };
    result: Thread;
  };
  'turn.start': { params: TurnStartParams; result: TurnStartResult };
  'turn.cancel': { params: TurnCancelParams; result: { cancelled: boolean } };
  'turn.rollback_preview': {
    params: { thread_id: string; target_turn_id: string };
    result: TurnRollbackPreviewResult;
  };
  'turn.rollback': { params: TurnRollbackParams; result: TurnRollbackResult };
  'plan.resolve': { params: PlanResolveParams; result: PlanResolveResult };
  'question.resolve': { params: QuestionResolveParams; result: QuestionResolveResult };
  'plugin.secret_prompt.resolve': {
    params: {
      thread_id: string;
      prompt_id: string;
      plugin_id?: string;
      secrets?: Record<string, string>;
      cancelled?: boolean;
      reload_plugin?: boolean;
      client_id?: string;
    };
    result: {
      accepted: boolean;
      prompt_id: string;
      plugin_id: string;
      cancelled: boolean;
      updated_keys: string[];
      configured_keys: string[];
      missing_required_keys: string[];
      reloaded: boolean;
    };
  };
  'command.list': { params: CommandListParams; result: CommandListResult };
  'command.execute': { params: CommandExecuteParams; result: CommandExecuteResult };
  'context.inspect': { params: ContextInspectParams; result: ContextInspectResult };
  'context.btw': {
    params: {
      thread_id: string;
      question: string;
      btw_id?: string;
      history?: Record<string, unknown>[];
      attachments?: TurnAttachment[];
      provider?: string;
      model?: string;
      max_tokens?: number;
      allow_tools?: boolean;
      max_steps?: number;
    };
    result: {
      btw_id: string;
      answer: string;
      usage: Record<string, number>;
      ephemeral: boolean;
      messages?: Record<string, unknown>[];
    };
  };
  'context.btw.cancel': {
    params: { btw_id: string };
    result: { cancelled: boolean };
  };
  'context.pin': { params: ContextPinParams; result: { pinned: boolean; count: number; seq_id: number } };
  'context.fold': {
    params: ContextFoldParams;
    result: {
      action: string;
      reason: string;
      segments: string[];
      horizon_step: number;
      before_tokens: number;
      after_tokens: number;
      saved_tokens: number;
      telemetry: Record<string, unknown>;
    };
  };
  'trace.export': { params: TraceExportParams; result: TraceExportResult };
  'approval.resolve': { params: ApprovalResolveParams; result: ApprovalResolveResult };
  'approval.rules.list': {
    params: { workspace_root?: string };
    result: { rules: ApprovalRule[] };
  };
  'approval.rules.delete': {
    params: { rule_id: string };
    result: { deleted: boolean };
  };
  'approval.rules.clear': {
    params: { workspace_root?: string };
    result: { cleared: number };
  };
  'fs.list': { params: FsListParams; result: FsListResult };
  'fs.read': { params: FsReadParams; result: FsReadResult };
  'git.status': { params: GitStatusParams; result: GitStatusResult };
  'git.diff': { params: GitDiffParams; result: GitDiffResult };
  'git.commit': { params: GitCommitParams; result: GitCommitResult };
  'archive.get': { params: ArchiveGetParams; result: ArchiveGetResult };
  'mention.search': { params: MentionSearchParams; result: MentionSearchResult };
  'mention.resolve': { params: MentionResolveParams; result: MentionResolveResult };
  'terminal.create': { params: TerminalCreateParams; result: TerminalCreateResult };
  'terminal.write': { params: TerminalWriteParams; result: { ok: boolean } };
  'terminal.resize': { params: TerminalResizeParams; result: { ok: boolean } };
  'terminal.close': { params: TerminalCloseParams; result: { ok: boolean } };
  'terminal.list': { params: Record<string, never>; result: TerminalListResult };
  'task.list': {
    params: { thread_id?: string; include_finished?: boolean };
    result: { tasks: BackgroundTaskRecord[] };
  };
  'task.logs': {
    params: { task_id: string; tail_lines?: number; offset?: number };
    result: {
      task_id: string;
      status: string;
      exit_code?: number | null;
      total_lines: number;
      returned_lines: number;
      next_offset: number;
      output: string;
    };
  };
  'task.send_input': {
    params: { task_id: string; input: string };
    result: { ok: boolean; task_id?: string; bytes_written?: number; error?: string };
  };
  'task.kill': {
    params: { task_id: string };
    result: { ok: boolean; killed: boolean; task: BackgroundTaskRecord };
  };
  'subagent.list': {
    params: { thread_id?: string; include_finished?: boolean };
    result: { runs: SubagentRunRecord[] };
  };
  'subagent.status': {
    params: { run_id: string };
    result: { run: SubagentRunRecord };
  };
  'subagent.cancel': {
    params: { run_id: string };
    result: { ok: boolean; cancelled: boolean; run: SubagentRunRecord };
  };
  'subagent.send': {
    params: { run_id?: string; child_thread_id?: string; message: string; background?: boolean };
    result: { ok: boolean; backgrounded?: boolean; child_thread_id?: string; run?: SubagentRunRecord; error?: string };
  };
  'swarm.status': {
    params: { thread_id: string; message_limit?: number };
    result: SwarmStatusResult;
  };
  'swarm.post': {
    params: { thread_id: string; text: string; sender?: string; sender_thread_id?: string; auto_wake?: boolean };
    result: { message: SwarmMessageRecord; head_seq: number };
  };
  'swarm.messages': {
    params: { thread_id: string; since_seq?: number; limit?: number };
    result: { thread_id: string; head_seq: number; messages: SwarmMessageRecord[] };
  };
}
