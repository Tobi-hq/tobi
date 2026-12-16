/**
 * Mention search/resolve and integrated terminal session RPC types.
 *
 * Extracted from `threads.ts` to keep protocol modules concise and readable.
 */

export type MentionKind =
  | 'file'
  | 'rule'
  | 'conversation'
  | 'skill'
  | 'archive_step'
  | 'plugin'
  | 'plugin_item'
  | 'quote'
  | 'image';

export type MentionScope =
  | 'all'
  | 'files'
  | 'rules'
  | 'conversations'
  | 'skills'
  | 'archive'
  | 'plugins'
  | 'plugin_provider';

export interface TurnAttachment {
  kind: MentionKind;
  ref: string;
  label?: string;
  content?: string;
  plugin_id?: string;
  prefix?: string;
  icon?: string;
  metadata?: Record<string, unknown>;
}

export interface MentionItem {
  id?: string;
  kind: MentionKind;
  ref: string;
  label: string;
  description?: string;
  icon?: string;
  group?: string;
  prefix?: string;
  plugin_id?: string;
  metadata?: Record<string, unknown>;
}

export interface MentionProviderSummary {
  plugin_id: string;
  prefix: string;
  title?: string;
  description?: string;
  icon?: string;
  has_resolver?: boolean;
}

export interface MentionPluginSummary {
  plugin_id: string;
  name?: string;
  label?: string;
  description?: string;
  icon?: string;
  capabilities?: string[];
  mention_prefixes?: string[];
}

export interface MentionMarketplaceHint {
  plugin_id: string;
  name?: string;
  description?: string;
  capabilities?: string[];
  mention_prefixes?: string[];
  prefix?: string;
  prefixes?: string[];
  installed?: boolean;
  enabled?: boolean;
  source?: string;
  source_alias?: string;
}

export interface MentionSearchParams {
  thread_id?: string;
  workspace_root?: string;
  scope?: MentionScope;
  prefix?: string;
  plugin_id?: string;
  query?: string;
  limit?: number;
}

export interface MentionSearchResult {
  scope?: string;
  query?: string;
  prefix?: string | null;
  items?: MentionItem[];
  groups?: {
    files?: MentionItem[];
    rules?: MentionItem[];
    conversations?: MentionItem[];
    skills?: MentionItem[];
    archive?: MentionItem[];
    plugins?: MentionItem[];
    plugin_provider?: MentionItem[];
    [k: string]: MentionItem[] | undefined;
  };
  files?: MentionItem[];
  rules?: MentionItem[];
  conversations?: MentionItem[];
  skills?: MentionItem[];
  archive?: MentionItem[];
  plugins?: MentionPluginSummary[];
  providers?: MentionProviderSummary[];
  marketplace_hints?: MentionMarketplaceHint[];
}

export interface MentionResolveParams {
  kind: MentionKind;
  ref: string;
  plugin_id?: string;
  prefix?: string;
  thread_id?: string;
  workspace_root?: string;
  max_bytes?: number;
}

export interface MentionResolveResult {
  kind: MentionKind;
  ref: string;
  label: string;
  content: string;
  truncated?: boolean;
  metadata?: Record<string, unknown>;
}

export interface TerminalShellOption {
  kind: string;
  label: string;
  executable: string;
}

export interface TerminalSessionInfo {
  terminal_id: string;
  shell: string;
  shell_kind: string;
  shell_label?: string;
  cwd: string;
  pid: number;
  cols: number;
  rows: number;
  exited: boolean;
  exit_code?: number | null;
}

export interface TerminalCreateParams {
  thread_id?: string;
  cwd?: string;
  shell?: string;
  cols?: number;
  rows?: number;
}

export interface TerminalCreateResult extends TerminalSessionInfo {
  available_shells: TerminalShellOption[];
}

export interface TerminalWriteParams {
  terminal_id: string;
  data: string;
}

export interface TerminalResizeParams {
  terminal_id: string;
  cols: number;
  rows: number;
}

export interface TerminalCloseParams {
  terminal_id: string;
}

export interface TerminalListResult {
  terminals: TerminalSessionInfo[];
  available_shells: TerminalShellOption[];
}
