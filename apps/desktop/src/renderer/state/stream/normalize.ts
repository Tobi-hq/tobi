/**
 * Item normalization and row projection helpers for `thread.event` payloads.
 *
 * Pure functions converting untyped JSON-RPC payloads into strongly typed
 * `Item` and `StreamRow` structures without mutating inputs.
 */
import type {
  ActivityToolKind,
  AssistantMessageItem,
  ErrorItem,
  FoldedSegmentItem,
  Item,
  PluginUiItem,
  PluginUiLayer,
  PluginUiTree,
  TelemetryItem,
  ToolCallItem,
  Turn,
  WidgetItem,
} from '../../../rpc/protocol';
import { parseTelemetry } from '../../../rpc/parse.mjs';
import type { StreamRow, TerminalLine } from './types';

export function normalizeToolCall(raw: Record<string, unknown>): ToolCallItem {
  const res =
    typeof raw.result === 'object' && raw.result !== null
      ? (raw.result as Record<string, unknown>)
      : undefined;
  const rawArgs = raw.arguments ?? raw.args;
  const args =
    typeof rawArgs === 'object' && rawArgs !== null && !Array.isArray(rawArgs)
      ? (rawArgs as Record<string, unknown>)
      : {};
  const stdoutVal = raw.stdout ?? res?.stdout ?? res?.output;
  const stderrVal = raw.stderr ?? res?.stderr ?? res?.error;
  const exitRaw = raw.exit_code ?? res?.exit_code;
  const okRaw = raw.ok ?? res?.ok;
  return {
    item_id: String(raw.item_id ?? ''),
    turn_id: String(raw.turn_id ?? ''),
    kind: 'tool_call',
    status: (raw.status as ToolCallItem['status']) ?? 'started',
    tool_name: String(raw.tool_name ?? 'tool'),
    arguments: args,
    stdout:
      typeof stdoutVal === 'string'
        ? stdoutVal
        : stdoutVal !== undefined && stdoutVal !== null
          ? String(stdoutVal)
          : undefined,
    stderr:
      typeof stderrVal === 'string'
        ? stderrVal
        : stderrVal !== undefined && stderrVal !== null
          ? String(stderrVal)
          : undefined,
    result: raw.result,
    exit_code: typeof exitRaw === 'number' ? exitRaw : exitRaw === null ? null : undefined,
    ok: typeof okRaw === 'boolean' ? okRaw : undefined,
  };
}

export function normalizeFoldedSegment(raw: Record<string, unknown>): FoldedSegmentItem | null {
  const seg = (typeof raw.segment === 'object' && raw.segment !== null
    ? raw.segment
    : raw) as Record<string, unknown>;
  const segId = String(seg.segment_id ?? raw.item_id ?? '');
  if (!segId) return null;
  const archived = Array.isArray(seg.archived_steps)
    ? seg.archived_steps.filter((n): n is number => typeof n === 'number' && Number.isFinite(n))
    : [];
  return {
    item_id: String(raw.item_id ?? `fold-${segId}`),
    turn_id: String(raw.turn_id ?? ''),
    kind: 'folded_segment',
    status: (raw.status as FoldedSegmentItem['status']) ?? 'completed',
    segment: {
      segment_id: segId,
      goal: typeof seg.goal === 'string' ? seg.goal : '',
      status: (seg.status as FoldedSegmentItem['segment']['status']) ?? 'done',
      summary: typeof seg.summary === 'string' ? seg.summary : '',
      folded: Boolean(seg.folded ?? true),
      start_step: Number(seg.start_step) || 0,
      end_step: Number(seg.end_step) || 0,
      archived_steps: archived,
      raw_tokens: Number(seg.raw_tokens) || 0,
      summary_tokens: Number(seg.summary_tokens) || 0,
      pinned: Boolean(seg.pinned),
    },
  };
}

