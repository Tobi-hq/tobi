/**
 * Slash command execution, UI action routing, and command output handling for
 * `App.tsx`. Extracted from `useAppTurnActions.ts` to keep hooks <= 400 lines.
 */
import {
  useCallback,
  useMemo,
  type Dispatch,
  type MutableRefObject,
  type SetStateAction,
} from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  CommandDescriptor,
  CommandExecuteResult,
  CommandUiAction,
  Telemetry,
  Thread,
  TurnAttachment,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import type { StreamState } from '../../state/stream';
import {
  executeSlashCommand,
  mergeCommands,
  resolveSlashCommand,
  type LocalCommandContext,
  type PaletteScope,
} from '../CommandPalette';
import { flagsToAgentMode, type AgentMode } from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import type { NavView } from '../LeftRail';
import { SETTINGS_CATEGORY_ORDER, type SettingsCategory, type SettingsScope } from '../settings/model';
import { useFeedback } from '../ui';
import { PINNED_THREADS_KEY, persistStringList } from './storage';

const INSPECTION_CMDS = new Set([
  'doctor', 'skills', 'hooks', 'status', 'sandbox', 'archive', 'worktree',
  'agents', 'tasks', 'context', 'cost', 'diff', 'pin', 'unpin',
  'mcp', 'memory', 'plugins', 'config',
]);

export interface UseAppCommandActionsParams {
  client: TobiRpcClient;
  resolvedWorkspaceRootRef: MutableRefObject<string>;
  thread: Thread | null;
  view: NavView;
  setView: Dispatch<SetStateAction<NavView>>;
  serverCommands: CommandDescriptor[];
  setBanner: Dispatch<SetStateAction<string | null>>;
  pickFolder: () => Promise<string | null>;
  openWorkspace: (
    workspaceRoot: string,
    initialPrompt?: string,
    projectIdOverride?: string | null,
    initialAttachments?: TurnAttachment[],
    opts?: { displayPrompt?: string; planMode?: boolean; goalMode?: boolean },
  ) => Promise<void>;
  openThread: (threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>;
  refreshExtensions: () => Promise<void>;
  refreshRecentThreads: () => Promise<void>;
  setServerReloadSeq: Dispatch<SetStateAction<number>>;
  openInspectorTab: (kind: InspectorTabRequest['kind'], prefill?: string, filePath?: string, autoSubmit?: boolean) => void;
  setStream: Dispatch<SetStateAction<StreamState>>;
  setPluginsFocus: Dispatch<SetStateAction<{ tab?: 'marketplace' | 'installed'; section?: 'mcp'; nonce: number } | null>>;
  setSettingsScope: Dispatch<SetStateAction<SettingsScope>>;
  setSettingsProjectKey: Dispatch<SetStateAction<string | null>>;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  setTelemetry: Dispatch<SetStateAction<Telemetry | null>>;
  setTelemetryOpen: Dispatch<SetStateAction<boolean>>;
  setRemoteError: Dispatch<SetStateAction<string | null>>;
  setRemoteModalOpen: Dispatch<SetStateAction<boolean>>;
  openPalette: (scope?: PaletteScope) => void;
  setDiffRefresh: Dispatch<SetStateAction<number>>;
  setCommandOutputModal: Dispatch<SetStateAction<{ command: string; text: string; data?: CommandExecuteResult } | null>>;
  setAgentMode: Dispatch<SetStateAction<AgentMode>>;
  refreshActiveThreadMetadata: () => Promise<void>;
  archiveThread: (threadId: string, opts?: { silent?: boolean }) => void;
  setPinnedThreads: Dispatch<SetStateAction<string[]>>;
}

/** Manage slash command catalog, execution, and UI side-effects. */
export function useAppCommandActions({
  client,
  resolvedWorkspaceRootRef,
  thread,
  view,
  setView,
  serverCommands,
  setBanner,
  pickFolder,
  openWorkspace,
  openThread,
  refreshExtensions,
  refreshRecentThreads,
  setServerReloadSeq,
  openInspectorTab,
  setStream,
  setPluginsFocus,
  setSettingsScope,
  setSettingsProjectKey,
  setSettingsInitialCategory,
  setTelemetry,
  setTelemetryOpen,
  setRemoteError,
  setRemoteModalOpen,
  openPalette,
  setDiffRefresh,
  setCommandOutputModal,
  setAgentMode,
  refreshActiveThreadMetadata,
  archiveThread,
  setPinnedThreads,
}: UseAppCommandActionsParams) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const local: LocalCommandContext = useMemo(
    () => ({
      openHelp: () =>
        setBanner(
          'Desktop slash menu: /compact /btw /review /init /memory /plan /goal /reload /export (plus plugin commands).',
        ),
    }),
    [setBanner],
  );

