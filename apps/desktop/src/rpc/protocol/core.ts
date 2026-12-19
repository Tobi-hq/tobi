import type {
  JsonRpcNotification,
} from './jsonrpc';
import type {
  PluginUiLayer,
  PluginUiTree,
} from './plugins';

// ---------------------------------------------------------------------------
// Core primitives  (PROTOCOL.md §3.1)
// ---------------------------------------------------------------------------

export type SandboxPolicy = 'read-only' | 'workspace-write' | 'danger-full-access';
export type ApprovalPolicy = 'ask' | 'auto' | 'full' | 'on-request' | 'always-ask' | 'never';
export type BillingMode = 'pay_as_you_go' | 'subscription' | 'self_hosted';
export type ProviderProtocol =
  | 'openai_responses'
  | 'anthropic_messages'
  | 'openai_chat'
  | 'gemini';
export type Effort = 'low' | 'medium' | 'high' | 'max';
export type ModelProfile = 'frontier-cloud' | 'midtier-fast' | 'local-vllm';

export type TurnStatus = 'running' | 'completed' | 'cancelled' | 'failed';
export type ItemStatus = 'started' | 'delta' | 'completed';
export type ToolCallStatus = ItemStatus | 'cancelled' | 'failed';

export type ItemKind =
  | 'assistant_message'
  | 'tool_call'
  | 'folded_segment'
  | 'telemetry'
  | 'plugin_ui'
  | 'widget'
  | 'approval_request'
  | 'error';

/** A persisted approval awaiting a decision (PROTOCOL.md §4.1). */
export interface PendingApproval {
  approval_id: string;
  thread_id: string;
  turn_id: string;
  step: number;
  tool_name: string;
  reason: string;
  command_preview: string;
  suggested_prefix?: string | null;
  affected_paths: string[];
  llm_verdict?: 'ask' | 'deny' | null;
  llm_summary?: string | null;
  llm_risk_reason?: string | null;
  llm_model?: string | null;
  status: 'pending' | 'resolved';
  created_at: string;
  resolved_at: string | null;
  resolved_by_client_id: string | null;
  decision: ApprovalDecision | null;
}

export type ApprovalDecision = 'allow_once' | 'allow_thread' | 'allow_prefix' | 'deny';

export interface ApprovalRule {
  rule_id: string;
  tool_name: string;
  prefix: string[];
  prefix_display: string;
  workspace_root: string | null;
  created_at: string;
}

export interface ContextSegment {
  segment_id: string;
  goal: string;
  status: 'active' | 'done' | 'abandoned';
  folded?: boolean;
  summary: string;
  start_step: number;
  end_step: number;
  archived_steps: number[];
  pinned: boolean;
  raw_tokens: number;
  summary_tokens: number;
}

/** FoldedSegmentItem payload (PROTOCOL.md §5.1). `kind === 'folded_segment'`. */
export interface FoldedSegmentItem {
  item_id: string;
  turn_id: string;
  kind: 'folded_segment';
  status: ItemStatus;
  segment: ContextSegment;
}

export type PricingSource =
  | 'user_override'
  | 'gateway_live'
  | 'remote_cache'
  | 'bundled'
  | 'estimated_ratio';

/** Cost block of a TelemetryItem. USD fields are null under `estimated_ratio`. */
export interface TelemetryCost {
  pricing_source: PricingSource;
  billing_mode: BillingMode;
  /** null when pricing_source === 'estimated_ratio' (never fabricated). */
  turn_cost_usd: number | null;
  session_cost_usd: number | null;
  cache_saved_usd: number | null;
  long_context_cliff: {
    threshold: number;
    multiplier: number;
    tokens_to_cliff: number;
  } | null;
}

export interface CacheTtl {
  cache_ttl_s: number;
  seconds_remaining: number;
  ttl_expired: boolean;
}

export interface CompactionTotals {
  compaction_calls: number;
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
}

