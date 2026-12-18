/**
 * Turn execution, quoting, context pinning, and thread configuration actions
 * for `App.tsx`, composing `useAppCommandActions`.
 */
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  CommandDescriptor,
  CommandExecuteResult,
  Effort,
  Telemetry,
  Thread,
  TurnAttachment,
} from '../../../rpc/protocol';
import {
  appendOptimisticPrompt,
  rollbackOptimisticPrompt,
  type StreamState,
} from '../../state/stream';
import type { PaletteScope } from '../CommandPalette';
import {
  agentModeToFlags,
  flagsToAgentMode,
  tierToPolicies,
  type AgentMode,
  type SecurityTier,
} from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import type { NavView } from '../LeftRail';
import type { SettingsCategory, SettingsScope } from '../settings/model';
import { cancelMessageFlight, claimPendingFlight, nextOptimisticClientKey } from '../ui';
import type { Theme } from './storage';
import { useAppCommandActions } from './useAppCommandActions';

export interface UseAppTurnActionsParams {
  client: TobiRpcClient;
  streamRef: MutableRefObject<StreamState>;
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
  refreshActiveThreadMetadata: () => Promise<void>;
  archiveThread: (threadId: string, opts?: { silent?: boolean }) => void;
  setPinnedThreads: Dispatch<SetStateAction<string[]>>;
}

