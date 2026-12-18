/**
 * Pure classification, status-checking, argument-extraction, and summary
 * helpers for tool calls.
 *
 * Shared across `ToolCards`, `ToolRow`, `ToolDetailCards`, and `PlanToolCard`.
 */
import type { ToolCallItem } from '../../../rpc/protocol';
import { isUnifiedDiff } from './InlineDiff';

// ---------------------------------------------------------------------------
// Constants & Types
// ---------------------------------------------------------------------------

const READ_TOOLS = new Set(['read_file', 'read', 'grep', 'glob', 'search', 'ls', 'list']);
const EDIT_TOOLS = new Set(['apply_patch', 'edit', 'write_file', 'write', 'create_file']);
const RUN_TOOLS = new Set(['bash', 'shell', 'run', 'terminal', 'execute']);
const PLAN_TOOLS = new Set(['enter_plan_mode', 'update_plan', 'exit_plan_mode']);

export type ToolKind = 'read' | 'edit' | 'run' | 'plan' | 'other';

export const EMPTY_TOOL_ARGS: Record<string, unknown> = {};

// ---------------------------------------------------------------------------
// Status & Classification Helpers
// ---------------------------------------------------------------------------

/** Returns true when a tool call is still actively running/streaming. */
export function isToolCallRunning(call: Pick<ToolCallItem, 'status'>): boolean {
  const s = call.status as string;
  return s !== 'completed' && s !== 'cancelled' && s !== 'failed';
}

/** Returns true when a tool call was cancelled. */
export function isToolCallCancelled(call: Pick<ToolCallItem, 'status'>): boolean {
  return (call.status as string) === 'cancelled';
}

/** Returns true when a tool call failed (`status === 'failed'` or `ok === false`). */
export function isToolCallFailed(call: Pick<ToolCallItem, 'status' | 'ok' | 'exit_code'>): boolean {
  const s = call.status as string;
  if (s === 'cancelled') return false;
  if (s === 'failed') return true;
  if (call.ok === false) return true;
  return call.exit_code != null && call.exit_code !== 0;
}

/** Classifies a tool name into a display category (`read`, `edit`, `run`, `plan`, `other`). */
export function classifyTool(name: string): ToolKind {
  const n = (name || '').toLowerCase();
  if (PLAN_TOOLS.has(n)) return 'plan';
  if (EDIT_TOOLS.has(n)) return 'edit';
  if (RUN_TOOLS.has(n)) return 'run';
  if (READ_TOOLS.has(n)) return 'read';
  if (n.includes('edit') || n.includes('patch') || n.includes('write') || n.includes('create')) {
    return 'edit';
  }
  if (n.includes('bash') || n.includes('shell') || n.includes('run') || n.includes('exec')) {
    return 'run';
  }
  if (n.includes('read') || n.includes('grep') || n.includes('glob') || n.includes('list')) {
    return 'read';
  }
  return 'other';
}

/** Returns true if the tool name represents a grep/search operation. */
export function isSearchTool(name: string): boolean {
  const n = (name || '').toLowerCase();
  return n === 'grep' || n === 'search' || n.includes('grep') || n.includes('search');
}

/** Returns true if the tool name represents a directory/glob listing operation. */
export function isListTool(name: string): boolean {
  const n = (name || '').toLowerCase();
  return n === 'glob' || n === 'ls' || n === 'list' || n.includes('glob');
}

export function extractToolPath(args: Record<string, unknown> | undefined): string {
  if (!args) return '';
  for (const key of ['path', 'file_path', 'filepath', 'file', 'target']) {
    const val = args[key];
    if (typeof val === 'string' && val.trim()) {
      return val.trim();
    }
  }
  return '';
}

export function strOr(v: unknown): string | null {
  return typeof v === 'string' && v.trim() ? v.trim() : null;
}

export function numOr(v: unknown): number | undefined {
  return typeof v === 'number' && Number.isFinite(v) ? v : undefined;
}

export function plural(n: number, one: string, many: string): string {
  return n === 1 ? one : many;
}

export function tryParseJsonRecord(text?: string): Record<string, unknown> | null {
  if (!text) return null;
  const trimmed = text.trim();
  if (!trimmed.startsWith('{')) return null;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    return null;
  }
  return null;
}

export function formatJsonIfValid(text: string): string {
  if (!text || text.includes('\x1b')) return text;
  const trimmed = text.trim();
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return text;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    return JSON.stringify(parsed, null, 2);
  } catch {
    return text;
  }
}

// ---------------------------------------------------------------------------
// Tool Metadata & Group Summaries
// ---------------------------------------------------------------------------

/** Counts commands, unique edited/read files, searches, and active/cancelled/failed calls. */
export function countToolCalls(calls: ToolCallItem[]): {
  commands: number;
  edits: number;
  reads: number;
  searches: number;
  others: number;
  running: number;
  cancelled: number;
  failed: number;
} {
  let commands = 0;
  const editedFiles = new Set<string>();
  let anonEdits = 0;
  const readFiles = new Set<string>();
  let anonReads = 0;
  let searches = 0;
  let others = 0;
  let running = 0;
  let cancelled = 0;
  let failed = 0;

  for (const c of calls) {
    if (isToolCallRunning(c)) running++;
    else if (isToolCallCancelled(c)) cancelled++;
    else if (isToolCallFailed(c)) failed++;

    const name = c.tool_name || '';
    const kind = classifyTool(name);
    if (kind === 'run') {
      commands++;
    } else if (kind === 'edit') {
      const p = extractToolPath(c.arguments);
      if (p) editedFiles.add(p);
      else anonEdits++;
    } else if (isSearchTool(name) || isListTool(name)) {
      searches++;
    } else if (kind === 'read') {
      const p = extractToolPath(c.arguments);
      if (p) readFiles.add(p);
      else anonReads++;
    } else {
      others++;
    }
  }

  return {
    commands,
    edits: editedFiles.size + anonEdits,
    reads: readFiles.size + anonReads,
    searches,
    others,
    running,
    cancelled,
    failed,
  };
}

