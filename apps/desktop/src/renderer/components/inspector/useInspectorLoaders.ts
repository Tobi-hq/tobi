/**
 * useInspectorLoaders — RPC data fetching and per-thread cache management for
 * the Inspector workbench (diff, file tree, file reads, plugins, and tasks).
 */
import { useCallback, useEffect, useState } from 'react';
import type {
  BackgroundTaskRecord,
  FsEntry,
  GitDiffResult,
  InstalledPluginInfo,
  PluginUiViewDescriptor,
  SandboxPortForwardInfo,
  SandboxSessionStatus,
  SubagentRunRecord,
} from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import { resolveSlotEntries } from '../plugins/PluginSlotHost';
import type { InspectorCachedFile, WorkbenchTab } from './inspectorTypes';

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
  const [diffError, setDiffError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [selectedDiffFile, setSelectedDiffFile] = useState<string | null>(null);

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
  const [sandboxBusy, setSandboxBusy] = useState(false);
  const [launcherTasks, setLauncherTasks] = useState<BackgroundTaskRecord[]>([]);
  const [launcherRuns, setLauncherRuns] = useState<SubagentRunRecord[]>([]);

  const loadDiff = useCallback(async () => {
    setLoading(true);
    setDiffError(null);
    try {
      const res = await client.call('git.diff', { thread_id: threadId });
      setDiff(res);
    } catch (e) {
      setDiffError(e instanceof Error ? e.message : String(e));
      setDiff(null);
    } finally {
      setLoading(false);
    }
  }, [client, threadId]);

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

  const loadPlugins = useCallback(async () => {
    setPluginsLoading(true);
    try {
      const [p, m, sb, portsRes] = await Promise.all([
        client.call('plugin.list', { thread_id: threadId }),
        client.call('mcp.list', { thread_id: threadId }),
        client.call('sandbox.session.status', { thread_id: threadId }).catch(() => null),
        client.call('sandbox.port.list', { thread_id: threadId }).catch(() => null),
      ]);
      const pList = Array.isArray(p) ? p : (p.plugins ?? []);
      const mList = Array.isArray(m) ? m : (m.servers ?? []);
      setThreadPlugins(pList);
      setThreadMcp(mList as Record<string, unknown>[]);
      setSandboxStatus(sb);
      setSandboxPorts(portsRes && Array.isArray(portsRes.ports) ? portsRes.ports : []);
    } catch {
      setThreadPlugins([]);
      setThreadMcp([]);
      setSandboxStatus(null);
      setSandboxPorts([]);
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
    setDiffError(null);
    setSelectedDiffFile(null);
    void loadInspectorPluginViews();
  }, [loadInspectorPluginViews, threadId]);

  useEffect(() => {
    if (!open || !activeTab) return;
    if (activeTab.kind === 'launcher') void loadLauncherTasks();
    if (activeTab.kind === 'review') void loadDiff();
    if (activeTab.kind === 'files') void loadFiles();
    if (activeTab.kind === 'plugins') void loadPlugins();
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
    diffError,
    loading,
    selectedDiffFile,
    setSelectedDiffFile,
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