export function normalizePluginUiItem(raw: Record<string, unknown>): PluginUiItem | null {
  const pluginId = typeof raw.plugin_id === 'string' ? raw.plugin_id : '';
  const viewId = typeof raw.view_id === 'string' ? raw.view_id : '';
  if (!pluginId || !viewId) return null;
  const rawLayer = raw.layer ?? raw.kind;
  const layer: PluginUiLayer | undefined =
    rawLayer === 'webview' ? 'webview' : rawLayer === 'declarative' ? 'declarative' : undefined;
  return {
    item_id: String(raw.item_id ?? `pui-${pluginId}-${viewId}`),
    turn_id: String(raw.turn_id ?? ''),
    kind: 'plugin_ui',
    status: (raw.status as PluginUiItem['status']) ?? 'completed',
    plugin_id: pluginId,
    view_id: viewId,
    layer,
    title: typeof raw.title === 'string' ? raw.title : undefined,
    tree:
      raw.tree && typeof raw.tree === 'object'
        ? (raw.tree as PluginUiTree)
        : undefined,
  };
}

export function normalizeWidgetItem(raw: Record<string, unknown>): WidgetItem | null {
  const w =
    typeof raw.widget === 'object' && raw.widget !== null
      ? (raw.widget as Record<string, unknown>)
      : raw;
  const widgetId = String(w.widget_id ?? raw.item_id ?? '').trim();
  const title = String(w.title ?? 'Interactive Widget').trim();
  const html = typeof w.html === 'string' ? w.html : '';
  const rawSpec = w.spec;
  const spec =
    typeof rawSpec === 'object' &&
    rawSpec !== null &&
    Array.isArray((rawSpec as Record<string, unknown>).body) &&
    ((rawSpec as Record<string, unknown>).body as unknown[]).length > 0
      ? (rawSpec as WidgetItem['widget']['spec'])
      : null;
  if (!widgetId || (!spec && !html.trim())) return null;
  const mode: 'native' | 'html' =
    w.mode === 'native' || (spec !== null && w.mode !== 'html') ? 'native' : 'html';
  const rawHeight = w.height;
  const height =
    typeof rawHeight === 'number' && Number.isFinite(rawHeight) ? rawHeight : null;
  return {
    item_id: String(raw.item_id ?? widgetId),
    turn_id: String(raw.turn_id ?? ''),
    kind: 'widget',
    status: (raw.status as WidgetItem['status']) ?? 'completed',
    widget: {
      widget_id: widgetId,
      title,
      mode,
      html,
      spec,
      summary: typeof w.summary === 'string' && w.summary.trim() ? w.summary : undefined,
      height,
    },
  };
}

export function normalizeErrorItem(raw: Record<string, unknown>): ErrorItem {
  const errObj =
    typeof raw.error === 'object' && raw.error !== null
      ? (raw.error as Record<string, unknown>)
      : undefined;
  const msg =
    typeof raw.error === 'string'
      ? raw.error
      : typeof errObj?.message === 'string'
        ? errObj.message
        : typeof raw.message === 'string'
          ? raw.message
          : 'Unknown error';
  return {
    item_id: String(raw.item_id ?? ''),
    turn_id: String(raw.turn_id ?? ''),
    kind: 'error',
    status: (raw.status as ErrorItem['status']) ?? 'completed',
    error: {
      code: typeof errObj?.code === 'number' ? errObj.code : undefined,
      message: msg,
      detail: errObj?.detail,
    },
  };
}