export interface Telemetry {
  source: 'main' | 'compact';
  model: string;
  profile: ModelProfile;
  prompt_tokens: number;
  cached_tokens: number;
  uncached_tokens: number;
  cache_write_tokens: number;
  output_tokens: number;
  output_tps?: number | null;
  generation_ms?: number | null;
  ttft_ms?: number | null;
  kv_hit_rate: number;
  horizon_step: number;
  est_active_tokens: number;
  context_budget: number;
  cost: TelemetryCost;
  cache_ttl: CacheTtl;
  compaction_totals: CompactionTotals;
}

/** TelemetryItem payload (PROTOCOL.md §5.2). `kind === 'telemetry'`. */
export interface TelemetryItem {
  item_id: string;
  turn_id: string;
  kind: 'telemetry';
  status: ItemStatus;
  telemetry: Telemetry;
}

export interface ToolCallItem {
  item_id: string;
  turn_id: string;
  kind: 'tool_call';
  status: ToolCallStatus;
  tool_name: string;
  arguments?: Record<string, unknown>;
  stdout?: string;
  stderr?: string;
  result?: unknown;
  exit_code?: number | null;
  ok?: boolean;
}

export interface AssistantMessageItem {
  item_id: string;
  turn_id: string;
  kind: 'assistant_message';
  status: ItemStatus;
  text: string;
  reasoning?: string;
  is_final?: boolean;
}

export interface ErrorItem {
  item_id: string;
  turn_id: string;
  kind: 'error';
  status: ItemStatus;
  error: { code?: number; message: string; detail?: unknown };
}

export interface ApprovalRequestItem {
  item_id: string;
  turn_id: string;
  kind: 'approval_request';
  status: ItemStatus;
  approval: PendingApproval;
}

export interface PluginUiItem {
  item_id: string;
  turn_id: string;
  kind: 'plugin_ui';
  status: ItemStatus;
  plugin_id: string;
  view_id: string;
  layer?: PluginUiLayer;
  title?: string;
  tree?: PluginUiTree;
}

export type WidgetTone = 'neutral' | 'accent' | 'positive' | 'warning' | 'danger';

export interface NativeWidgetNode {
  type: string;
  [key: string]: unknown;
}

export interface NativeWidgetSpec {
  state?: Record<string, string | number | boolean>;
  body: NativeWidgetNode[];
}

export interface WidgetPayload {
  widget_id: string;
  title: string;
  mode?: 'native' | 'html';
  html: string;
  spec?: NativeWidgetSpec | null;
  summary?: string;
  height?: number | null;
}

export interface WidgetItem {
  item_id: string;
  turn_id: string;
  kind: 'widget';
  status: ItemStatus;
  widget: WidgetPayload;
}

/** Discriminated union of every renderable Item payload. */
export type Item =
  | AssistantMessageItem
  | ToolCallItem
  | FoldedSegmentItem
  | TelemetryItem
  | PluginUiItem
  | WidgetItem
  | ApprovalRequestItem
  | ErrorItem;

export interface Turn {
  turn_id: string;
  thread_id: string;
  status: TurnStatus;
  checkpoint_ref?: string | null;
}

export interface PlanStepItem {
  index: number;
  title: string;
  status: 'pending' | 'in_progress' | 'done' | 'abandoned';
  detail?: string;
}

export interface PendingPlanApproval {
  approval_id: string;
  thread_id: string;
  turn_id: string;
  title: string;
  summary?: string;
  plan: string;
  plan_file?: string;
  created_at?: string;
}

export interface QuestionOption {
  label: string;
  description?: string;
}

export interface QuestionItem {
  id: string;
  header?: string;
  question: string;
  options: QuestionOption[];
  multi_select?: boolean;
  allow_other?: boolean;
}

export interface PendingQuestion {
  question_id: string;
  thread_id: string;
  turn_id: string;
  title?: string;
  questions: QuestionItem[];
  created_at?: string;
}

export interface SecretPromptField {
  key: string;
  title: string;
  description?: string;
  required: boolean;
  configured: boolean;
}

