/**
 * useAutomationsState — encapsulates RPC loading, live `automation.*`
 * notification subscriptions, run detail + worktree diff fetching, and
 * enable/trigger/delete/apply/discard/cancel actions for `AutomationsView`.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import {
  RpcErrorCode,
  TobiRpcError,
  type AutomationRecord,
  type AutomationRunSummary,
  type AutomationSinkContribution,
  type AutomationStarterTemplate,
  type AutomationTriggerContribution,
  type DaemonStatus,
  type GitDiffResult,
  type SandboxBackendInfo,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { resolveAutomationDefaults } from '../settings/model';
import { useFeedback } from '../ui';
import {
  isRunActive,
  isRunFailed,
  recordDef,
  type MainTab,
  type RunFilter,
  type SourceFilter,
} from './automationsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface UseAutomationsStateOptions {
  client: TobiRpcClient;
  workspaces: string[];
  activeWorkspaceRoot?: string | null;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Manages state, filtering, and JSON-RPC actions for `AutomationsView`. */
export function useAutomationsState({
  client,
  workspaces,
  activeWorkspaceRoot,
}: UseAutomationsStateOptions) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [view, setView] = useState<MainTab>('schedule');
  const [query, setQuery] = useState('');
  const [workspaceFilter, setWorkspaceFilter] = useState<string>('all');
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all');

  const [automations, setAutomations] = useState<AutomationRecord[]>([]);
  const [runs, setRuns] = useState<AutomationRunSummary[]>([]);
  const [templates, setTemplates] = useState<AutomationStarterTemplate[]>([]);
  const [triggerContribs, setTriggerContribs] = useState<AutomationTriggerContribution[]>([]);
  const [sinkContribs, setSinkContribs] = useState<AutomationSinkContribution[]>([]);
  const [sandboxBackends, setSandboxBackends] = useState<SandboxBackendInfo[]>([]);
  const [daemonStatus, setDaemonStatus] = useState<DaemonStatus | null>(null);

  const [loading, setLoading] = useState(true);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const [runFilter, setRunFilter] = useState<RunFilter>('all');
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedRunDetail, setSelectedRunDetail] = useState<{
    run: AutomationRunSummary;
    diff: GitDiffResult | null;
    diffLoading: boolean;
  } | null>(null);
  const [runActionBusy, setRunActionBusy] = useState<'apply' | 'discard' | 'cancel' | null>(null);

  const [editorOpen, setEditorOpen] = useState(false);
  const [editingAutomation, setEditingAutomation] = useState<AutomationRecord | null>(null);
  const [templatePrefill, setTemplatePrefill] = useState<AutomationStarterTemplate | null>(null);
  const [pendingDelete, setPendingDelete] = useState<AutomationRecord | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [trustTarget, setTrustTarget] = useState<AutomationRecord | null>(null);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const targetRoot = workspaceFilter === 'all' ? undefined : workspaceFilter;
      const [listRes, runsRes, tplRes, daemonRes, trigRes, sinkRes, sbRes] = await Promise.all([
        client.call('automation.list', targetRoot ? { workspace_root: targetRoot } : {}),
        client.call('automation.run.list', {
          ...(targetRoot ? { workspace_root: targetRoot } : {}),
          limit: 100,
        }),
        client
          .call('automation.template.list', {})
          .catch(() => ({ templates: [] as AutomationStarterTemplate[] })),
        client.call('daemon.status', {}).catch(() => null),
        client
          .call('automation.triggers.list', {})
          .catch(() => ({ triggers: [] as AutomationTriggerContribution[] })),
        client
          .call('automation.sinks.list', {})
          .catch(() => ({ sinks: [] as AutomationSinkContribution[] })),
        client
          .call('sandbox.backend.list', {})
          .catch(() => ({ backends: [] as SandboxBackendInfo[] })),
      ]);
      const nextAutos = Array.isArray(listRes.automations) ? listRes.automations : [];
      const nextRuns = Array.isArray(runsRes.runs) ? runsRes.runs : [];
      setAutomations(nextAutos);
      setRuns(nextRuns);
      setTemplates(Array.isArray(tplRes.templates) ? tplRes.templates : []);
      setDaemonStatus(daemonRes);
      setTriggerContribs(Array.isArray(trigRes.triggers) ? trigRes.triggers : []);
      setSinkContribs(Array.isArray(sinkRes.sinks) ? sinkRes.sinks : []);
      setSandboxBackends(Array.isArray(sbRes.backends) ? sbRes.backends : []);
      setSelectedRunId((cur) => {
        if (cur && nextRuns.some((r) => r.run_id === cur)) return cur;
        return nextRuns[0]?.run_id ?? null;
      });
    } catch (e) {
      setErrorBanner(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [client, workspaceFilter]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    return client.onNotification((msg) => {
      if (
        msg.method === 'automation.updated' ||
        msg.method === 'automation.run.started' ||
        msg.method === 'automation.run.updated' ||
        msg.method === 'automation.run.completed'
      ) {
        void refreshAll();
      }
    });
  }, [client, refreshAll]);

  const selectedRun = useMemo(
    () => runs.find((r) => r.run_id === selectedRunId) ?? null,
    [runs, selectedRunId],
  );

  useEffect(() => {
    if (!selectedRun) {
      setSelectedRunDetail(null);
      return;
    }
    let cancelled = false;
    setSelectedRunDetail({ run: selectedRun, diff: null, diffLoading: true });
    void (async () => {
      const [detailRes, diffRes] = await Promise.all([
        client.call('automation.run.get', { run_id: selectedRun.run_id }).catch(() => null),
        selectedRun.thread_id
          ? client.call('git.diff', { thread_id: selectedRun.thread_id }).catch(() => null)
          : Promise.resolve(null),
      ]);
      if (cancelled) return;
      setSelectedRunDetail({
        run: detailRes?.run ?? selectedRun,
        diff: diffRes,
        diffLoading: false,
      });
    })();
    return () => {
      cancelled = true;
    };
  }, [client, selectedRun]);

  const workspaceChoices = useMemo(() => {
    const set = new Set<string>();
    for (const w of workspaces) if (w.trim()) set.add(w);
    if (activeWorkspaceRoot?.trim()) set.add(activeWorkspaceRoot);
    for (const a of automations) if (a.workspace_root?.trim()) set.add(a.workspace_root);
    return Array.from(set);
  }, [activeWorkspaceRoot, automations, workspaces]);

  const visibleAutomations = useMemo(() => {
    const q = query.trim().toLowerCase();
    return automations.filter((a) => {
      if (sourceFilter !== 'all' && a.source !== sourceFilter) return false;
      if (workspaceFilter !== 'all' && a.workspace_root !== workspaceFilter) return false;
      if (!q) return true;
      const def = recordDef(a);
      const hay = [def.name, def.description, def.prompt, a.workspace_root, ...def.tags]
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [automations, query, sourceFilter, workspaceFilter]);

  const reviewCount = useMemo(
    () => runs.filter((r) => r.status === 'needs_review' || r.status === 'awaiting_approval').length,
    [runs],
  );

  const visibleRuns = useMemo(() => {
    return runs.filter((r) => {
      if (runFilter === 'review') return r.status === 'needs_review';
      if (runFilter === 'awaiting') return r.status === 'awaiting_approval';
      if (runFilter === 'running') return isRunActive(r.status);
      if (runFilter === 'failed') return isRunFailed(r.status);
      return true;
    });
  }, [runFilter, runs]);

  const handleToggleEnabled = useCallback(
    async (a: AutomationRecord) => {
      const def = recordDef(a);
      const nextEnabled = !a.enabled;
      setErrorBanner(null);
      setAutomations((prev) =>
        prev.map((item) =>
          item.id === a.id && item.workspace_root === a.workspace_root
            ? { ...item, enabled: nextEnabled }
            : item,
        ),
      );
      try {
        await client.call(a.enabled ? 'automation.disable' : 'automation.enable', {
          automation_id: a.id,
          workspace_root: a.workspace_root,
        });
        toast(t('common.saved'));
        await refreshAll();
      } catch (e) {
        setAutomations((prev) =>
          prev.map((item) =>
            item.id === a.id && item.workspace_root === a.workspace_root
              ? { ...item, enabled: a.enabled }
              : item,
          ),
        );
        if (e instanceof TobiRpcError && e.code === RpcErrorCode.AUTOMATION_UNTRUSTED) {
          setErrorBanner(t('automations.error.untrusted', { name: def.name }));
          setTrustTarget(a);
          return;
        }
        setErrorBanner(e instanceof Error ? e.message : String(e));
      }
    },
    [client, refreshAll, t, toast],
  );

  const handleTriggerRun = useCallback(
    async (a: AutomationRecord) => {
      const def = recordDef(a);
      setErrorBanner(null);
      setOpenMenuId(null);
      try {
        const res = await client.call('automation.run.trigger', {
          automation_id: a.id,
          workspace_root: a.workspace_root,
        });
        const triggeredId = res.run_id ?? (res.run ?? res.existing_run)?.run_id ?? '';
        toast(t('automations.notice.triggered', { name: def.name, runId: triggeredId }), {
          tone: 'success',
        });
        if (triggeredId) setSelectedRunId(triggeredId);
        setView('runs');
        await refreshAll();
      } catch (e) {
        if (e instanceof TobiRpcError) {
          if (e.code === RpcErrorCode.AUTOMATION_UNTRUSTED) {
            setErrorBanner(t('automations.error.untrusted', { name: def.name }));
            setTrustTarget(a);
            return;
          }
          if (e.code === RpcErrorCode.AUTOMATION_ALREADY_RUNNING) {
            setErrorBanner(t('automations.error.alreadyRunning', { name: def.name }));
            return;
          }
          if (e.code === RpcErrorCode.AUTOMATION_BUDGET_EXCEEDED) {
            setErrorBanner(t('automations.error.budgetExceeded'));
            return;
          }
        }
        setErrorBanner(e instanceof Error ? e.message : String(e));
      }
    },
    [client, refreshAll, t, toast],
  );

  const handleDelete = useCallback(async () => {
    if (!pendingDelete) return;
    const def = recordDef(pendingDelete);
    setDeleteBusy(true);
    setErrorBanner(null);
    try {
      await client.call('automation.delete', {
        automation_id: pendingDelete.id,
        workspace_root: pendingDelete.workspace_root,
      });
      toast(t('automations.notice.deleted', { name: def.name }), { tone: 'success' });
      setPendingDelete(null);
      await refreshAll();
    } catch (e) {
      setErrorBanner(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleteBusy(false);
    }
  }, [client, pendingDelete, refreshAll, t, toast]);

  const handleRunAction = useCallback(
    async (action: 'apply' | 'discard' | 'cancel', run: AutomationRunSummary) => {
      setRunActionBusy(action);
      setErrorBanner(null);
      try {
        if (action === 'apply') {
          const defaults = resolveAutomationDefaults();
          await client.call('automation.run.apply', {
            run_id: run.run_id,
            mode: defaults.applyMode,
            cleanup_worktree: defaults.cleanupWorktreeOnApply,
          });
          toast(t('automations.notice.applied', { runId: run.run_id }), { tone: 'success' });
        } else if (action === 'discard') {
          await client.call('automation.run.discard', { run_id: run.run_id });
          toast(t('automations.notice.discarded', { runId: run.run_id }), { tone: 'info' });
        } else {
          await client.call('automation.run.cancel', { run_id: run.run_id });
          toast(t('automations.notice.cancelled', { runId: run.run_id }), { tone: 'info' });
        }
        await refreshAll();
      } catch (e) {
        setErrorBanner(e instanceof Error ? e.message : String(e));
      } finally {
        setRunActionBusy(null);
      }
    },
    [client, refreshAll, t, toast],
  );

  return {
    view,
    setView,
    query,
    setQuery,
    workspaceFilter,
    setWorkspaceFilter,
    sourceFilter,
    setSourceFilter,
    automations,
    visibleAutomations,
    templates,
    triggerContribs,
    sinkContribs,
    sandboxBackends,
    daemonStatus,
    loading,
    errorBanner,
    setErrorBanner,
    runFilter,
    setRunFilter,
    visibleRuns,
    reviewCount,
    selectedRunId,
    setSelectedRunId,
    activeDetail: selectedRunDetail?.run ?? selectedRun,
    selectedRunDetail,
    runActionBusy,
    editorOpen,
    setEditorOpen,
    editingAutomation,
    setEditingAutomation,
    templatePrefill,
    setTemplatePrefill,
    pendingDelete,
    setPendingDelete,
    deleteBusy,
    trustTarget,
    setTrustTarget,
    openMenuId,
    setOpenMenuId,
    workspaceChoices,
    refreshAll,
    handleToggleEnabled,
    handleTriggerRun,
    handleDelete,
    handleRunAction,
  };
}