  const allCommands = useMemo(() => mergeCommands(serverCommands), [serverCommands]);

  const runSlashPrompt = useCallback(
    async (
      expandedPrompt: string,
      meta?: { displayPrompt?: string; planMode?: boolean; goalMode?: boolean },
    ) => {
      if (meta?.planMode !== undefined || meta?.goalMode !== undefined) {
        setAgentMode(flagsToAgentMode(meta.planMode, meta.goalMode));
      }
      if (thread) {
        await client.call('turn.start', {
          thread_id: thread.thread_id,
          prompt: expandedPrompt,
          ...(meta?.displayPrompt ? { display_prompt: meta.displayPrompt } : {}),
          ...(meta?.planMode !== undefined ? { plan_mode: meta.planMode } : {}),
          ...(meta?.goalMode !== undefined ? { goal_mode: meta.goalMode } : {}),
        });
        return;
      }
      const ws = resolvedWorkspaceRootRef.current || (await pickFolder());
      if (ws) await openWorkspace(ws, expandedPrompt, undefined, undefined, meta);
    },
    [client, openWorkspace, pickFolder, resolvedWorkspaceRootRef, setAgentMode, thread],
  );

  const handleAfterSlashCommand = useCallback(
    (command: string, res: CommandExecuteResult) => {
      if (res.plan_mode !== undefined || res.goal_mode !== undefined) {
        setAgentMode(flagsToAgentMode(res.plan_mode, res.goal_mode));
      }
      if (command === 'reload' || command === 'reload-plugins') {
        setServerReloadSeq((n) => n + 1);
        void refreshExtensions();
      }
    },
    [refreshExtensions, setAgentMode, setServerReloadSeq],
  );

  const handleSwitchThread = useCallback(
    async (
      nextThreadId: string,
      meta?: CommandExecuteResult | { archived_parent_thread_id?: string | null },
    ) => {
      await refreshRecentThreads();
      await openThread(nextThreadId, 0);
      const supersededId =
        meta && typeof meta === 'object' ? (meta.archived_parent_thread_id ?? null) : null;
      if (supersededId && supersededId !== nextThreadId) {
        setPinnedThreads((prev) => {
          if (!prev.includes(supersededId)) return prev;
          const withoutOld = prev.filter((id) => id !== supersededId);
          const next = withoutOld.includes(nextThreadId)
            ? withoutOld
            : [nextThreadId, ...withoutOld];
          persistStringList(PINNED_THREADS_KEY, next);
          return next;
        });
        archiveThread(supersededId, { silent: true });
      }
      setServerReloadSeq((n) => n + 1);
      void refreshExtensions();
    },
    [
      archiveThread,
      openThread,
      refreshExtensions,
      refreshRecentThreads,
      setPinnedThreads,
      setServerReloadSeq,
    ],
  );

