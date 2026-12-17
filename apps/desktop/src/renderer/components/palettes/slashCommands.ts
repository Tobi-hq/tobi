/**
 * slashCommands — client-local slash-command boundary, server `command.execute`
 * dispatcher, and `CommandPalette` scope/entry types.
 */
import type {
  CommandDescriptor,
  CommandExecuteResult,
  CommandUiAction,
  FsEntry,
  ThreadSummary,
} from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import type { MsgKey } from '../../i18n';
import type { WorkspaceOption } from '../NewConversationView';
import type { SettingsCategory } from '../settings/model';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

/** Context callbacks for strictly client-local UI commands. */
export interface LocalCommandContext {
  openHelp: () => void;
}

/** Omnibox scope tabs supported by `CommandPalette`. */
export type PaletteScope = 'commands' | 'files' | 'threads' | 'projects' | 'settings';

/** Action entry registered in the desktop `CommandPalette`. */
export interface DesktopCommand {
  id: string;
  label: string;
  keywords?: string;
  icon: string;
  shortcut?: string;
  run: () => void;
}

/** Normalized item rendered in the `CommandPalette` results list. */
export type OmniboxEntry =
  | { kind: 'command'; key: string; cmd: DesktopCommand }
  | { kind: 'file'; key: string; entry: FsEntry }
  | { kind: 'thread'; key: string; thread: ThreadSummary; archived: boolean }
  | { kind: 'project'; key: string; project: WorkspaceOption }
  | {
      kind: 'setting';
      key: string;
      category: SettingsCategory;
      title: string;
      subtitle: string;
      icon: string;
      isCategory: boolean;
    };

/** The strict client-local set for Desktop GUI. */
export const CLIENT_LOCAL_COMMANDS: CommandDescriptor[] = [
  { name: 'help', aliases: [], description: 'Show available slash commands', scope: 'global', category: 'ui' },
];

/**
 * Core server/UI commands hidden from the Desktop `/` autocomplete popover
 * (still executable when typed manually, and kept in full for CLI/TUI).
 */
export const DESKTOP_HIDDEN_CORE_COMMANDS = new Set<string>([
  'help',
  'clear',
  'context',
  'resume',
  'rewind',
  'fork',
  'rename',
  'model',
  'effort',
  'fast',
  'permissions',
  'sandbox',
  'connect',
  'config',
  'mcp',
  'plugins',
  'skills',
  'agents',
  'tasks',
  'hooks',
  'diff',
  'cost',
  'status',
  'doctor',
  'remote-control',
  'pin',
  'unpin',
  'archive',
  'worktree',
  'automations',
]);

/** Filter out TUI-oriented built-in commands from the Desktop `/` autocomplete list. */
export function filterDesktopSlashCommands(commands: CommandDescriptor[]): CommandDescriptor[] {
  return commands.filter((c) => !DESKTOP_HIDDEN_CORE_COMMANDS.has(c.name.toLowerCase()));
}

/** Argument usage hints displayed beside slash commands in Composer autocomplete. */
export const COMMAND_ARG_HINT: Record<string, string> = {
  btw: '<question>',
  rename: '<title>',
  pin: '<segment_id>',
  unpin: '<segment_id>',
  archive: '<step_id>',
  mcp: '[list|add|remove|enable|disable ...]',
  model: '[provider] <model>',
  permissions: '[ask|on-request|full]',
  config: '[set] <key> [value]',
  memory: '[list|add [--project] <note>]',
  worktree: '[list|create|apply|remove ...]',
  tasks: '[list|logs <id>|kill <id>]',
  automations: '[list|run <id>]',
  plan: '[on|off|status|<task>]',
  effort: '[low|medium|high|max|default]',
  fast: '[on|off]',
};

/** Metadata describing each omnibox scope pill. */
export const SCOPE_META: {
  id: PaletteScope;
  labelKey: MsgKey;
  placeholderKey: MsgKey;
  icon: string;
}[] = [
  { id: 'commands', labelKey: 'palette.scopeCommands', placeholderKey: 'palette.placeholderCommands', icon: 'terminal' },
  { id: 'files', labelKey: 'palette.scopeFiles', placeholderKey: 'palette.placeholderFiles', icon: 'description' },
  { id: 'threads', labelKey: 'palette.scopeThreads', placeholderKey: 'palette.placeholderThreads', icon: 'chat_bubble_outline' },
  { id: 'projects', labelKey: 'palette.scopeProjects', placeholderKey: 'palette.placeholderProjects', icon: 'folder' },
  { id: 'settings', labelKey: 'palette.scopeSettings', placeholderKey: 'palette.placeholderSettings', icon: 'settings' },
];