/** Convert an event payload into a typed `Item` snapshot, or `null` if unknown. */
export function toItem(payload: Record<string, unknown>): Item | null {
  const raw = (payload.item as Record<string, unknown> | undefined) ?? payload;
  const kind = raw.kind as string | undefined;
  switch (kind) {
    case 'assistant_message':
      return {
        item_id: String(raw.item_id ?? ''),
        turn_id: String(raw.turn_id ?? ''),
        kind: 'assistant_message',
        status: (raw.status as AssistantMessageItem['status']) ?? 'started',
        text: typeof raw.text === 'string' ? raw.text : '',
        reasoning: typeof raw.reasoning === 'string' ? raw.reasoning : undefined,
        is_final: typeof raw.is_final === 'boolean' ? raw.is_final : undefined,
      };
    case 'tool_call':
      return normalizeToolCall(raw);
    case 'folded_segment':
      return normalizeFoldedSegment(raw);
    case 'telemetry':
      try {
        return {
          ...(raw as unknown as TelemetryItem),
          item_id: String(raw.item_id ?? ''),
          turn_id: String(raw.turn_id ?? ''),
          kind: 'telemetry',
          status: (raw.status as TelemetryItem['status']) ?? 'completed',
          telemetry: parseTelemetry((raw as Record<string, unknown>).telemetry),
        };
      } catch {
        return null;
      }
    case 'plugin_ui':
      return normalizePluginUiItem(raw);
    case 'widget':
      return normalizeWidgetItem(raw);
    case 'error':
      return normalizeErrorItem(raw);
    default:
      return null;
  }
}

/** Wrap a typed `Item` into its corresponding `StreamRow`. */
export function rowForItem(item: Item): StreamRow | null {
  switch (item.kind) {
    case 'assistant_message':
      return { type: 'assistant', item };
    case 'tool_call':
      return { type: 'tool_call', item };
    case 'folded_segment':
      return { type: 'folded', item };
    case 'telemetry':
      return { type: 'telemetry', item };
    case 'plugin_ui':
      return { type: 'plugin_ui', item };
    case 'widget':
      return { type: 'widget', item };
    case 'error':
      return { type: 'error', item };
    default:
      return null;
  }
}

/** Immutably insert or update a `Turn` record in the turns array. */
export function upsertTurn(turns: Turn[], turn: Turn): Turn[] {
  if (!turn.turn_id) return turns;
  const idx = turns.findIndex((t) => t.turn_id === turn.turn_id);
  if (idx >= 0) {
    const copy = turns.slice();
    copy[idx] = {
      ...copy[idx],
      ...turn,
      checkpoint_ref: turn.checkpoint_ref ?? copy[idx].checkpoint_ref,
    };
    return copy;
  }
  return [...turns, turn];
}

/** Classify the active in-flight tool call kind for companion/pet activity events. */
export function computeActiveToolKind(rows: readonly StreamRow[]): ActivityToolKind | null {
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const r = rows[i];
    if (
      r.type === 'tool_call' &&
      r.item.status !== 'completed' &&
      r.item.status !== 'cancelled' &&
      r.item.status !== 'failed'
    ) {
      const tn = r.item.tool_name.toLowerCase();
      if (tn.includes('edit') || tn.includes('patch') || tn.includes('write')) return 'edit';
      if (tn.includes('grep') || tn.includes('glob') || tn.includes('search')) return 'search';
      if (tn.includes('shell') || tn.includes('bash') || tn.includes('exec')) return 'shell';
      if (tn.includes('read') || tn.includes('list')) return 'read';
      return 'other';
    }
  }
  return null;
}

/** Build Inspector terminal lines from tool_call rows. */
export function extractTerminalLines(rows: readonly StreamRow[]): TerminalLine[] {
  const out: TerminalLine[] = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (row.type !== 'tool_call') continue;
    const args = row.item.arguments ?? {};
    const cmd = typeof args.command === 'string' ? args.command : undefined;
    if (cmd) out.push({ id: `${row.item.item_id}-cmd`, text: `$ ${cmd}`, tone: 'muted' });
    if (row.item.stdout) out.push({ id: `${row.item.item_id}-out`, text: row.item.stdout, tone: 'normal' });
    if (row.item.stderr) out.push({ id: `${row.item.item_id}-err`, text: row.item.stderr, tone: 'del' });
  }
  return out;
}
