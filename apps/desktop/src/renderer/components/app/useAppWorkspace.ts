/**
 * Workspace, thread-attach/creation, and navigation history hook for `App.tsx`.
 *
 * Composes `useOpenThread` and `useWorkspaceProjects`.
 */
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { ConnectOptions, TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  Effort,
  ProjectSummary,
  SubagentRunRecord,
  Telemetry,
  Thread,
  TurnAttachment,
} from '../../../rpc/protocol';
import {
  initialState,
  rollbackOptimisticPrompt,
  type OptimisticPromptInput,
  type StreamState,
} from '../../state/stream';
import { agentModeToFlags, tierToPolicies, type AgentMode, type ExecEnv, type SecurityTier } from '../Composer';
import type { NavView } from '../LeftRail';
import type { SettingsCategory, SettingsScope } from '../settings/model';
import { cancelMessageFlight, claimPendingFlight, nextOptimisticClientKey, useFeedback } from '../ui';
import {
  addRecentWorkspace,
  deriveThreadTitle,
  normalizeWorkspaceKey,
  persistHiddenWorkspaces,
} from './storage';
import { useOpenThread } from './useOpenThread';
import { useWorkspaceProjects } from './useWorkspaceProjects';

export interface UseAppWorkspaceParams {
  client: TobiRpcClient;
  activeThreadIdRef: MutableRefObject<string | null>;
  openThreadRef: MutableRefObject<(threadId: string, sinceSeq?: number | null, recordHistory?: boolean) => Promise<void>>;
  transportStatus: TransportStatus;
  ensureConnected: (options?: ConnectOptions) => Promise<boolean>;
  managedProjects: ProjectSummary[];
  activeProjectId: string | null;
  setActiveProjectId: Dispatch<SetStateAction<string | null>>;
  activeWorkspaceRoot: string;
  setActiveWorkspaceRoot: Dispatch<SetStateAction<string>>;
  tier: SecurityTier;
  setTier: Dispatch<SetStateAction<SecurityTier>>;
  llmAutoApprove: boolean;
  setLlmAutoApprove: Dispatch<SetStateAction<boolean>>;
  selectedProvider: string | undefined;
  selectedModel: string | undefined;
  reasoningEffort: Effort | 'default';
  setReasoningEffort: Dispatch<SetStateAction<Effort | 'default'>>;
  agentMode: AgentMode;
  setAgentMode: Dispatch<SetStateAction<AgentMode>>;
  selectedSandboxBackend: string | undefined;
  navHistory: { items: (string | null)[]; index: number };
  setNavHistory: Dispatch<SetStateAction<{ items: (string | null)[]; index: number }>>;
  remoteEndpoint: string;
  remoteToken: string;
  setOpening: Dispatch<SetStateAction<boolean>>;
  setBanner: Dispatch<SetStateAction<string | null>>;
  setRunningBackgroundCount: Dispatch<SetStateAction<number>>;
  setRunningSubagents: Dispatch<SetStateAction<SubagentRunRecord[]>>;
  setTelemetry: Dispatch<SetStateAction<Telemetry | null>>;
  setStream: Dispatch<SetStateAction<StreamState>>;
  setThread: Dispatch<SetStateAction<Thread | null>>;
  setUnreadThreads: Dispatch<SetStateAction<string[]>>;
  setRecentWorkspaces: Dispatch<SetStateAction<string[]>>;
  setHiddenWorkspaces: Dispatch<SetStateAction<string[]>>;
  setView: Dispatch<SetStateAction<NavView>>;
  setDiffRefresh: Dispatch<SetStateAction<number>>;
  setTasksRefreshToken: Dispatch<SetStateAction<number>>;
  setNewConvFocusSeq: Dispatch<SetStateAction<number>>;
  setSettingsProjectKey: Dispatch<SetStateAction<string | null>>;
  setSettingsScope: Dispatch<SetStateAction<SettingsScope>>;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  setRemoteBusy: Dispatch<SetStateAction<boolean>>;
  setRemoteError: Dispatch<SetStateAction<string | null>>;
  setRemoteModalOpen: Dispatch<SetStateAction<boolean>>;
  setEnv: Dispatch<SetStateAction<ExecEnv>>;
  refreshRecentThreads: () => Promise<void>;
  refreshProjects: () => Promise<void>;
  isThreadOpenInSplit?: (tid: string) => boolean;
  onNavigateViewTarget?: (target: string) => boolean;
}