  const handleThreadsReloaded = useCallback(
    async (
      reloaded: Array<{
        old_thread_id: string;
        new_thread_id: string;
        archived_parent_thread_id?: string | null;
      }>,
      activeThreadId?: string | null,
    ) => {
      if (reloaded.length === 0) return;
      const replacements = new Map<string, string>();
      for (const item of reloaded) {
        const oldId = item.archived_parent_thread_id ?? item.old_thread_id;
        if (oldId && item.new_thread_id && oldId !== item.new_thread_id) {
          replacements.set(oldId, item.new_thread_id);
        }
      }
      if (replacements.size > 0) {
        setPinnedThreads((prev) => {
          let changed = false;
          const next: string[] = [];
          for (const id of prev) {
            const rep = replacements.get(id);
            if (rep) {
              changed = true;
              if (!next.includes(rep)) next.push(rep);
            } else if (!next.includes(id)) {
              next.push(id);
            }
          }
          if (!changed) return prev;
          persistStringList(PINNED_THREADS_KEY, next);
          return next;
        });
        for (const oldId of replacements.keys()) {
          archiveThread(oldId, { silent: true });
        }
      }
      await refreshRecentThreads();
      if (activeThreadId) {
        const hit = reloaded.find((r) => r.old_thread_id === activeThreadId);
        if (hit && hit.new_thread_id) {
          await openThread(hit.new_thread_id, 0);
        }
      }
      setServerReloadSeq((n) => n + 1);
      void refreshExtensions();
    },
    [
      archiveThread,
      openThread,
      refreshExtensions,
      refreshRecentThreads,
      setPinnedThreads,
      setServerReloadSeq,
    ],
  );

  const dismissCommandOutput = useCallback(
    (id: string) => {
      setStream((prev) => ({
        ...prev,
        rows: prev.rows.filter((r) => !(r.type === 'command_output' && r.id === id)),
      }));
    },
    [setStream],
  );

  const handleCommandUiAction = useCallback(
    async (action: CommandUiAction, res: CommandExecuteResult) => {
      switch (action.type) {
        case 'open_view':
          if (action.view === 'plugins') {
            if (action.tab === 'marketplace' || action.tab === 'installed' || action.section === 'mcp') {
              setPluginsFocus((prev) => ({
                tab:
                  action.tab === 'marketplace'
                    ? 'marketplace'
                    : action.tab === 'installed' || action.section === 'mcp'
                      ? 'installed'
                      : undefined,
                section: action.section === 'mcp' ? 'mcp' : undefined,
                nonce: (prev?.nonce ?? 0) + 1,
              }));
            }
            setView('plugins');
          } else if (action.view === 'automations') {
            setView('automations');
          } else if (action.view === 'settings') {
            setSettingsScope('user');
            setSettingsProjectKey(null);
            setView('settings');
          } else if (action.view === 'conversation') {
            setView('conversation');
          }
          break;
        case 'open_settings': {
          const cat = SETTINGS_CATEGORY_ORDER.includes(action.category as SettingsCategory)
            ? (action.category as SettingsCategory)
            : 'general';
          setSettingsScope('user');
          setSettingsProjectKey(null);
          setSettingsInitialCategory(cat);
          setView('settings');
          break;
        }
        case 'open_inspector':
          if (thread?.thread_id) {
            setView('conversation');
            openInspectorTab(action.tab);
          }
          break;
        case 'open_telemetry':
          if (res.telemetry) setTelemetry(res.telemetry);
          setTelemetryOpen(true);
          break;
        case 'open_remote_modal':
          setRemoteError(null);
          setRemoteModalOpen(true);
          break;
        case 'open_palette':
          openPalette(action.scope);
          break;
        case 'refresh_thread':
          if (res.telemetry) setTelemetry(res.telemetry);
          await refreshActiveThreadMetadata();
          break;
        case 'refresh_threads':
          void refreshRecentThreads();
          break;
        case 'refresh_workspace':
          setDiffRefresh((n) => n + 1);
          break;
      }
    },
    [
      openInspectorTab,
      openPalette,
      refreshActiveThreadMetadata,
      refreshRecentThreads,
      setDiffRefresh,
      setPluginsFocus,
      setRemoteError,
      setRemoteModalOpen,
      setSettingsInitialCategory,
      setSettingsProjectKey,
      setSettingsScope,
      setTelemetry,
      setTelemetryOpen,
      setView,
      thread?.thread_id,
    ],
  );