/** Manage active-turn execution, slash commands, and thread settings mutations. */
export function useAppTurnActions(params: UseAppTurnActionsParams) {
  const {
    client,
    thread,
    setThread,
    getPrompt,
    setPrompt,
    tier,
    setTier,
    llmAutoApprove,
    setLlmAutoApprove,
    setComposerError,
    openInspectorTab,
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
    setStream,
  } = params;

  const commandActions = useAppCommandActions(params);
  const { runSlashCommand } = commandActions;

  const sendTurn = useCallback(
    async (raw?: string, attachments?: TurnAttachment[]) => {
      const text = (raw ?? getPrompt()).trim();
      const hasAtts = Boolean(attachments && attachments.length > 0);
      if (!thread || (!text && !hasAtts)) return;
      if (text.startsWith('/')) {
        setPrompt('');
        await runSlashCommand(text);
        return;
      }
      const flightId = claimPendingFlight();
      const clientKey = nextOptimisticClientKey();
      setPrompt('');
      setComposerError(null);
      setStream((prev) =>
        appendOptimisticPrompt(prev, {
          clientKey,
          text,
          attachments: hasAtts ? attachments : undefined,
          flightId: flightId ?? undefined,
        }),
      );
      try {
        await client.call('turn.start', {
          thread_id: thread.thread_id,
          prompt: text,
          ...(hasAtts ? { attachments } : {}),
        });
      } catch (e) {
        cancelMessageFlight(flightId);
        setStream((prev) => rollbackOptimisticPrompt(prev, clientKey));
        setPrompt(text);
        setComposerError(`turn.start failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, getPrompt, runSlashCommand, setComposerError, setPrompt, setStream, thread],
  );

  const cancelTurn = useCallback(async () => {
    if (!thread) return;
    try {
      await client.call('turn.cancel', { thread_id: thread.thread_id });
    } catch (e) {
      setComposerError(`turn.cancel failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [client, setComposerError, thread]);

  const onPin = useCallback(
    async (segmentId: string, pinned: boolean) => {
      if (!thread) return;
      await client.call('context.pin', { thread_id: thread.thread_id, segment_id: segmentId, pinned });
    },
    [client, thread],
  );

  const quoteIntoPrompt = useCallback(
    (quotedText: string) => {
      const clean = quotedText.trim();
      if (!clean) return;
      setPendingQuote((prev) => ({ nonce: (prev?.nonce ?? 0) + 1, text: clean }));
      setThreadComposerFocusSeq((n) => n + 1);
    },
    [setPendingQuote, setThreadComposerFocusSeq],
  );

  const askSideQuestion = useCallback(
    (quotedText: string) => {
      const clean = quotedText.trim();
      const snippet = clean.length > 400 ? `${clean.slice(0, 400)}…` : clean;
      openInspectorTab('btw', snippet || undefined);
    },
    [openInspectorTab],
  );

  const changeTier = useCallback(
    async (next: SecurityTier) => {
      const previous = tier;
      setTier(next);
      if (!thread) return;
      const targetThreadId = thread.thread_id;
      try {
        const updated = await client.call('thread.configure', {
          thread_id: targetThreadId,
          ...tierToPolicies(next),
        });
        setThread((prev) => {
          if (!prev || prev.thread_id !== targetThreadId) return prev;
          return {
            ...prev,
            sandbox_policy: updated.sandbox_policy ?? prev.sandbox_policy,
            approval_policy: updated.approval_policy ?? prev.approval_policy,
          };
        });
      } catch (e) {
        setTier(previous);
        setComposerError(`Security tier unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, setComposerError, setThread, setTier, thread, tier],
  );

  const selectModel = useCallback(
    async (provName: string | undefined, modelName: string) => {
      const prevProvider = selectedProvider ?? thread?.provider ?? undefined;
      const prevModel = selectedModel ?? thread?.model ?? undefined;
      setSelectedProvider(provName);
      setSelectedModel(modelName);
      if (!thread) return;
      const targetThreadId = thread.thread_id;
      try {
        const updated = await client.call('thread.configure', {
          thread_id: targetThreadId,
          provider: provName,
          model: modelName,
        });
        setThread((prev) => {
          if (!prev || prev.thread_id !== targetThreadId) return prev;
          return {
            ...prev,
            provider: updated.provider ?? provName,
            model: updated.model ?? modelName,
          };
        });
      } catch (e) {
        setSelectedProvider(prevProvider);
        setSelectedModel(prevModel);
        setComposerError(`Model switch failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [
      client,
      selectedModel,
      selectedProvider,
      setComposerError,
      setSelectedModel,
      setSelectedProvider,
      setThread,
      thread,
    ],
  );

  const selectReasoningEffort = useCallback(
    async (next: Effort | 'default') => {
      const previous = reasoningEffort;
      setReasoningEffort(next);
      if (!thread) {
        await client
          .call('config.set', { key: 'reasoning_effort', value: next === 'default' ? '' : next })
          .catch(() => undefined);
        return;
      }
      const targetThreadId = thread.thread_id;
      try {
        const updated = await client.call('thread.configure', {
          thread_id: targetThreadId,
          reasoning_effort: next,
        });
        setThread((prev) => {
          if (!prev || prev.thread_id !== targetThreadId) return prev;
          return {
            ...prev,
            reasoning_effort: updated.reasoning_effort ?? (next === 'default' ? null : next),
          };
        });
      } catch (e) {
        setReasoningEffort(previous);
        setComposerError(`Reasoning effort unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, reasoningEffort, setComposerError, setReasoningEffort, setThread, thread],
  );

  const selectAgentMode = useCallback(
    async (next: AgentMode) => {
      const previous = agentMode;
      setAgentMode(next);
      if (!thread) return;
      const targetThreadId = thread.thread_id;
      const flags = agentModeToFlags(next);
      try {
        const updated = await client.call('thread.configure', {
          thread_id: targetThreadId,
          ...flags,
        });
        const resolved = flagsToAgentMode(
          updated.plan_mode ?? flags.plan_mode,
          updated.goal_mode ?? flags.goal_mode,
        );
        setAgentMode(resolved);
        setThread((prev) => {
          if (!prev || prev.thread_id !== targetThreadId) return prev;
          return {
            ...prev,
            plan_mode: Boolean(updated.plan_mode ?? flags.plan_mode),
            goal_mode: Boolean(updated.goal_mode ?? flags.goal_mode),
          };
        });
      } catch (e) {
        setAgentMode(previous);
        setComposerError(`Mode unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [agentMode, client, setAgentMode, setComposerError, setThread, thread],
  );

  const toggleLlmAutoApprove = useCallback(
    async (next: boolean) => {
      const previous = llmAutoApprove;
      setLlmAutoApprove(next);
      if (!thread) return;
      const targetThreadId = thread.thread_id;
      try {
        const updated = await client.call('thread.configure', {
          thread_id: targetThreadId,
          llm_auto_approve: next,
        });
        const resolved = Boolean(updated.llm_auto_approve ?? next);
        setLlmAutoApprove(resolved);
        setThread((prev) => {
          if (!prev || prev.thread_id !== targetThreadId) return prev;
          return { ...prev, llm_auto_approve: resolved };
        });
      } catch (e) {
        setLlmAutoApprove(previous);
        setComposerError(`AI auto-approval unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, llmAutoApprove, setComposerError, setLlmAutoApprove, setThread, thread],
  );

  return {
    ...commandActions,
    sendTurn,
    cancelTurn,
    onPin,
    quoteIntoPrompt,
    askSideQuestion,
    changeTier,
    selectModel,
    selectReasoningEffort,
    selectAgentMode,
    toggleLlmAutoApprove,
  };
}
