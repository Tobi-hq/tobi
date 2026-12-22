/**
 * Composite action hook for `App.tsx`, combining turn/command actions and
 * thread organization/rollback actions.
 */
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  CommandDescriptor,
  CommandExecuteResult,
  Effort,
  Telemetry,
  Thread,
  ThreadSummary,
  TurnAttachment,
} from '../../../rpc/protocol';
import type { StreamState } from '../../state/stream';
import type { PaletteScope } from '../CommandPalette';
import { policiesToTier, type AgentMode, type SecurityTier } from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import type { NavView } from '../LeftRail';
import type { SettingsCategory, SettingsScope } from '../settings/model';
import { persistReasoningEffort, type Theme } from './storage';
import { useAppThreadActions } from './useAppThreadActions';
import { useAppTurnActions } from './useAppTurnActions';

export interface UseAppActionsParams {
  client: TobiRpcClient;
  streamRef: MutableRefObject<StreamState>;
  activeThreadIdRef: MutableRefObject<string | null>;
  resolvedWorkspaceRootRef: MutableRefObject<string>;
  thread: Thread | null;
  setThread: Dispatch<SetStateAction<Thread | null>>;
  view: NavView;
  setView: Dispatch<SetStateAction<NavView>>;
  getPrompt: () => string;
  setPrompt: Dispatch<SetStateAction<string>>;
  tier: SecurityTier;
  setTier: Dispatch<SetStateAction<SecurityTier>>;
  llmAutoApprove: boolean;
  setLlmAutoApprove: Dispatch<SetStateAction<boolean>>;
  serverCommands: CommandDescriptor[];
  setTheme: Dispatch<SetStateAction<Theme>>;
  setVimMode: Dispatch<SetStateAction<boolean>>;
  setBanner: Dispatch<SetStateAction<string | null>>;
  setComposerError: Dispatch<SetStateAction<string | null>>;
  pickFolder: () => Promise<string | null>;
  openWorkspace: (
    workspaceRoot: string,
    initialPrompt?: string,
    projectIdOverride?: string | null,
    initialAttachments?: TurnAttachment[],
    opts?: { displayPrompt?: string; planMode?: boolean; goalMode?: boolean },
  ) => Promise<void>;
  openThread: (threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  refreshExtensions: () => Promise<void>;
  refreshRecentThreads: () => Promise<void>;
  setServerReloadSeq: Dispatch<SetStateAction<number>>;
  setInspectorOpen: Dispatch<SetStateAction<boolean>>;
  setInspectorTabRequest: Dispatch<SetStateAction<InspectorTabRequest | null>>;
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
  setPendingQuote: Dispatch<SetStateAction<{ nonce: number; text: string } | null>>;
  setThreadComposerFocusSeq: Dispatch<SetStateAction<number>>;
  selectedProvider?: string;
  setSelectedProvider: Dispatch<SetStateAction<string | undefined>>;
  selectedModel?: string;
  setSelectedModel: Dispatch<SetStateAction<string | undefined>>;
  reasoningEffort: Effort | 'default';
  setReasoningEffort: Dispatch<SetStateAction<Effort | 'default'>>;
  agentMode: AgentMode;
  setAgentMode: Dispatch<SetStateAction<AgentMode>>;
  setRecentThreads: Dispatch<SetStateAction<ThreadSummary[]>>;
  setPinnedThreads: Dispatch<SetStateAction<string[]>>;
  setPinnedProjects: Dispatch<SetStateAction<string[]>>;
  setUnreadThreads: Dispatch<SetStateAction<string[]>>;
  setArchivedThreads: Dispatch<SetStateAction<string[]>>;
  setDeletedThreads: Dispatch<SetStateAction<string[]>>;
}

/** Compose turn-level and thread-level desktop actions for `App.tsx`. */
export function useAppActions(params: UseAppActionsParams) {
  const {
    client,
    streamRef,
    activeThreadIdRef,
    resolvedWorkspaceRootRef,
    thread,
    setThread,
    view,
    setView,
    getPrompt,
    setPrompt,
    tier,
    setTier,
    llmAutoApprove,
    setLlmAutoApprove,
    serverCommands,
    setTheme,
    setVimMode,
    setBanner,
    setComposerError,
    pickFolder,
    openWorkspace,
    openThread,
    goNewConversation,
    refreshExtensions,
    refreshRecentThreads,
    setServerReloadSeq,
    setInspectorOpen,
    setInspectorTabRequest,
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
    setPendingQuote,
    setThreadComposerFocusSeq,
    selectedProvider,
    setSelectedProvider,
    selectedModel,
    setSelectedModel,
    reasoningEffort,
    setReasoningEffort,
    agentMode,
    setAgentMode,
    setRecentThreads,
    setPinnedThreads,
    setPinnedProjects,
    setUnreadThreads,
    setArchivedThreads,
    setDeletedThreads,
  } = params;

  const openInspectorTab = useCallback(
    (
      kind: InspectorTabRequest['kind'],
      prefill?: string,
      filePath?: string,
      autoSubmit?: boolean,
      reviewTurn?: InspectorTabRequest['reviewTurn'],
    ) => {
      setInspectorOpen(true);
      setInspectorTabRequest((prev) => ({
        kind,
        prefill,
        filePath,
        autoSubmit,
        reviewTurn,
        threadId: thread?.thread_id,
        nonce: (prev?.nonce ?? 0) + 1,
      }));
    },
    [setInspectorOpen, setInspectorTabRequest, thread?.thread_id],
  );

  const refreshActiveThreadMetadata = useCallback(async () => {
    const tid = thread?.thread_id;
    if (!tid) return;
    try {
      const attached = await client.call('thread.attach', {
        thread_id: tid,
        since_seq: streamRef.current.headSeq,
      });
      const threadSnap: Thread = 'thread' in attached ? attached.thread : attached;
      setThread(threadSnap);
      setTier(policiesToTier(threadSnap.sandbox_policy, threadSnap.approval_policy));
      setReasoningEffort(threadSnap.reasoning_effort ?? 'default');
      void refreshRecentThreads();
    } catch {
      /* ignore metadata refresh failures */
    }
  }, [client, refreshRecentThreads, setReasoningEffort, setThread, setTier, streamRef, thread?.thread_id]);

  const setPersistedReasoningEffort = useCallback<Dispatch<SetStateAction<Effort | 'default'>>>(
    (updater) => {
      setReasoningEffort((prev) => {
        const next = typeof updater === 'function' ? updater(prev) : updater;
        persistReasoningEffort(next);
        return next;
      });
    },
    [setReasoningEffort],
  );

  const threadActions = useAppThreadActions({
    client,
    activeThreadIdRef,
    thread,
    setThread,
    setPrompt,
    openThread,
    goNewConversation,
    refreshRecentThreads,
    setDiffRefresh,
    setThreadComposerFocusSeq,
    setRecentThreads,
    setPinnedThreads,
    setPinnedProjects,
    setUnreadThreads,
    setArchivedThreads,
    setDeletedThreads,
  });

  const turnActions = useAppTurnActions({
    client,
    streamRef,
    resolvedWorkspaceRootRef,
    thread,
    setThread,
    view,
    setView,
    getPrompt,
    setPrompt,
    tier,
    setTier,
    llmAutoApprove,
    setLlmAutoApprove,
    serverCommands,
    setTheme,
    setVimMode,
    setBanner,
    setComposerError,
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
    setPendingQuote,
    setThreadComposerFocusSeq,
    selectedProvider,
    setSelectedProvider,
    selectedModel,
    setSelectedModel,
    reasoningEffort,
    setReasoningEffort: setPersistedReasoningEffort,
    agentMode,
    setAgentMode,
    refreshActiveThreadMetadata,
    archiveThread: threadActions.archiveThread,
    setPinnedThreads,
  });

  return {
    ...turnActions,
    ...threadActions,
    openInspectorTab,
  };
}