export interface PendingSecretPrompt {
  prompt_id: string;
  thread_id: string;
  turn_id: string;
  plugin_id: string;
  plugin_name: string;
  reason?: string;
  fields: SecretPromptField[];
  created_at?: string;
}

export interface QuestionAnswer {
  id: string;
  question?: string;
  selected: string[];
  other_text?: string;
}

export interface SubagentThreadMeta {
  run_id: string;
  name: string;
  role: string;
  profile: string;
  status: string;
  workspace_mode?: string;
  worktree_path?: string | null;
}

export interface Thread {
  thread_id: string;
  parent_thread_id?: string | null;
  subagent_meta?: SubagentThreadMeta | null;
  title?: string;
  workspace_root: string;
  project_id?: string | null;
  additional_roots?: string[];
  sandbox_backend?: string;
  sandbox_policy: SandboxPolicy;
  approval_policy: ApprovalPolicy;
  model_profile: ModelProfile;
  provider?: string | null;
  model?: string;
  provider_protocol?: ProviderProtocol;
  billing_mode?: BillingMode;
  reasoning_effort?: Effort | null;
  plan_mode?: boolean;
  goal_mode?: boolean;
  llm_auto_approve?: boolean;
  plan_goal?: string;
  plan_steps?: PlanStepItem[];
  pending_plan_approval?: PendingPlanApproval | null;
  pending_question?: PendingQuestion | null;
  pending_secret_prompt?: PendingSecretPrompt | null;
  frozen_toolset_digest: string;
  horizon_step: number;
  head_seq: number;
  active_turn_id?: string | null;
  active_turn?: Turn | null;
  pending_approvals: PendingApproval[];
}

// ---------------------------------------------------------------------------
// thread.event notification  (PROTOCOL.md §3.3)
// ---------------------------------------------------------------------------

export type ThreadEventName =
  | 'item.started'
  | 'item.delta'
  | 'item.completed'
  | 'approval.requested'
  | 'approval.resolved'
  | 'turn.started'
  | 'turn.completed'
  | 'turn.cancelled'
  | 'turn.failed'
  | 'error'
  | 'thread.rolled_back'
  | 'thread.reloaded'
  | 'thread.renamed'
  | 'thread.configured'
  | 'context.pinned'
  | 'plugin.ui.updated'
  | 'task.updated'
  | 'subagent.updated'
  | 'swarm.message'
  | 'plan.updated'
  | 'plan.mode_changed'
  | 'plan.approval_requested'
  | 'plan.approval_resolved'
  | 'question.requested'
  | 'question.resolved'
  | 'plugin.secret_prompt.requested'
  | 'plugin.secret_prompt.resolved';

export interface ItemStartedPayload {
  turn_id: string;
  item_id: string;
  kind: ItemKind;
  [key: string]: unknown;
}

export interface ItemDeltaPayload {
  turn_id: string;
  item_id: string;
  kind: ItemKind;
  delta: {
    text?: string;
    stdout?: string;
    stderr?: string;
    patch?: string;
    [key: string]: unknown;
  };
}

export interface ItemCompletedPayload {
  turn_id: string;
  item_id: string;
  kind: ItemKind;
  item?: Item;
  [key: string]: unknown;
}

export interface ApprovalPayload {
  approval: PendingApproval;
  approval_id?: string;
  decision?: ApprovalDecision;
  [key: string]: unknown;
}

export type ThreadEventPayload =
  | ItemStartedPayload
  | ItemDeltaPayload
  | ItemCompletedPayload
  | ApprovalPayload
  | Record<string, unknown>;

export interface ThreadEventParams {
  thread_id: string;
  seq_id: number;
  replay: boolean;
  timestamp: string;
  event: ThreadEventName;
  payload: ThreadEventPayload;
}

/** Full `thread.event` notification envelope. */
export interface ThreadEventNotification extends JsonRpcNotification<ThreadEventParams> {
  method: 'thread.event';
}
