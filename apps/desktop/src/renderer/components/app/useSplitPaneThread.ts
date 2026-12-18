/**
 * Self-contained controller hook for a secondary split conversation pane.
 *
 * Isolates its own `StreamStore`, event subscription, telemetry, prompt draft,
 * tier/model/effort controls, and turn/slash actions so two live conversations
 * stream and execute concurrently without colliding.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  CommandDescriptor,
  CommandExecuteResult,
  Effort,
  PendingApproval,
  Telemetry,
  Thread,
  ThreadEventParams,
  TurnAttachment,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  appendOptimisticPrompt,
  createStreamStore,
  rollbackOptimisticPrompt,
  useStreamShell,
} from '../../state/stream';
import { executeSlashCommand, resolveSlashCommand, type LocalCommandContext } from '../CommandPalette';
import {
  agentModeToFlags,
  flagsToAgentMode,
  policiesToTier,
  tierToPolicies,
  type AgentMode,
  type ExecEnv,
  type SecurityTier,
} from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import { cancelMessageFlight, claimPendingFlight, nextOptimisticClientKey, useFeedback } from '../ui';
import { seedStreamFromAttach } from './seedStream';

export interface UseSplitPaneThreadParams {
  client: TobiRpcClient;
  threadId: string;
  serverReloadSeq: number;
  allCommands: CommandDescriptor[];
  isThreadOpenElsewhere: (tid: string, exclude: 'primary' | 'secondary') => boolean;
  onSelectThread: (threadId: string) => void;
  onThreadLoaded: (thread: Thread | null) => void;
  onPendingApprovalChange: (approval: PendingApproval | null) => void;
  openInspectorTab: (kind: InspectorTabRequest['kind'], prefill?: string, filePath?: string, autoSubmit?: boolean) => void;
  refreshRecentThreads: () => Promise<void>;
  refreshExtensions: () => Promise<void>;
  onServerReloadNeeded: () => void;
  onDiffRefreshNeeded: () => void;
  onTasksRefreshNeeded: () => void;
}

/** Attach and manage live RPC state for a single secondary split thread pane. */
export function useSplitPaneThread({
  client,
  threadId,
  serverReloadSeq,
  allCommands,
  isThreadOpenElsewhere,
  onSelectThread,
  onThreadLoaded,
  onPendingApprovalChange,
  openInspectorTab,
  refreshRecentThreads,
  refreshExtensions,
  onServerReloadNeeded,
  onDiffRefreshNeeded,
  onTasksRefreshNeeded,
}: UseSplitPaneThreadParams) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const streamStore = useMemo(() => createStreamStore(), []);
  const shell = useStreamShell(streamStore);

  const [thread, setThread] = useState<Thread | null>(null);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [telemetryOpen, setTelemetryOpen] = useState(false);
  const [prompt, setPrompt] = useState('');
  const [composerError, setComposerError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [tier, setTier] = useState<SecurityTier>('sandbox');
  const [env, setEnv] = useState<ExecEnv>('local');
  const [reasoningEffort, setReasoningEffort] = useState<Effort | 'default'>('default');
  const [agentMode, setAgentMode] = useState<AgentMode>('normal');
  const [llmAutoApprove, setLlmAutoApprove] = useState(false);
  const [pendingQuote, setPendingQuote] = useState<{ nonce: number; text: string } | null>(null);
  const [composerFocusSeq, setComposerFocusSeq] = useState(0);

  const isThreadOpenElsewhereRef = useRef(isThreadOpenElsewhere);
  isThreadOpenElsewhereRef.current = isThreadOpenElsewhere;
  const onThreadLoadedRef = useRef(onThreadLoaded);
  onThreadLoadedRef.current = onThreadLoaded;
  const onPendingApprovalChangeRef = useRef(onPendingApprovalChange);
  onPendingApprovalChangeRef.current = onPendingApprovalChange;

  const running =
    shell.activeTurn !== null
      ? shell.activeTurn.status === 'running'
      : Boolean(thread?.active_turn && thread.active_turn.status === 'running');

  useEffect(() => {
    setPrompt('');
  }, [threadId]);

  const loadThread = useCallback(async (isActive?: () => boolean) => {
    const attached = await client.attachThread(threadId, 0);
    if (isActive && !isActive()) return;
    const { threadSnap, seeded, latestTelemetry } = seedStreamFromAttach(attached);
    client.advanceSeq(threadSnap.thread_id, seeded.headSeq);
    streamStore.setState(seeded);
    setThread(threadSnap);
    setTelemetry(latestTelemetry);
    setTier(policiesToTier(threadSnap.sandbox_policy, threadSnap.approval_policy));
    setReasoningEffort(threadSnap.reasoning_effort ?? 'default');
    setAgentMode(flagsToAgentMode(threadSnap.plan_mode, threadSnap.goal_mode));
    setLlmAutoApprove(Boolean(threadSnap.llm_auto_approve));
    setComposerError(null);
    onThreadLoadedRef.current(threadSnap);
  }, [client, streamStore, threadId]);

  useEffect(() => {
    let active = true;
    void loadThread(() => active).catch((e) => {
      if (!active) return;
      setComposerError(e instanceof Error ? e.message : String(e));
    });
    return () => {
      active = false;
      streamStore.destroy();
      if (!isThreadOpenElsewhereRef.current(threadId, 'secondary')) {
        void client.call('thread.detach', { thread_id: threadId }).catch(() => undefined);
      }
    };
  }, [client, loadThread, serverReloadSeq, streamStore, threadId]);

  useEffect(() => {
    const unsub = client.onThreadEventBatch((events) => {
      const matching: ThreadEventParams[] = [];
      for (let i = 0; i < events.length; i += 1) {
        if (events[i].thread_id === threadId) matching.push(events[i]);
      }
      if (matching.length === 0) return;

      streamStore.enqueueEvents(matching);
      for (const evt of matching) {
        if (evt.event === 'item.delta') continue;
        const p = evt.payload as Record<string, unknown>;
        if (evt.event === 'item.completed' || evt.event === 'item.started') {
          const rawItem = (p.item as Record<string, unknown> | undefined) ?? p;
          if (rawItem.kind === 'telemetry' && rawItem.telemetry) {
            setTelemetry(rawItem.telemetry as Telemetry);
          }
        } else if (evt.event === 'thread.renamed' && typeof p.title === 'string') {
          const nextTitle = p.title;
          setThread((prev) => (prev ? { ...prev, title: nextTitle } : prev));
        } else if (evt.event === 'thread.configured') {
          const settings = p.settings as Record<string, unknown> | undefined;
          if (settings) {
            const hasPm = typeof settings.plan_mode === 'boolean';
            const hasGm = typeof settings.goal_mode === 'boolean';
            if (hasPm || hasGm) {
              setThread((prev) => {
                if (!prev || prev.thread_id !== threadId) return prev;
                const nextPm = hasPm ? (settings.plan_mode as boolean) : Boolean(prev.plan_mode);
                const nextGm = hasGm ? (settings.goal_mode as boolean) : Boolean(prev.goal_mode);
                setAgentMode(flagsToAgentMode(nextPm, nextGm));
                return { ...prev, plan_mode: nextPm, goal_mode: nextGm };
              });
            }
            if (typeof settings.llm_auto_approve === 'boolean') {
              const la = settings.llm_auto_approve;
              setLlmAutoApprove(la);
              setThread((prev) =>
                prev && prev.thread_id === threadId ? { ...prev, llm_auto_approve: la } : prev,
              );
            }
            const hasProvider = typeof settings.provider === 'string';
            const hasModel = typeof settings.model === 'string';
            if (hasProvider || hasModel) {
              setThread((prev) => {
                if (!prev || prev.thread_id !== threadId) return prev;
                return {
                  ...prev,
                  ...(hasProvider ? { provider: settings.provider as string } : {}),
                  ...(hasModel ? { model: settings.model as string } : {}),
                };
              });
            }
            const hasSandbox = typeof settings.sandbox_policy === 'string';
            const hasApproval = typeof settings.approval_policy === 'string';
            if (hasSandbox || hasApproval) {
              setThread((prev) => {
                if (!prev || prev.thread_id !== threadId) return prev;
                const nextSandbox = hasSandbox
                  ? (settings.sandbox_policy as Thread['sandbox_policy'])
                  : prev.sandbox_policy;
                const nextApproval = hasApproval
                  ? (settings.approval_policy as Thread['approval_policy'])
                  : prev.approval_policy;
                setTier(policiesToTier(nextSandbox, nextApproval));
                return { ...prev, sandbox_policy: nextSandbox, approval_policy: nextApproval };
              });
            }
            if (typeof settings.reasoning_effort === 'string' || settings.reasoning_effort === null) {
              const rawEff = settings.reasoning_effort as Effort | 'default' | '' | null;
              const nextEffState: Effort | 'default' = !rawEff || rawEff === 'default' ? 'default' : rawEff;
              const nextThreadEff: Effort | null = !rawEff || rawEff === 'default' ? null : rawEff;
              setReasoningEffort(nextEffState);
              setThread((prev) =>
                prev && prev.thread_id === threadId ? { ...prev, reasoning_effort: nextThreadEff } : prev,
              );
            }
          }
        } else if (evt.event === 'plan.mode_changed' && typeof p.plan_mode === 'boolean') {
          const pm = p.plan_mode;
          if (pm) {
            setAgentMode('plan');
            setThread((prev) => (prev ? { ...prev, plan_mode: true, goal_mode: false } : prev));
          } else {
            setAgentMode((cur) => (cur === 'plan' ? 'normal' : cur));
            setThread((prev) => (prev ? { ...prev, plan_mode: false } : prev));
          }
        } else if (
          evt.event === 'turn.completed' ||
          evt.event === 'turn.cancelled' ||
          evt.event === 'turn.failed' ||
          evt.event === 'error'
        ) {
          onDiffRefreshNeeded();
          onTasksRefreshNeeded();
          void refreshRecentThreads();
        } else if (evt.event === 'turn.started') {
          void refreshRecentThreads();
        }
      }
    });
    return unsub;
  }, [
    client,
    onDiffRefreshNeeded,
    onTasksRefreshNeeded,
    refreshRecentThreads,
    streamStore,
    threadId,
  ]);

  const firstApproval = useMemo(
    () => Object.values(shell.pendingApprovals)[0] ?? null,
    [shell.pendingApprovals],
  );

  useEffect(() => {
    onPendingApprovalChange(firstApproval);
  }, [firstApproval, onPendingApprovalChange]);

  useEffect(() => {
    return () => {
      onPendingApprovalChangeRef.current?.(null);
    };
  }, [threadId]);

  const localCommands: LocalCommandContext = useMemo(
    () => ({
      openHelp: () =>
        setBanner(
          'Desktop slash menu: /compact /btw /review /init /memory /plan /goal /reload /export (plus plugin commands).',
        ),
    }),
    [],
  );

  const handleCommandResult = useCallback(
    (text: string, res?: CommandExecuteResult, command?: string) => {
      if (text.includes('\n') || text.length > 140) {
        const cmdName = command ?? 'command';
        streamStore.setState((prev) => ({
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
        return;
      }
      toast(text, { tone: 'info' });
    },
    [streamStore, toast],
  );

  const runSlashCommand = useCallback(
    async (rawInput: string) => {
      const parsed = resolveSlashCommand(rawInput, allCommands);
      if (parsed?.name === 'btw') {
        openInspectorTab('btw', parsed.args.trim() || undefined, undefined, Boolean(parsed.args.trim()));
        return;
      }
      await executeSlashCommand({
        rawInput,
        catalog: allCommands,
        client,
        threadId,
        workspaceRoot: thread?.workspace_root ?? null,
        local: localCommands,
        onResult: handleCommandResult,
        onPrompt: async (expandedPrompt, meta) => {
          if (meta?.planMode !== undefined || meta?.goalMode !== undefined) {
            setAgentMode(flagsToAgentMode(meta.planMode, meta.goalMode));
          }
          await client.call('turn.start', {
            thread_id: threadId,
            prompt: expandedPrompt,
            ...(meta?.displayPrompt ? { display_prompt: meta.displayPrompt } : {}),
            ...(meta?.planMode !== undefined ? { plan_mode: meta.planMode } : {}),
            ...(meta?.goalMode !== undefined ? { goal_mode: meta.goalMode } : {}),
          });
        },
        onSwitchThread: async (nextTid) => {
          await refreshRecentThreads();
          onSelectThread(nextTid);
        },
        onUiAction: (action, res) => {
          if (action.type === 'open_inspector') openInspectorTab(action.tab);
          else if (action.type === 'open_telemetry') {
            if (res.telemetry) setTelemetry(res.telemetry);
            setTelemetryOpen(true);
          }
        },
        onAfterExecute: (cmd, res) => {
          if (res.plan_mode !== undefined || res.goal_mode !== undefined) {
            setAgentMode(flagsToAgentMode(res.plan_mode, res.goal_mode));
          }
          if (cmd === 'reload' || cmd === 'reload-plugins') {
            onServerReloadNeeded();
            void refreshExtensions();
          }
        },
        requiresThreadMessage: t('composer.slashNeedsThread'),
        formatApplyHint: (hint) => t('stream.reloadApplyHint', { hint }),
      });
    },
    [
      allCommands,
      client,
      handleCommandResult,
      localCommands,
      onSelectThread,
      onServerReloadNeeded,
      openInspectorTab,
      refreshExtensions,
      refreshRecentThreads,
      t,
      thread?.workspace_root,
      threadId,
    ],
  );

  const sendTurn = useCallback(
    async (raw?: string, attachments?: TurnAttachment[]) => {
      const text = (raw ?? prompt).trim();
      const hasAtts = Boolean(attachments && attachments.length > 0);
      if (!text && !hasAtts) return;
      if (text.startsWith('/')) {
        setPrompt('');
        await runSlashCommand(text);
        return;
      }
      if (running) return;
      const flightId = claimPendingFlight();
      const clientKey = nextOptimisticClientKey();
      setPrompt('');
      setComposerError(null);
      streamStore.setState((prev) =>
        appendOptimisticPrompt(prev, {
          clientKey,
          text,
          attachments: hasAtts ? attachments : undefined,
          flightId: flightId ?? undefined,
        }),
      );
      try {
        await client.call('turn.start', {
          thread_id: threadId,
          prompt: text,
          ...(hasAtts ? { attachments } : {}),
        });
      } catch (e) {
        cancelMessageFlight(flightId);
        streamStore.setState((prev) => rollbackOptimisticPrompt(prev, clientKey));
        setPrompt(text);
        setComposerError(`turn.start failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, prompt, runSlashCommand, running, streamStore, threadId],
  );

  const cancelTurn = useCallback(async () => {
    try {
      await client.call('turn.cancel', { thread_id: threadId });
    } catch (e) {
      setComposerError(`turn.cancel failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [client, threadId]);

  const changeTier = useCallback(
    async (next: SecurityTier) => {
      const prevTier = tier;
      setTier(next);
      try {
        const updated = await client.call('thread.configure', {
          thread_id: threadId,
          ...tierToPolicies(next),
        });
        setThread((prev) =>
          prev && prev.thread_id === threadId
            ? {
                ...prev,
                sandbox_policy: updated.sandbox_policy ?? prev.sandbox_policy,
                approval_policy: updated.approval_policy ?? prev.approval_policy,
              }
            : prev,
        );
      } catch (e) {
        setTier(prevTier);
        setComposerError(`Security tier unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, threadId, tier],
  );

  const selectModel = useCallback(
    async (provName: string | undefined, modelName: string) => {
      try {
        const updated = await client.call('thread.configure', {
          thread_id: threadId,
          provider: provName,
          model: modelName,
        });
        setThread((prev) =>
          prev && prev.thread_id === threadId
            ? {
                ...prev,
                provider: updated.provider ?? provName,
                model: updated.model ?? modelName,
              }
            : prev,
        );
      } catch (e) {
        setComposerError(`Model switch failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, threadId],
  );

  const selectReasoningEffort = useCallback(
    async (next: Effort | 'default') => {
      const prevEff = reasoningEffort;
      setReasoningEffort(next);
      try {
        const updated = await client.call('thread.configure', {
          thread_id: threadId,
          reasoning_effort: next,
        });
        setThread((prev) =>
          prev && prev.thread_id === threadId
            ? {
                ...prev,
                reasoning_effort: updated.reasoning_effort ?? (next === 'default' ? null : next),
              }
            : prev,
        );
      } catch (e) {
        setReasoningEffort(prevEff);
        setComposerError(`Reasoning effort unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, reasoningEffort, threadId],
  );

  const selectAgentMode = useCallback(
    async (next: AgentMode) => {
      const previous = agentMode;
      setAgentMode(next);
      const flags = agentModeToFlags(next);
      try {
        const updated = await client.call('thread.configure', {
          thread_id: threadId,
          ...flags,
        });
        const resolved = flagsToAgentMode(
          updated.plan_mode ?? flags.plan_mode,
          updated.goal_mode ?? flags.goal_mode,
        );
        setAgentMode(resolved);
        setThread((prev) =>
          prev && prev.thread_id === threadId
            ? {
                ...prev,
                plan_mode: Boolean(updated.plan_mode ?? flags.plan_mode),
                goal_mode: Boolean(updated.goal_mode ?? flags.goal_mode),
              }
            : prev,
        );
      } catch (e) {
        setAgentMode(previous);
        setComposerError(`Mode unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [agentMode, client, threadId],
  );

  const toggleLlmAutoApprove = useCallback(
    async (next: boolean) => {
      const previous = llmAutoApprove;
      setLlmAutoApprove(next);
      try {
        const updated = await client.call('thread.configure', {
          thread_id: threadId,
          llm_auto_approve: next,
        });
        const resolved = Boolean(updated.llm_auto_approve ?? next);
        setLlmAutoApprove(resolved);
        setThread((prev) =>
          prev && prev.thread_id === threadId ? { ...prev, llm_auto_approve: resolved } : prev,
        );
      } catch (e) {
        setLlmAutoApprove(previous);
        setComposerError(`AI auto-approval unchanged: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [client, llmAutoApprove, threadId],
  );

  const onPin = useCallback(
    async (segmentId: string, pinned: boolean) => {
      await client.call('context.pin', { thread_id: threadId, segment_id: segmentId, pinned });
    },
    [client, threadId],
  );

  const onRenameTitle = useCallback(
    async (nextTitle: string) => {
      await client.call('thread.rename', { thread_id: threadId, title: nextTitle });
      setThread((prev) => (prev ? { ...prev, title: nextTitle } : prev));
      void refreshRecentThreads();
    },
    [client, refreshRecentThreads, threadId],
  );

  const onFork = useCallback(
    async (mode: 'current' | 'worktree', fromTurnId?: string) => {
      const res = await client.call('thread.fork', {
        thread_id: threadId,
        from_turn_id: fromTurnId || undefined,
        worktree: mode === 'worktree' || undefined,
      });
      await refreshRecentThreads();
      if (res?.thread_id) onSelectThread(res.thread_id);
    },
    [client, onSelectThread, refreshRecentThreads, threadId],
  );

  const quoteIntoPrompt = useCallback((quotedText: string) => {
    const clean = quotedText.trim();
    if (!clean) return;
    setPendingQuote((prev) => ({ nonce: (prev?.nonce ?? 0) + 1, text: clean }));
    setComposerFocusSeq((n) => n + 1);
  }, []);

  const dismissCommandOutput = useCallback(
    (id: string) => {
      streamStore.setState((prev) => ({
        ...prev,
        rows: prev.rows.filter((r) => !(r.type === 'command_output' && r.id === id)),
      }));
    },
    [streamStore],
  );

  return {
    streamStore,
    shell,
    thread,
    telemetry,
    telemetryOpen,
    setTelemetryOpen,
    prompt,
    setPrompt,
    composerError,
    setComposerError,
    banner,
    setBanner,
    tier,
    env,
    setEnv,
    reasoningEffort,
    agentMode,
    llmAutoApprove,
    pendingQuote,
    composerFocusSeq,
    running,
    sendTurn,
    cancelTurn,
    changeTier,
    selectModel,
    selectReasoningEffort,
    selectAgentMode,
    toggleLlmAutoApprove,
    onPin,
    onRenameTitle,
    onFork,
    quoteIntoPrompt,
    runSlashCommand,
    dismissCommandOutput,
  };
}