  const handleCommandResult = useCallback(
    (text: string, res?: CommandExecuteResult, command?: string) => {
      if (res?.telemetry) {
        setTelemetry(res.telemetry);
      }
      if (res?.export_json) {
        const fileName = `tobi-export-${thread?.thread_id ?? 'thread'}.json`;
        try {
          const blob = new Blob([res.export_json], { type: 'application/json' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = fileName;
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          window.setTimeout(() => URL.revokeObjectURL(url), 1000);
          toast(t('commandOutput.exportSaved', { file: fileName }), { tone: 'success' });
        } catch {
          void navigator.clipboard?.writeText(res.export_json);
          toast(t('commandOutput.exportCopied'), { tone: 'success' });
        }
        return;
      }

      const navigatedAway =
        res?.ui_action &&
        (res.ui_action.type === 'open_view' ||
          res.ui_action.type === 'open_settings' ||
          res.ui_action.type === 'open_remote_modal' ||
          res.ui_action.type === 'open_palette');

      if (navigatedAway) {
        if (text && !text.includes('\n')) toast(text, { tone: 'info' });
        return;
      }

      const shouldShowCard =
        text.includes('\n') || text.length > 140 || Boolean(command && INSPECTION_CMDS.has(command));

      if (shouldShowCard) {
        const cmdName = command ?? 'command';
        if (thread?.thread_id && view === 'conversation') {
          setStream((prev) => ({
            ...prev,
            rows: [
              ...prev.rows,
              {
                type: 'command_output',
                command: cmdName,
                text,
                data: res,
                id: `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
              },
            ],
          }));
        } else {
          setCommandOutputModal({ command: cmdName, text, data: res });
        }
        return;
      }

      toast(text, { tone: 'info' });
    },
    [setCommandOutputModal, setStream, setTelemetry, t, thread?.thread_id, toast, view],
  );

  const runSlashCommand = useCallback(
    async (rawInput: string) => {
      const parsed = resolveSlashCommand(rawInput, allCommands);
      if (parsed?.name === 'btw') {
        if (!thread?.thread_id) {
          toast(t('composer.slashNeedsThread'), { tone: 'info' });
          return;
        }
        openInspectorTab('btw', parsed.args.trim() || undefined, undefined, Boolean(parsed.args.trim()));
        return;
      }
      if (parsed?.name === 'compact' && thread?.thread_id) {
        toast(t('composer.compactingContext'), { tone: 'info' });
      }
      await executeSlashCommand({
        rawInput,
        catalog: allCommands,
        client,
        threadId: thread?.thread_id ?? null,
        workspaceRoot: thread?.workspace_root || resolvedWorkspaceRootRef.current || null,
        local,
        onResult: handleCommandResult,
        onPrompt: runSlashPrompt,
        onSwitchThread: handleSwitchThread,
        onUiAction: handleCommandUiAction,
        onAfterExecute: handleAfterSlashCommand,
        requiresThreadMessage: t('composer.slashNeedsThread'),
        formatApplyHint: (hint) => t('stream.reloadApplyHint', { hint }),
      });
    },
    [
      allCommands,
      client,
      handleAfterSlashCommand,
      handleCommandResult,
      handleCommandUiAction,
      handleSwitchThread,
      local,
      openInspectorTab,
      resolvedWorkspaceRootRef,
      runSlashPrompt,
      t,
      thread?.thread_id,
      thread?.workspace_root,
      toast,
    ],
  );

  return {
    allCommands,
    runSlashPrompt,
    handleSwitchThread,
    handleThreadsReloaded,
    dismissCommandOutput,
    runSlashCommand,
  };
}
