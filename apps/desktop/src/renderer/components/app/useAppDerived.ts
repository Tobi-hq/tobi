/**
 * Derived workspace, thread-list, activity, and diagnostics helpers for `App.tsx`.
 *
 * Consumes low-frequency `StreamShellState` (never high-frequency `rows`) so
 * `App` and sibling shell panes never recompute derived views during token
 * streaming.
 */
import { useCallback, useMemo, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  ActivityEvent,
  PendingApproval,
  ProjectSummary,
  Telemetry,
  Thread,
  ThreadSummary,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { APP_VERSION } from '../../appVersion';
import type { StreamShellState } from '../../state/stream';
import { folderName, parentHint, type NavView } from '../LeftRail';
import type { WorkspaceOption } from '../NewConversationView';
import { useFeedback } from '../ui';
import { normalizeWorkspaceKey } from './storage';

export interface UseAppDerivedParams {
  client: TobiRpcClient;
  shell: StreamShellState;
  pending: PendingApproval[];
  running: boolean;
  telemetry: Telemetry | null;
  hiddenWorkspaces: string[];
  archivedThreads: string[];
  deletedThreads: string[];
  recentWorkspaces: string[];
  recentThreads: ThreadSummary[];
  managedProjects: ProjectSummary[];
  activeProjectId: string | null;
  activeWorkspaceRoot: string;
  resolvedWorkspaceRootRef: MutableRefObject<string>;
  thread: Thread | null;
  view: NavView;
  transportStatus: TransportStatus;
  resumeThread: (threadId: string, recordHistory?: boolean) => Promise<void>;
  setView: Dispatch<SetStateAction<NavView>>;
  setThreadComposerFocusSeq: Dispatch<SetStateAction<number>>;
  setNewConvFocusSeq: Dispatch<SetStateAction<number>>;
  setBanner: Dispatch<SetStateAction<string | null>>;
}

/** Derive filtered workspaces, threads, companion `ActivityEvent`, and navigation helpers. */
export function useAppDerived({
  client,
  shell,
  pending,
  running,
  telemetry,
  hiddenWorkspaces,
  archivedThreads,
  deletedThreads,
  recentWorkspaces,
  recentThreads,
  managedProjects,
  activeProjectId,
  activeWorkspaceRoot,
  resolvedWorkspaceRootRef,
  thread,
  view,
  transportStatus,
  resumeThread,
  setView,
  setThreadComposerFocusSeq,
  setNewConvFocusSeq,
}: UseAppDerivedParams) {
  const { t } = useI18n();
  const { toast, notify } = useFeedback();

  const activity = useMemo<ActivityEvent>(() => {
    const kvHit = telemetry?.kv_hit_rate ?? null;
    const ttlExpired = Boolean(telemetry?.cache_ttl?.ttl_expired);
    if (pending.length > 0) {
      return { agent_state: 'awaiting_approval', tool_kind: null, kv_hit_rate: kvHit, ttl_expired: ttlExpired };
    }
    if (shell.activeTurn?.status === 'failed') {
      return { agent_state: 'error', tool_kind: null, kv_hit_rate: kvHit, ttl_expired: ttlExpired };
    }
    const agent_state: ActivityEvent['agent_state'] = shell.activeToolKind
      ? 'running_tool'
      : running
        ? 'thinking'
        : shell.activeTurn?.status === 'completed'
          ? 'completed'
          : 'idle';
    return {
      agent_state,
      tool_kind: shell.activeToolKind,
      kv_hit_rate: kvHit,
      ttl_expired: ttlExpired,
    };
  }, [
    pending.length,
    running,
    shell.activeToolKind,
    shell.activeTurn?.status,
    telemetry?.cache_ttl?.ttl_expired,
    telemetry?.kv_hit_rate,
  ]);

  const hiddenWorkspaceSet = useMemo(() => new Set(hiddenWorkspaces), [hiddenWorkspaces]);
  const archivedThreadSet = useMemo(() => new Set(archivedThreads), [archivedThreads]);
  const deletedThreadSet = useMemo(() => new Set(deletedThreads), [deletedThreads]);

  const visibleWorkspaces = useMemo(
    () => recentWorkspaces.filter((w) => !hiddenWorkspaceSet.has(normalizeWorkspaceKey(w))),
    [hiddenWorkspaceSet, recentWorkspaces],
  );

  const visibleThreads = useMemo(
    () =>
      recentThreads.filter(
        (th) =>
          !hiddenWorkspaceSet.has(normalizeWorkspaceKey(th.workspace_root)) &&
          !archivedThreadSet.has(th.thread_id) &&
          !deletedThreadSet.has(th.thread_id),
      ),
    [archivedThreadSet, deletedThreadSet, hiddenWorkspaceSet, recentThreads],
  );

  const archivedThreadItems = useMemo(
    () =>
      recentThreads.filter(
        (th) => archivedThreadSet.has(th.thread_id) && !deletedThreadSet.has(th.thread_id),
      ),
    [archivedThreadSet, deletedThreadSet, recentThreads],
  );

  const workspaceOptions = useMemo<WorkspaceOption[]>(() => {
    const coveredByProject = new Set<string>();
    const options: WorkspaceOption[] = [];

    for (const mp of managedProjects) {
      const primary = mp.primary_root || mp.folders[0]?.path || '';
      if (!primary) continue;
      for (const f of mp.folders) {
        coveredByProject.add(normalizeWorkspaceKey(f.path));
      }
      options.push({
        root: primary,
        name: mp.name || folderName(primary),
        subtitle: mp.folders.length > 1 ? parentHint(primary) || undefined : undefined,
        projectId: mp.project_id,
        folderCount: mp.folders.length,
      });
    }

    const legacyList: string[] = [];
    for (const ws of visibleWorkspaces) {
      const k = normalizeWorkspaceKey(ws);
      if (!coveredByProject.has(k)) {
        coveredByProject.add(k);
        legacyList.push(ws);
      }
    }
    for (const th of visibleThreads) {
      if (th.project_id && managedProjects.some((p) => p.project_id === th.project_id)) continue;
      const k = normalizeWorkspaceKey(th.workspace_root);
      if (th.workspace_root && !coveredByProject.has(k)) {
        coveredByProject.add(k);
        legacyList.push(th.workspace_root);
      }
    }

    const counts = new Map<string, number>();
    for (const opt of options) {
      const name = opt.name.toLowerCase();
      counts.set(name, (counts.get(name) ?? 0) + 1);
    }
    for (const root of legacyList) {
      const name = folderName(root).toLowerCase();
      counts.set(name, (counts.get(name) ?? 0) + 1);
    }

    for (const opt of options) {
      if ((counts.get(opt.name.toLowerCase()) ?? 0) > 1) {
        opt.subtitle = parentHint(opt.root) || opt.root;
      }
    }
    for (const root of legacyList) {
      const name = folderName(root);
      const dup = (counts.get(name.toLowerCase()) ?? 0) > 1;
      options.push({ root, name, subtitle: dup ? parentHint(root) || root : undefined });
    }
    return options;
  }, [managedProjects, visibleThreads, visibleWorkspaces]);

  const projects = useMemo(
    () => Array.from(new Set(workspaceOptions.map((w) => w.name))),
    [workspaceOptions],
  );

  const activeManagedProject = useMemo(
    () => (activeProjectId ? managedProjects.find((p) => p.project_id === activeProjectId) ?? null : null),
    [activeProjectId, managedProjects],
  );

  const resolvedWorkspaceRoot =
    activeManagedProject?.primary_root || activeWorkspaceRoot || workspaceOptions[0]?.root || '';
  resolvedWorkspaceRootRef.current = resolvedWorkspaceRoot;

  const threadMeta = useMemo(() => {
    if (!thread) return {};
    return { [thread.thread_id]: { running } };
  }, [running, thread]);

  const selectRelativeThread = useCallback(
    (delta: 1 | -1) => {
      if (visibleThreads.length === 0) return;
      const curIdx = thread ? visibleThreads.findIndex((th) => th.thread_id === thread.thread_id) : -1;
      const nextIdx =
        curIdx < 0
          ? delta > 0
            ? 0
            : visibleThreads.length - 1
          : (curIdx + delta + visibleThreads.length) % visibleThreads.length;
      const target = visibleThreads[nextIdx];
      if (target) void resumeThread(target.thread_id);
    },
    [resumeThread, thread, visibleThreads],
  );

  const focusActiveComposer = useCallback(() => {
    if (view !== 'conversation') setView('conversation');
    if (thread) setThreadComposerFocusSeq((n) => n + 1);
    else setNewConvFocusSeq((n) => n + 1);
  }, [setNewConvFocusSeq, setThreadComposerFocusSeq, setView, thread, view]);

  const downloadDiagnostics = useCallback(async () => {
    try {
      const doctor = await client.call('doctor.check', {}).catch((e) => ({
        error: e instanceof Error ? e.message : String(e),
      }));
      const payload = {
        exported_at: new Date().toISOString(),
        app_version: APP_VERSION,
        transport: transportStatus,
        active_thread_id: thread?.thread_id ?? null,
        active_workspace_root: resolvedWorkspaceRoot || null,
        doctor,
      };
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `tobi-diagnostics-${new Date().toISOString().replace(/[:.]/g, '-')}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast(t('palette.diagnosticsExported'), { tone: 'success' });
    } catch (e) {
      const msg = t('palette.diagnosticsFailed', { error: e instanceof Error ? e.message : String(e) });
      notify({
        id: 'diagnostics-export-failed',
        title: t('common.couldNotSave'),
        body: msg,
        tone: 'error',
        status: 'error',
        actions: [{ label: t('common.retry'), primary: true, onClick: () => void downloadDiagnostics() }],
      });
    }
  }, [client, notify, resolvedWorkspaceRoot, t, thread?.thread_id, toast, transportStatus]);

  return {
    activity,
    visibleWorkspaces,
    visibleThreads,
    archivedThreadItems,
    workspaceOptions,
    projects,
    activeManagedProject,
    resolvedWorkspaceRoot,
    threadMeta,
    selectRelativeThread,
    focusActiveComposer,
    downloadDiagnostics,
  };
}