/** Manage thread opening/creation, history navigation, and workspace actions. */
export function useAppWorkspace(params: UseAppWorkspaceParams) {
  const {
    client,
    activeThreadIdRef,
    openThreadRef,
    transportStatus,
    ensureConnected,
    managedProjects,
    activeProjectId,
    setActiveProjectId,
    activeWorkspaceRoot,
    setActiveWorkspaceRoot,
    tier,
    setTier,
    llmAutoApprove,
    setLlmAutoApprove,
    selectedProvider,
    selectedModel,
    reasoningEffort,
    setReasoningEffort,
    agentMode,
    setAgentMode,
    selectedSandboxBackend,
    navHistory,
    setNavHistory,
    remoteEndpoint,
    remoteToken,
    setOpening,
    setBanner,
    setRunningBackgroundCount,
    setRunningSubagents,
    setTelemetry,
    setStream,
    setThread,
    setUnreadThreads,
    setRecentWorkspaces,
    setHiddenWorkspaces,
    setView,
    setDiffRefresh,
    setTasksRefreshToken,
    setNewConvFocusSeq,
    setSettingsProjectKey,
    setSettingsScope,
    setSettingsInitialCategory,
    setRemoteBusy,
    setRemoteError,
    setRemoteModalOpen,
    setEnv,
    refreshRecentThreads,
    refreshProjects,
    isThreadOpenInSplit,
    onNavigateViewTarget,
  } = params;

  const { toast, notify } = useFeedback();

  const pushHistory = useCallback(
    (target: string | null) => {
      setNavHistory((prev) => {
        if (prev.items[prev.index] === target) return prev;
        const sliced = prev.items.slice(0, prev.index + 1);
        return { items: [...sliced, target], index: sliced.length };
      });
    },
    [setNavHistory],
  );

  const detachCurrentThread = useCallback(async () => {
    const prevId = activeThreadIdRef.current;
    if (!prevId || isThreadOpenInSplit?.(prevId)) return;
    try {
      await client.call('thread.detach', { thread_id: prevId });
    } catch {
      /* ignore detach failures */
    }
  }, [activeThreadIdRef, client, isThreadOpenInSplit]);

  const refreshBackgroundCount = useCallback(
    async (tid?: string | null) => {
      const targetId = tid ?? activeThreadIdRef.current;
      try {
        const [tRes, sRes] = await Promise.all([
          targetId
            ? client.call('task.list', { thread_id: targetId, include_finished: false })
            : Promise.resolve({ tasks: [] }),
          client.call('subagent.list', { include_finished: false }),
        ]);
        const tCount = Array.isArray(tRes.tasks) ? tRes.tasks.length : 0;
        const allRuns = Array.isArray(sRes.runs) ? (sRes.runs as SubagentRunRecord[]) : [];
        const activeRuns = allRuns.filter((r) => !r.status || r.status === 'running');
        setRunningSubagents(activeRuns);
        const threadSubCount = targetId ? activeRuns.filter((r) => r.thread_id === targetId).length : 0;
        setRunningBackgroundCount(targetId ? tCount + threadSubCount : 0);
      } catch {
        /* ignore background count refresh errors */
      }
    },
    [activeThreadIdRef, client, setRunningBackgroundCount, setRunningSubagents],
  );

  const openThread = useOpenThread({
    client,
    activeThreadIdRef,
    detachCurrentThread,
    refreshBackgroundCount,
    pushHistory,
    setTelemetry,
    setStream,
    setThread,
    setTier,
    setLlmAutoApprove,
    setReasoningEffort,
    setAgentMode,
    setUnreadThreads,
    setRecentWorkspaces,
    setActiveWorkspaceRoot,
    setView,
    setDiffRefresh,
    setTasksRefreshToken,
  });
  openThreadRef.current = openThread;

  const openWorkspace = useCallback(
    async (
      workspaceRoot: string,
      initialPrompt?: string,
      projectIdOverride?: string | null,
      initialAttachments?: TurnAttachment[],
      opts?: {
        displayPrompt?: string;
        planMode?: boolean;
        goalMode?: boolean;
        sandboxConfig?: Record<string, unknown>;
      },
    ) => {
      const flightId = claimPendingFlight();
      const target = workspaceRoot.trim();
      if (!target) {
        cancelMessageFlight(flightId);
        toast('Please choose a workspace folder.', { tone: 'info' });
        return;
      }
      setOpening(true);
      setBanner(null);
      let optimisticClientKey: string | null = null;
      let turnStartedAttempted = false;
      try {
        const ok = transportStatus.connected || (await ensureConnected());
        if (!ok) {
          cancelMessageFlight(flightId);
          return;
        }
        const normTarget = normalizeWorkspaceKey(target);
        setHiddenWorkspaces((prev) => {
          if (!prev.includes(normTarget)) return prev;
          const next = prev.filter((k) => k !== normTarget);
          persistHiddenWorkspaces(next);
          return next;
        });
        const targetProjId = projectIdOverride !== undefined ? projectIdOverride : activeProjectId;
        const matchedProj =
          (targetProjId ? managedProjects.find((p) => p.project_id === targetProjId) : undefined) ??
          managedProjects.find((p) => p.folders.some((f) => normalizeWorkspaceKey(f.path) === normTarget));
        const additionalRoots = matchedProj
          ? matchedProj.folders.map((f) => f.path).filter((p) => normalizeWorkspaceKey(p) !== normTarget)
          : [];
        const policies = tierToPolicies(tier);
        const modeFlags = agentModeToFlags(agentMode);
        const created = await client.call('thread.create', {
          workspace_root: target,
          project_id: matchedProj?.project_id,
          additional_roots: additionalRoots.length > 0 ? additionalRoots : undefined,
          // Leave title unset when an initial prompt will immediately trigger turn.start so the
          // backend sets the placeholder and runs background LLM auto-title generation.
          title: initialPrompt ? undefined : deriveThreadTitle(target, opts?.displayPrompt),
          provider: selectedProvider,
          model: selectedModel,
          sandbox_backend: selectedSandboxBackend,
          ...(opts?.sandboxConfig && Object.keys(opts.sandboxConfig).length > 0
            ? { sandbox_config: opts.sandboxConfig }
            : {}),
          plan_mode: opts?.planMode ?? modeFlags.plan_mode,
          goal_mode: opts?.goalMode ?? modeFlags.goal_mode,
          llm_auto_approve: llmAutoApprove,
          ...policies,
        });
        setRecentWorkspaces((prev) => addRecentWorkspace(prev, target));
        setActiveWorkspaceRoot(target);
        if (matchedProj) setActiveProjectId(matchedProj.project_id);
        if (reasoningEffort !== 'default') {
          await client
            .call('thread.configure', { thread_id: created.thread_id, reasoning_effort: reasoningEffort })
            .catch(() => undefined);
        }
        const hasInitial = Boolean(
          (initialPrompt && initialPrompt.trim()) ||
            (initialAttachments && initialAttachments.length > 0),
        );
        const optimisticPrompt: OptimisticPromptInput | undefined = hasInitial
          ? (() => {
              optimisticClientKey = nextOptimisticClientKey();
              return {
                clientKey: optimisticClientKey,
                text: opts?.displayPrompt ?? initialPrompt ?? '',
                attachments: initialAttachments,
                flightId: flightId ?? undefined,
              };
            })()
          : undefined;
        await openThread(created.thread_id, undefined, true, optimisticPrompt);
        void refreshRecentThreads();
        if (hasInitial) {
          turnStartedAttempted = true;
          try {
            await client.call('turn.start', {
              thread_id: created.thread_id,
              prompt: initialPrompt ?? '',
              ...(opts?.displayPrompt ? { display_prompt: opts.displayPrompt } : {}),
              ...(opts?.planMode !== undefined ? { plan_mode: opts.planMode } : {}),
              ...(opts?.goalMode !== undefined ? { goal_mode: opts.goalMode } : {}),
              ...(initialAttachments && initialAttachments.length > 0 ? { attachments: initialAttachments } : {}),
            });
          } catch (err) {
            if (optimisticClientKey) {
              const keyToRollback = optimisticClientKey;
              setStream((prev) => rollbackOptimisticPrompt(prev, keyToRollback));
            }
            cancelMessageFlight(flightId);
            throw err;
          }
        } else {
          cancelMessageFlight(flightId);
        }
      } catch (e) {
        if (!turnStartedAttempted) {
          cancelMessageFlight(flightId);
        }
        const msg = e instanceof Error ? e.message : String(e);
        notify({
          id: `thread-create:${target}`,
          title: 'Failed to create conversation',
          body: msg,
          tone: 'error',
          status: 'error',
          actions: [
            {
              label: 'Retry',
              primary: true,
              onClick: () =>
                void openWorkspace(workspaceRoot, initialPrompt, projectIdOverride, initialAttachments),
            },
          ],
        });
      } finally {
        setOpening(false);
      }
    },
    [
      activeProjectId,
      client,
      ensureConnected,
      llmAutoApprove,
      managedProjects,
      notify,
      openThread,
      agentMode,
      reasoningEffort,
      refreshRecentThreads,
      selectedModel,
      selectedProvider,
      selectedSandboxBackend,
      setActiveProjectId,
      setActiveWorkspaceRoot,
      setBanner,
      setHiddenWorkspaces,
      setOpening,
      setRecentWorkspaces,
      setStream,
      tier,
      toast,
      transportStatus.connected,
    ],
  );

  const resumeThread = useCallback(
    async (threadId: string, recordHistory = true) => {
      setOpening(true);
      setBanner(null);
      try {
        const ok = transportStatus.connected || (await ensureConnected());
        if (!ok) return;
        await openThread(threadId, 0, recordHistory);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        notify({
          id: `thread-attach:${threadId}`,
          title: 'Failed to open conversation',
          body: msg,
          tone: 'error',
          status: 'error',
          actions: [{ label: 'Retry', primary: true, onClick: () => void resumeThread(threadId, recordHistory) }],
        });
      } finally {
        setOpening(false);
      }
    },
    [ensureConnected, notify, openThread, setBanner, setOpening, transportStatus.connected],
  );

  const goNewConversation = useCallback(
    (recordHistory = true, targetWorkspaceRoot?: string, projectId?: string) => {
      void detachCurrentThread();
      setView('conversation');
      setThread(null);
      setStream(initialState());
      setTelemetry(null);
      if (projectId !== undefined) {
        setActiveProjectId(projectId || null);
      } else if (targetWorkspaceRoot) {
        const norm = normalizeWorkspaceKey(targetWorkspaceRoot);
        const matched = managedProjects.find((p) =>
          p.folders.some((f) => normalizeWorkspaceKey(f.path) === norm),
        );
        setActiveProjectId(matched?.project_id ?? null);
      }
      if (targetWorkspaceRoot) {
        const norm = normalizeWorkspaceKey(targetWorkspaceRoot);
        setHiddenWorkspaces((prev) => {
          if (!prev.includes(norm)) return prev;
          const next = prev.filter((k) => k !== norm);
          persistHiddenWorkspaces(next);
          return next;
        });
        setRecentWorkspaces((prev) => addRecentWorkspace(prev, targetWorkspaceRoot));
        setActiveWorkspaceRoot(targetWorkspaceRoot);
      }
      setNewConvFocusSeq((n) => n + 1);
      if (recordHistory) pushHistory(null);
    },
    [
      detachCurrentThread,
      managedProjects,
      pushHistory,
      setActiveProjectId,
      setActiveWorkspaceRoot,
      setHiddenWorkspaces,
      setNewConvFocusSeq,
      setRecentWorkspaces,
      setStream,
      setTelemetry,
      setThread,
      setView,
    ],
  );

  const navigateToHistoryTarget = useCallback(
    (target: string | null) => {
      if (target === null) {
        goNewConversation(false);
        return;
      }
      if (onNavigateViewTarget && onNavigateViewTarget(target)) {
        return;
      }
      void resumeThread(target, false);
    },
    [goNewConversation, onNavigateViewTarget, resumeThread],
  );

  const goBack = useCallback(() => {
    if (navHistory.index <= 0) return;
    const nextIdx = navHistory.index - 1;
    const target = navHistory.items[nextIdx];
    setNavHistory((prev) => ({ ...prev, index: nextIdx }));
    navigateToHistoryTarget(target);
  }, [navHistory, navigateToHistoryTarget, setNavHistory]);

  const goForward = useCallback(() => {
    if (navHistory.index >= navHistory.items.length - 1) return;
    const nextIdx = navHistory.index + 1;
    const target = navHistory.items[nextIdx];
    setNavHistory((prev) => ({ ...prev, index: nextIdx }));
    navigateToHistoryTarget(target);
  }, [navHistory, navigateToHistoryTarget, setNavHistory]);

  const projectActions = useWorkspaceProjects({
    client,
    ensureConnected,
    managedProjects,
    activeProjectId,
    setActiveProjectId,
    activeWorkspaceRoot,
    setActiveWorkspaceRoot,
    remoteEndpoint,
    remoteToken,
    setRecentWorkspaces,
    setHiddenWorkspaces,
    setView,
    setSettingsProjectKey,
    setSettingsScope,
    setSettingsInitialCategory,
    setRemoteBusy,
    setRemoteError,
    setRemoteModalOpen,
    setEnv,
    refreshRecentThreads,
    refreshProjects,
    goNewConversation,
  });

  return {
    refreshBackgroundCount,
    openThread,
    openWorkspace,
    resumeThread,
    goNewConversation,
    goBack,
    goForward,
    ...projectActions,
  };
}
