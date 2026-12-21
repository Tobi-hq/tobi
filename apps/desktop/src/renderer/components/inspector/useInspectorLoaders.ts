/**
 * useInspectorLoaders — RPC data fetching and per-thread cache management for
 * the Inspector workbench (diff, file tree, file reads, plugins, and tasks).
 */
import { useCallback, useEffect, useState } from 'react';
import type {
  BackgroundTaskRecord,
  FsEntry,
  GitDiffResult,
  GitDiffScope,
  GitStatusResult,
  InstalledPluginInfo,
  PluginUiViewDescriptor,
  SandboxFileSyncStatus,
  SandboxPortForwardInfo,
  SandboxSessionStatus,
  SubagentRunRecord,
} from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import { resolveSlotEntries } from '../plugins/PluginSlotHost';
import type { InspectorCachedFile, InspectorReviewTurnRequest, WorkbenchTab } from './inspectorTypes';

/** Manage Inspector RPC state, per-thread file/diff caches, and active-tab auto-loading. */
export function useInspectorLoaders({
  open,
  client,
  threadId,
  activeTab,
  refreshToken,
}: {
  open: boolean;
  client: TobiRpcClient;
  threadId: string;
  activeTab: WorkbenchTab | null;
  refreshToken?: number;
}) {
  const [diff, setDiff] = useState<GitDiffResult | null>(null);
  const [gitStatus, setGitStatus] = useState<GitStatusResult | null>(null);
  const [diffError, setDiffError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [selectedDiffFile, setSelectedDiffFile] = useState<string | null>(null);
  const [reviewScope, setReviewScope] = useState<GitDiffScope>('uncommitted');
  const [reviewTurnFilter, setReviewTurnFilter] = useState<InspectorReviewTurnRequest | null>(null);
  const [ignoreWhitespace, setIgnoreWhitespace] = useState(false);
  const [focusDiffFile, setFocusDiffFile] = useState<{ path: string; nonce: number } | null>(null);

  const [entries, setEntries] = useState<FsEntry[]>([]);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [fileQuery, setFileQuery] = useState('');
  const [fileCache, setFileCache] = useState<Record<string, InspectorCachedFile>>({});
  const [fileErrors, setFileErrors] = useState<Record<string, string>>({});
  const [fileLoadingPath, setFileLoadingPath] = useState<string | null>(null);
  const [selectedExplorerFile, setSelectedExplorerFile] = useState<string | null>(null);

  const [pluginsLoading, setPluginsLoading] = useState(false);
  const [threadPlugins, setThreadPlugins] = useState<InstalledPluginInfo[]>([]);
  const [threadMcp, setThreadMcp] = useState<Record<string, unknown>[]>([]);
  const [inspectorPluginViews, setInspectorPluginViews] = useState<PluginUiViewDescriptor[]>([]);
  const [sandboxStatus, setSandboxStatus] = useState<SandboxSessionStatus | null>(null);
  const [sandboxPorts, setSandboxPorts] = useState<SandboxPortForwardInfo[]>([]);
  const [sandboxSync, setSandboxSync] = useState<SandboxFileSyncStatus | null>(null);
  const [sandboxBusy, setSandboxBusy] = useState(false);
  const [launcherTasks, setLauncherTasks] = useState<BackgroundTaskRecord[]>([]);
  const [launcherRuns, setLauncherRuns] = useState<SubagentRunRecord[]>([]);

  const loadDiff = useCallback(
    async (overrides?: {
      scope?: GitDiffScope;
      turnFilter?: InspectorReviewTurnRequest | null;
      ignoreWhitespace?: boolean;
    }) => {
      const scope = overrides?.scope ?? reviewScope;
      const turnFilter = overrides?.turnFilter !== undefined ? overrides.turnFilter : reviewTurnFilter;
      const ignoreWs = overrides?.ignoreWhitespace ?? ignoreWhitespace;

      setLoading(true);
      setDiffError(null);
      try {
        const [diffRes, statusRes] = await Promise.all([
          client.call('git.diff', {
            thread_id: threadId,
            scope,
            turn_id: scope === 'turn' ? turnFilter?.turnId : undefined,
            paths: scope === 'turn' && turnFilter?.files?.length ? turnFilter.files : undefined,
            ignore_whitespace: ignoreWs || undefined,
          }),
          client.call('git.status', { thread_id: threadId }).catch(() => null),
        ]);
        setDiff(diffRes);
        setGitStatus(statusRes);
      } catch (e) {
        setDiffError(e instanceof Error ? e.message : String(e));
        setDiff(null);
      } finally {
        setLoading(false);
      }
    },
    [client, ignoreWhitespace, reviewScope, reviewTurnFilter, threadId],
  );

  const loadFiles = useCallback(async () => {
    setFilesLoading(true);
    setFilesError(null);
    try {
      const res = await client.call('fs.list', {
        thread_id: threadId,
        include_hidden: false,
        max_depth: 5,
      });
      setEntries(Array.isArray(res.entries) ? res.entries : []);
    } catch (e) {
      setFilesError(e instanceof Error ? e.message : String(e));
      setEntries([]);
    } finally {
      setFilesLoading(false);
    }
  }, [client, threadId]);

  const loadFileContent = useCallback(
    async (relPath: string) => {
      setFileLoadingPath(relPath);
      setFileErrors((prev) => {
        const copy = { ...prev };
        delete copy[relPath];
        return copy;
      });
      try {
        const res = await client.call('fs.read', { thread_id: threadId, path: relPath });
        setFileCache((prev) => ({
          ...prev,
          [relPath]: {
            content: res.content,
            total_lines: res.total_lines,
            truncated: res.truncated,
          },
        }));
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setFileErrors((prev) => ({ ...prev, [relPath]: msg }));
      } finally {
        setFileLoadingPath((cur) => (cur === relPath ? null : cur));
      }
    },
    [client, threadId],
  );

  const loadSandboxPorts = useCallback(async () => {
    if (!threadId) return;
    try {
      const res = await client.call('sandbox.port.list', { thread_id: threadId });
      setSandboxPorts(Array.isArray(res.ports) ? res.ports : []);
    } catch {
      setSandboxPorts([]);
    }
  }, [client, threadId]);

  const loadSandboxSync = useCallback(async () => {
    if (!threadId) return;
    try {
      const res = await client.call('sandbox.sync.status', { thread_id: threadId });
      setSandboxSync(res ?? null);
    } catch {
      setSandboxSync(null);
    }
  }, [client, threadId]);

  const loadPlugins = useCallback(async () => {
    setPluginsLoading(true);
    try {
      const [p, m, sb, portsRes, syncRes] = await Promise.all([
        client.call('plugin.list', { thread_id: threadId }),
        client.call('mcp.list', { thread_id: threadId }),
        client.call('sandbox.session.status', { thread_id: threadId }).catch(() => null),
        client.call('sandbox.port.list', { thread_id: threadId }).catch(() => null),
        client.call('sandbox.sync.status', { thread_id: threadId }).catch(() => null),
      ]);
      const pList = Array.isArray(p) ? p : (p.plugins ?? []);
      const mList = Array.isArray(m) ? m : (m.servers ?? []);
      setThreadPlugins(pList);
      setThreadMcp(mList as Record<string, unknown>[]);
      setSandboxStatus(sb);
      setSandboxPorts(portsRes && Array.isArray(portsRes.ports) ? portsRes.ports : []);
      setSandboxSync(syncRes ?? null);
    } catch {
      setThreadPlugins([]);
      setThreadMcp([]);
      setSandboxStatus(null);
      setSandboxPorts([]);
      setSandboxSync(null);
    } finally {
      setPluginsLoading(false);
    }
  }, [client, threadId]);

  const loadInspectorPluginViews = useCallback(async () => {
    try {
      const res = await client.call('plugin.ui.list', {
        slot: 'inspector.tabs',
        thread_id: threadId,
      });
      const raw =
        Array.isArray(res.entries) && res.entries.length > 0 ? res.entries : (res.views ?? []);
      setInspectorPluginViews(resolveSlotEntries(raw, 'inspector.tabs', 'list'));
    } catch {
      setInspectorPluginViews([]);
    }
  }, [client, threadId]);

  const loadLauncherTasks = useCallback(async () => {
    if (!threadId) return;
    try {
      const [tRes, sRes] = await Promise.all([
        client.call('task.list', { thread_id: threadId, include_finished: true }),
        client.call('subagent.list', { thread_id: threadId, include_finished: true }),
      ]);
      setLauncherTasks(Array.isArray(tRes.tasks) ? tRes.tasks : []);
      setLauncherRuns(Array.isArray(sRes.runs) ? sRes.runs : []);
    } catch {
      /* ignore background task summary errors */
    }
  }, [client, threadId]);

  useEffect(() => {
    setFileCache({});
    setFileErrors({});
    setSelectedExplorerFile(null);
    setDiff(null);
    setGitStatus(null);
    setDiffError(null);
    setSelectedDiffFile(null);
    setReviewScope('uncommitted');
    setReviewTurnFilter(null);
    setFocusDiffFile(null);
    void loadInspectorPluginViews();
  }, [loadInspectorPluginViews, threadId]);

  useEffect(() => {
    if (!open || !threadId || typeof client.onNotification !== 'function') return undefined;
    return client.onNotification((msg) => {
      if (msg.method !== 'sandbox.sync.updated' && msg.method !== 'thread.event') return;
      const p = msg.params && typeof msg.params === 'object' ? (msg.params as Record<string, unknown>) : {};
      if (msg.method === 'thread.event' && p.event !== 'sandbox.sync.updated') return;
      const payload =
        msg.method === 'thread.event' && p.payload && typeof p.payload === 'object'
          ? (p.payload as Record<string, unknown>)
          : p;
      const targetTid = typeof payload.thread_id === 'string' ? payload.thread_id : '';
      if (targetTid && targetTid !== threadId) return;
      if (payload.status && typeof payload.status === 'object') {
        setSandboxSync(payload.status as SandboxFileSyncStatus);
      }
    });
  }, [client, open, threadId]);

  useEffect(() => {
    if (!open || !activeTab) return;
    if (activeTab.kind === 'launcher') void loadLauncherTasks();
    if (activeTab.kind === 'review') void loadDiff();
    if (activeTab.kind === 'files') void loadFiles();
    if (activeTab.kind === 'plugins' || activeTab.kind === 'sandbox') void loadPlugins();
    if (activeTab.kind === 'file' && activeTab.filePath && !fileCache[activeTab.filePath]) {
      void loadFileContent(activeTab.filePath);
    }
  }, [
    activeTab,
    fileCache,
    loadDiff,
    loadFileContent,
    loadFiles,
    loadLauncherTasks,
    loadPlugins,
    open,
    refreshToken,
  ]);

  return {
    diff,
    gitStatus,
    diffError,
    loading,
    selectedDiffFile,
    setSelectedDiffFile,
    reviewScope,
    setReviewScope,
    reviewTurnFilter,
    setReviewTurnFilter,
    ignoreWhitespace,
    setIgnoreWhitespace,
    focusDiffFile,
    setFocusDiffFile,
    entries,
    filesLoading,
    filesError,
    fileQuery,
    setFileQuery,
    fileCache,
    fileErrors,
    fileLoadingPath,
    selectedExplorerFile,
    setSelectedExplorerFile,
    pluginsLoading,
    threadPlugins,
    threadMcp,
    inspectorPluginViews,
    sandboxStatus,
    setSandboxStatus,
    sandboxPorts,
    setSandboxPorts,
    loadSandboxPorts,
    sandboxSync,
    setSandboxSync,
    loadSandboxSync,
    sandboxBusy,
    setSandboxBusy,
    launcherTasks,
    launcherRuns,
    loadDiff,
    loadFiles,
    loadFileContent,
    loadPlugins,
  };
}
