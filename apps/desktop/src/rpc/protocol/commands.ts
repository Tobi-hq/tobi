/**
 * Slash command, background task, subagent, context, and MCP protocol types
 * (PROTOCOL.md §7.2, §7.3).
 */
import type { ContextSegment, Effort, Item, SandboxPolicy, Telemetry } from './core';
import type { InstalledPluginInfo, SandboxBackendInfo, SandboxEnforcementInfo } from './plugins';
import type { GitDiffResult } from './threads';

export type CredentialBackendName =
  | 'windows_dpapi'
  | 'macos_keychain'
  | 'linux_secret_service'
  | 'file_0600'
  | string;

export interface CredentialBackendStatus {
  backend: CredentialBackendName;
  encrypted_at_rest?: boolean;
  [key: string]: unknown;
}

export interface DoctorResult {
  ok: boolean;
  platform: string;
  python_executable?: string;
  credential_backend?: CredentialBackendName | CredentialBackendStatus;
  sandbox_enforcement?: SandboxEnforcementInfo;
  checks: DoctorCheckItem[];
  remediation?: string[];
  [key: string]: unknown;
}

export interface TraceExportParams {
  thread_id: string;
  format?: 'json' | 'markdown';
  output_path?: string;
  max_step_preview_chars?: number;
}

export interface TraceExportResult {
  thread_id: string;
  format: 'json' | 'markdown';
  content: string;
  bytes: number;
  trace?: Record<string, unknown>;
  output_path?: string;
}

export interface CommandDescriptor {
  name: string;
  aliases: string[];
  args_schema?: Record<string, unknown>;
  description: string;
  scope: 'thread' | 'global';
  category?: string;
  skill_path?: string;
}

export interface CommandListParams {
  thread_id?: string;
}

export type CommandListResult =
  | CommandDescriptor[]
  | {
      commands: CommandDescriptor[];
    };

export interface CommandExecuteParams {
  thread_id?: string;
  workspace_root?: string;
  command: string;
  args?: string;
  raw_input?: string;
}

export interface BackgroundTaskRecord {
  task_id: string;
  thread_id: string;
  command: string;
  label?: string;
  cwd?: string;
  policy?: string;
  is_daemon?: boolean;
  status: 'running' | 'completed' | 'failed' | 'killed' | string;
  pid?: number | null;
  exit_code?: number | null;
  error?: string | null;
  started_at?: number;
  ended_at?: number | null;
  duration_s?: number;
  total_lines?: number;
  tail_preview?: string;
}

export interface SubagentRunRecord {
  run_id: string;
  thread_id: string;
  parent_thread_id?: string;
  child_thread_id?: string;
  name?: string;
  profile: string;
  role?: string;
  goal: string;
  status: 'running' | 'completed' | 'failed' | 'cancelled' | string;
  workspace_mode?: 'inherit' | 'worktree' | string;
  worktree_path?: string | null;
  result_text?: string;
  error?: string | null;
  tool_calls_count?: number;
  turns_count?: number;
  current_tool?: string | null;
  pending_approvals_count?: number;
  accepts_messages?: boolean;
  provider?: string | null;
  model?: string;
  reasoning_effort?: Effort | null;
  allowed_tools?: string[];
  started_at?: number;
  ended_at?: number | null;
  duration_s?: number;
}

export interface SwarmMessageRecord {
  thread_id: string;
  seq: number;
  sender: string;
  sender_thread_id?: string | null;
  text: string;
  mentions: string[];
  created_at: number;
}

export interface SwarmStatusResult {
  thread_id: string;
  head_seq: number;
  members: SubagentRunRecord[];
  messages: SwarmMessageRecord[];
}

export type CommandUiAction =
  | {
      type: 'open_view';
      view: 'plugins' | 'automations' | 'settings' | 'conversation';
      tab?: string;
      section?: string;
    }
  | { type: 'open_settings'; category: string }
  | { type: 'open_inspector'; tab: 'review' | 'btw' | 'terminal' | 'browser' | 'tasks' }
  | { type: 'open_telemetry' }
  | { type: 'open_remote_modal' }
  | {
      type: 'open_palette';
      scope: 'commands' | 'files' | 'threads' | 'projects' | 'settings';
    }
  | { type: 'refresh_thread' | 'refresh_threads' | 'refresh_workspace' };

export interface CommandSegmentSummary {
  segment_id?: string;
  id?: string;
  status?: string;
  folded?: boolean;
  pinned?: boolean;
  summary?: string;
  goal?: string;
}