// ---------------------------------------------------------------------------
// Helpers & Dispatcher
// ---------------------------------------------------------------------------

/** Merge client-local UI commands with server-registered slash commands. */
export function mergeCommands(serverCmds: CommandDescriptor[]): CommandDescriptor[] {
  const localNames = new Set(CLIENT_LOCAL_COMMANDS.map((c) => c.name));
  return [...CLIENT_LOCAL_COMMANDS, ...serverCmds.filter((c) => !localNames.has(c.name))];
}

/** Parse `/command args` input and match it against the merged command catalog. */
export function resolveSlashCommand(
  rawInput: string,
  catalog: CommandDescriptor[],
): { name: string; args: string; descriptor?: CommandDescriptor } | null {
  const trimmed = rawInput.trim();
  if (!trimmed.startsWith('/')) return null;
  const body = trimmed.slice(1).trim();
  if (!body) return null;
  const sp = body.search(/\s/);
  const token = (sp < 0 ? body : body.slice(0, sp)).toLowerCase();
  const args = sp < 0 ? '' : body.slice(sp + 1).trim();
  const descriptor = catalog.find(
    (c) =>
      c.name.toLowerCase() === token ||
      c.aliases.some((a) => a.toLowerCase() === token),
  );
  return { name: descriptor?.name ?? token, args, descriptor };
}

/** Execute a slash command either via the strict client-local boundary or `command.execute`. */
export async function executeSlashCommand(opts: {
  rawInput: string;
  catalog: CommandDescriptor[];
  client: TobiRpcClient;
  threadId: string | null;
  workspaceRoot?: string | null;
  local: LocalCommandContext;
  onResult: (text: string, res?: CommandExecuteResult, command?: string) => void;
  onPrompt?: (
    prompt: string,
    meta?: { displayPrompt?: string; planMode?: boolean; goalMode?: boolean },
  ) => void | Promise<void>;
  onSwitchThread?: (threadId: string, result: CommandExecuteResult) => void | Promise<void>;
  onUiAction?: (action: CommandUiAction, result: CommandExecuteResult) => void | Promise<void>;
  onAfterExecute?: (command: string, result: CommandExecuteResult) => void;
  requiresThreadMessage?: string;
  formatApplyHint?: (hint: string) => string;
}): Promise<void> {
  const parsed = resolveSlashCommand(opts.rawInput, opts.catalog);
  if (!parsed || !parsed.name) return;
  const { name, args, descriptor } = parsed;

  switch (name) {
    case 'help':
      opts.local.openHelp();
      return;
    default:
      break;
  }

  if (descriptor?.scope === 'thread' && !opts.threadId) {
    opts.onResult(
      opts.requiresThreadMessage ??
        `/${name} requires an active conversation. Send a message first to start one.`,
    );
    return;
  }

  try {
    const res = await opts.client.call('command.execute', {
      thread_id: opts.threadId ?? undefined,
      ...(opts.workspaceRoot ? { workspace_root: opts.workspaceRoot } : {}),
      command: name,
      args: args || undefined,
      raw_input: opts.rawInput.trim(),
    });
    if (res.kind === 'prompt' && typeof res.prompt === 'string' && opts.onPrompt) {
      await opts.onPrompt(res.prompt, {
        displayPrompt: res.display_prompt,
        planMode: res.plan_mode,
        goalMode: res.goal_mode,
      });
      if (res.ui_action) await opts.onUiAction?.(res.ui_action, res);
      opts.onAfterExecute?.(name, res);
      return;
    }
    if (res.kind === 'action' && res.action === 'switch_thread' && typeof res.thread_id === 'string') {
      await opts.onSwitchThread?.(res.thread_id, res);
      if (res.ui_action) await opts.onUiAction?.(res.ui_action, res);
      opts.onAfterExecute?.(name, res);
      if (res.output) opts.onResult(res.output, res, name);
      return;
    }
    if (res.ui_action) {
      await opts.onUiAction?.(res.ui_action, res);
    }
    opts.onAfterExecute?.(name, res);
    const baseText =
      res.output ??
      (res.items ? `[${res.items.length} item(s) returned]` : `/${name}: ${res.kind}`);
    const text =
      res.apply_hint && !baseText.includes(res.apply_hint)
        ? `${baseText} ${
            opts.formatApplyHint
              ? opts.formatApplyHint(res.apply_hint)
              : `(Run ${res.apply_hint} to apply to current thread.)`
          }`
        : baseText;
    opts.onResult(text, res, name);
  } catch (e) {
    opts.onResult(`/${name} failed: ${e instanceof Error ? e.message : String(e)}`);
  }
}