/** Builds a concise human-readable summary string for a group of tool calls. */
export function summarizeToolGroup(calls: ToolCallItem[]): string {
  const { commands, edits, reads, searches, others, running } = countToolCalls(calls);

  if (running > 0) {
    const nonZero = [commands, edits, reads, searches, others].filter((n) => n > 0).length;
    if (nonZero === 0) return 'Running...';
    if (nonZero === 1) {
      if (commands) return `Running ${commands} ${plural(commands, 'command', 'commands')}...`;
      if (edits) return `Editing ${edits} ${plural(edits, 'file', 'files')}...`;
      if (reads) return `Reading ${reads} ${plural(reads, 'file', 'files')}...`;
      if (searches) return searches === 1 ? 'Searching...' : `Searching (${searches})...`;
      return `Calling ${others} ${plural(others, 'tool', 'tools')}...`;
    }
  }

  const clauses: string[] = [];
  if (commands) clauses.push(`ran ${commands} ${plural(commands, 'command', 'commands')}`);
  if (edits) clauses.push(`edited ${edits} ${plural(edits, 'file', 'files')}`);
  if (reads) clauses.push(`read ${reads} ${plural(reads, 'file', 'files')}`);
  if (searches) clauses.push(`searched ${searches} ${plural(searches, 'time', 'times')}`);
  if (others) clauses.push(`called ${others} ${plural(others, 'tool', 'tools')}`);

  if (clauses.length === 0) {
    return running > 0 ? 'Running...' : 'Ran 0 commands';
  }
  const joined = clauses.join(', ');
  const summary = joined[0].toUpperCase() + joined.slice(1);
  return running > 0 ? `${summary} (running)...` : summary;
}

export function runPurposeOfTool(call: ToolCallItem): string | null {
  if (classifyTool(call.tool_name) !== 'run') return null;
  const a = call.arguments ?? EMPTY_TOOL_ARGS;
  for (const key of ['description', 'purpose', 'summary', 'label']) {
    const v = strOr(a[key]);
    if (v) return v;
  }
  return null;
}

export function pathOfTool(call: ToolCallItem): string | null {
  const a = call.arguments ?? EMPTY_TOOL_ARGS;
  const runPurpose = runPurposeOfTool(call);
  if (runPurpose) {
    return runPurpose.length > 72 ? `${runPurpose.slice(0, 72)}…` : runPurpose;
  }
  if (isSearchTool(call.tool_name)) {
    for (const key of ['pattern', 'query', 'path', 'file_path', 'rel_path']) {
      const v = a[key];
      if (typeof v === 'string' && v) return v.length > 72 ? `${v.slice(0, 72)}…` : v;
    }
  }
  for (const key of ['path', 'file_path', 'rel_path', 'target', 'file']) {
    const v = a[key];
    if (typeof v === 'string' && v) return v;
  }
  for (const key of ['command', 'cmd', 'pattern', 'query']) {
    const v = a[key];
    if (typeof v === 'string' && v) return v.length > 72 ? `${v.slice(0, 72)}…` : v;
  }
  return null;
}

export function scopeOfTool(call: ToolCallItem, primaryTarget: string | null): string | null {
  if (!isSearchTool(call.tool_name) && !isListTool(call.tool_name)) return null;
  const a = call.arguments ?? EMPTY_TOOL_ARGS;
  for (const key of ['path', 'glob', 'pattern']) {
    const v = a[key];
    if (typeof v === 'string' && v && v !== primaryTarget) {
      return `in ${v}`;
    }
  }
  return null;
}

export function lineRangeOfTool(call: ToolCallItem): string | null {
  const a = call.arguments ?? EMPTY_TOOL_ARGS;
  const start = numOr(a.start_line);
  const end = numOr(a.end_line);
  if (start !== undefined && end !== undefined) {
    return start === end ? `L${start}` : `L${start}–${end}`;
  }
  if (start !== undefined) return `L${start}+`;
  if (end !== undefined) return `L1–${end}`;
  return null;
}

export function deltaOfTool(call: ToolCallItem): { add?: number; del?: number } | null {
  const a = call.arguments ?? EMPTY_TOOL_ARGS;
  const add = numOr(a.additions) ?? numOr(a.added);
  const del = numOr(a.deletions) ?? numOr(a.removed);
  if (add !== undefined || del !== undefined) return { add, del };

  if (classifyTool(call.tool_name) === 'edit' && call.stdout && isUnifiedDiff(call.stdout)) {
    let diffAdd = 0;
    let diffDel = 0;
    for (const line of call.stdout.split('\n')) {
      if (line.startsWith('+') && !line.startsWith('+++')) diffAdd++;
      else if (line.startsWith('-') && !line.startsWith('---')) diffDel++;
    }
    if (diffAdd > 0 || diffDel > 0) return { add: diffAdd, del: diffDel };
  }
  return null;
}