export interface DoctorCheckItem {
  name: string;
  ok: boolean;
  detail: string;
  hint?: string;
}

export interface McpServerRecord {
  name: string;
  transport: 'stdio' | 'http' | 'sse' | string;
  command?: string;
  args?: string[];
  url?: string;
  env_keys?: string[];
  enabled?: boolean;
  scope?: 'user' | 'project' | string;
  source?: 'config' | 'runtime' | string;
  status?: 'configured' | 'disabled' | 'connected' | 'disconnected' | string;
  connected?: boolean;
  [key: string]: unknown;
}

export interface CommandExecuteResult {
  kind: 'message' | 'items' | 'action' | 'prompt' | 'provider_wizard';
  output?: string;
  prompt?: string;
  display_prompt?: string;
  plan_mode?: boolean;
  goal_mode?: boolean;
  items?: Array<Item | Record<string, unknown> | string>;
  seq_id?: number;
  action?: 'switch_thread' | string;
  thread_id?: string;
  parent_thread_id?: string;
  archived_parent_thread_id?: string | null;
  reloaded?: boolean;
  toolset_changed?: boolean;
  static_prefix_changed?: boolean;
  ttl_expired?: boolean;
  kv_penalty_free?: boolean;
  apply_hint?: string;
  ui_action?: CommandUiAction;
  export_json?: string;
  telemetry?: Telemetry;
  context_budget?: number;
  horizon_step?: number;
  segments?: CommandSegmentSummary[];
  archived_step_ids?: number[];
  pinned_segment_ids?: string[];
  report?: { ok: boolean; checks: DoctorCheckItem[] };
  skills?: Array<{ label: string; description?: string; metadata?: { scope?: string; path?: string } }>;
  profiles?: Array<{ name: string; description?: string; tools?: string[] }>;
  runs?: Array<SubagentRunRecord | { run_id?: string; status?: string; [key: string]: unknown }>;
  tasks?: BackgroundTaskRecord[];
  backends?: SandboxBackendInfo[];
  worktrees?: Array<{ worktree_id?: string; branch?: string; path?: string }>;
  steps?: number[];
  step?: { step_id?: number; exit_code?: number | null; content?: string; missing?: boolean };
  servers?: McpServerRecord[];
  plugins?: InstalledPluginInfo[];
  rules?: Array<{ label: string; metadata?: { scope?: string; path?: string } }>;
  memory_files?: string[];
  status?: { git?: boolean; branch?: string; staged?: string[]; unstaged?: string[]; untracked?: string[] };
  diff?: GitDiffResult;
  [key: string]: unknown;
}

export interface ThreadReloadParams {
  thread_id: string;
  reload_plugins?: boolean;
  reload_static_prefix?: boolean;
  archive_parent?: boolean;
  title?: string;
}

export interface ThreadReloadResult {
  thread_id: string;
  parent_thread_id: string;
  archived_parent_thread_id?: string | null;
  horizon_step: number;
  frozen_toolset_digest: string;
  toolset_changed: boolean;
  static_prefix_changed: boolean;
  ttl_expired: boolean;
  kv_penalty_free: boolean;
  sandbox_backend?: string;
  sandbox_policy?: SandboxPolicy;
}

export interface ContextInspectParams {
  thread_id: string;
}

export type ContextBreakdownCategoryId =
  | 'system_prompt'
  | 'skills'
  | 'tools'
  | 'user_messages'
  | 'tool_calls'
  | 'tool_results'
  | 'reasoning'
  | 'assistant'
  | 'folded';

export interface ContextBreakdownCategory {
  id: ContextBreakdownCategoryId;
  tokens: number;
  chars: number;
  items: number;
}

export interface ContextToolUsage {
  name: string;
  schema_tokens: number;
  call_tokens: number;
  result_tokens: number;
  calls: number;
  total_tokens: number;
}

export interface ContextBreakdown {
  context_budget: number;
  estimated_total_tokens: number;
  reported_prompt_tokens: number;
  free_tokens: number;
  categories: ContextBreakdownCategory[];
  top_tools: ContextToolUsage[];
}

export interface ContextInspectResult {
  context_budget: number;
  horizon_step: number;
  segments: ContextSegment[];
  archived_step_ids: number[];
  telemetry: Telemetry | null;
  pinned_segment_ids: string[];
  breakdown?: ContextBreakdown;
}

export interface ContextPinParams {
  thread_id: string;
  segment_id?: string;
  step_range?: [number, number];
  pinned: boolean;
}

export interface ContextFoldParams {
  thread_id: string;
  segment_id?: string;
  instructions?: string;
}
