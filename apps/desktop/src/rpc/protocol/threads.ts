/**
 * Thread, turn, project, workspace (`fs.*`, `git.*`, `archive.*`), approval,
 * and plan RPC request/response shapes (PROTOCOL.md §6, §7).
 *
 * Re-exports mention & terminal types from `./mentions` for compatibility.
 */
import type {
  ApprovalDecision,
  ApprovalPolicy,
  BillingMode,
  ModelProfile,
  ProviderProtocol,
  QuestionAnswer,
  SandboxPolicy,
  Thread,
  ThreadEventParams,
} from './core';
import type { TurnAttachment } from './mentions';

export * from './mentions';

export interface ThreadCreateParams {
  workspace_root?: string;
  project_id?: string;
  additional_roots?: string[];
  title?: string;
  provider?: string;
  model?: string;
  provider_protocol?: ProviderProtocol;
  profile?: ModelProfile;
  billing_mode?: BillingMode;
  sandbox_backend?: string;
  sandbox_config?: Record<string, unknown>;
  sandbox_policy?: SandboxPolicy;
  approval_policy?: ApprovalPolicy;
  reasoning_effort?: string;
  plan_mode?: boolean;
  goal_mode?: boolean;
  llm_auto_approve?: boolean;
  bare?: boolean;
  worktree?: boolean;
}

export interface ThreadCreateResult {
  thread_id: string;
  head_seq: number;
  frozen_toolset_digest: string;
  workspace_root?: string;
  project_id?: string | null;
  additional_roots?: string[];
}

export interface ThreadListParams {
  workspace_root?: string;
  limit?: number;
  cursor?: string | null;
}

export interface ThreadSummary {
  thread_id: string;
  title: string | null;
  workspace?: string;
  workspace_root: string;
  project_id?: string | null;
  additional_roots?: string[];
  updated_at: string | number;
  active_turn_id: string | null;
  sandbox_backend?: string;
}

export interface ThreadGetParams {
  thread_id: string;
}

export type ThreadGetResult = ThreadSummary;

export interface ProjectFolder {
  path: string;
  is_primary: boolean;
  readonly?: boolean;
}

export interface ProjectSummary {
  project_id: string;
  name: string;
  folders: ProjectFolder[];
  primary_root: string | null;
  created_at: number;
  updated_at: number;
}

export interface ContextBudgetItem {
  name: string;
  scope: string;
  path: string;
  tokens: number;
}

export interface ProjectContextBudgetResult {
  rules_budget: number;
  rules_tokens: number;
  rules: ContextBudgetItem[];
  extensions_budget: number;
  extensions_tokens: number;
  skills_tokens: number;
  skills: ContextBudgetItem[];
  mcp_tokens: number;
  mcp: ContextBudgetItem[];
}

export interface ThreadListResult {
  threads: ThreadSummary[];
  next_cursor?: string | null;
}

export interface ThreadAttachParams {
  thread_id: string;
  since_seq?: number | null;
}

export type ThreadAttachResult =
  | (Thread & {
      replay_events?: ThreadEventParams[];
    })
  | {
      thread: Thread;
      head_seq: number;
      replay_events?: ThreadEventParams[];
    };

export interface TurnStartParams {
  thread_id: string;
  prompt: string;
  display_prompt?: string;
  attachments?: (string | TurnAttachment)[];
  plan_mode?: boolean;
  goal_mode?: boolean;
}

export interface TurnStartResult {
  turn_id: string;
  seq_id: number;
}

export interface TurnCancelParams {
  thread_id: string;
  turn_id?: string;
}

export interface ApprovalResolveParams {
  thread_id: string;
  approval_id: string;
  decision: ApprovalDecision;
  prefix?: string;
  client_id?: string;
}

export interface ApprovalResolveResult {
  accepted: boolean;
  already_resolved?: boolean;
  decision?: ApprovalDecision;
  prefix?: string;
  rule_id?: string;
}

export interface FsListParams {
  thread_id?: string;
  workspace_root?: string;
  path?: string;
  max_depth?: number;
  include_hidden?: boolean;
  max_entries?: number;
}

export interface FsEntry {
  name: string;
  rel_path: string;
  kind: 'file' | 'dir';
  size_bytes: number;
  mtime: number;
}

export interface FsListResult {
  entries: FsEntry[];
}

export interface FsReadParams {
  thread_id: string;
  path: string;
  start_line?: number;
  end_line?: number;
  max_bytes?: number;
  encoding?: 'utf8' | 'binary';
}

export interface FsReadResult {
  path: string;
  content: string;
  encoding: 'utf8' | 'binary';
  total_lines: number;
  truncated: boolean;
  sha256: string;
}

export interface GitStatusParams {
  thread_id: string;
}

export interface GitStatusResult {
  branch: string;
  head_sha: string;
  staged: string[];
  unstaged: string[];
  untracked: string[];
  checkpoints: string[];
}

export type GitDiffScope = 'uncommitted' | 'branch' | 'agent_edits' | 'turn';

export interface GitDiffParams {
  thread_id: string;
  path?: string;
  paths?: string[];
  staged?: boolean;
  base_ref?: string;
  target_ref?: string;
  scope?: GitDiffScope;
  turn_id?: string;
  ignore_whitespace?: boolean;
}

export interface GitDiffResult {
  diff: string;
  files?: { path: string; additions: number; deletions: number; binary?: boolean }[];
  stats?: { summary?: string };
  truncated: boolean;
  git?: boolean;
  scope?: GitDiffScope;
  branch?: string | null;
  base_branch?: string | null;
}

export interface GitCommitParams {
  thread_id: string;
  message: string;
  stage_all?: boolean;
  paths?: string[];
}

export interface GitCommitResult {
  ok: boolean;
  commit_sha?: string;
  summary?: string;
  error?: string;
}

export interface ArchiveGetParams {
  thread_id: string;
  step_ids: number[];
  offset?: number;
  limit_bytes?: number;
}

export interface ArchivedStep {
  step_id: number;
  commands: string[];
  exit_code: number | null;
  content: string;
  truncated: boolean;
}

export interface ArchiveGetResult {
  steps: ArchivedStep[];
}

export interface TurnRollbackParams {
  thread_id: string;
  target_turn_id: string;
  restore_workspace?: boolean;
}

export interface TurnRollbackChangedFile {
  status: string;
  path: string;
}

export interface TurnRollbackPreviewResult {
  target_turn_id: string;
  has_checkpoint: boolean;
  has_file_changes: boolean;
  changed_files: TurnRollbackChangedFile[];
  prompt?: string;
}

export interface TurnRollbackResult {
  rolled_back?: boolean;
  thread_id?: string;
  target_turn_id?: string;
  restore_workspace?: boolean;
  restored_workspace?: boolean;
  restored_prompt?: string;
  seq_id?: number;
  new_head_seq?: number;
}

export interface PlanResolveParams {
  thread_id: string;
  approval_id: string;
  decision: 'approve' | 'revise' | 'reject';
  feedback?: string;
}

export interface PlanResolveResult {
  accepted: boolean;
  approval_id: string;
  decision: 'approve' | 'revise' | 'reject';
}

export interface QuestionResolveParams {
  thread_id: string;
  question_id: string;
  answers?: QuestionAnswer[];
  cancelled?: boolean;
  client_id?: string;
}

export interface QuestionResolveResult {
  accepted: boolean;
  question_id: string;
  cancelled?: boolean;
}
