/**
 * Workspace folder, managed project, and remote server connection actions.
 *
 * Extracted from `useAppWorkspace.ts` to keep workspace hooks concise.
 */
import { useCallback, type Dispatch, type SetStateAction } from 'react';
import type { ConnectOptions, TobiRpcClient } from '../../../rpc/client';
import type { ProjectSummary } from '../../../rpc/protocol';
import type { ExecEnv } from '../Composer';
import type { NavView } from '../LeftRail';
import type { SettingsCategory, SettingsScope } from '../settings/model';
import { useFeedback } from '../ui';
import {
  addRecentWorkspace,
  normalizeWorkspaceKey,
  persistHiddenWorkspaces,
  persistRecentWorkspaces,
} from './storage';

export interface UseWorkspaceProjectsParams {
  client: TobiRpcClient;
  ensureConnected: (options?: ConnectOptions) => Promise<boolean>;
  managedProjects: ProjectSummary[];
  activeProjectId: string | null;
  setActiveProjectId: Dispatch<SetStateAction<string | null>>;
  activeWorkspaceRoot: string;
  setActiveWorkspaceRoot: Dispatch<SetStateAction<string>>;
  remoteEndpoint: string;
  remoteToken: string;
  setRecentWorkspaces: Dispatch<SetStateAction<string[]>>;
  setHiddenWorkspaces: Dispatch<SetStateAction<string[]>>;
  setView: Dispatch<SetStateAction<NavView>>;
  setSettingsProjectKey: Dispatch<SetStateAction<string | null>>;
  setSettingsScope: Dispatch<SetStateAction<SettingsScope>>;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  setRemoteBusy: Dispatch<SetStateAction<boolean>>;
  setRemoteError: Dispatch<SetStateAction<string | null>>;
  setRemoteModalOpen: Dispatch<SetStateAction<boolean>>;
  setEnv: Dispatch<SetStateAction<ExecEnv>>;
  refreshRecentThreads: () => Promise<void>;
  refreshProjects: () => Promise<void>;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
}

/** Manage sidebar project folders, project settings navigation, and remote attach. */
export function useWorkspaceProjects({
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
}: UseWorkspaceProjectsParams) {
  const { notify } = useFeedback();

  const unhideWorkspace = useCallback(
    (workspaceRoot: string) => {
      const key = normalizeWorkspaceKey(workspaceRoot);
      setHiddenWorkspaces((prev) => {
        if (!prev.includes(key)) return prev;
        const next = prev.filter((k) => k !== key);
        persistHiddenWorkspaces(next);
        return next;
      });
    },
    [setHiddenWorkspaces],
  );

  const pickFolder = useCallback(async (): Promise<string | null> => {
    if (typeof window.tobi?.pickWorkspaceDir !== 'function') {
      notify({
        title: 'Folder picker unavailable',
        body: 'The preload bridge is missing pickWorkspaceDir.',
        tone: 'error',
        status: 'error',
      });
      return null;
    }
    try {
      return await window.tobi.pickWorkspaceDir();
    } catch (e) {
      notify({
        title: 'Failed to open folder picker',
        body: e instanceof Error ? e.message : String(e),
        tone: 'error',
        status: 'error',
      });
      return null;
    }
  }, [notify]);

  const addProjectFolder = useCallback(async () => {
    const chosen = await pickFolder();
    if (!chosen) return;
    const norm = normalizeWorkspaceKey(chosen);
    const existing = managedProjects.find((p) =>
      p.folders.some((f) => normalizeWorkspaceKey(f.path) === norm),
    );
    let pid = existing?.project_id;
    if (!pid) {
      try {
        const res = await client.call('project.create', {
          folders: [{ path: chosen, is_primary: true, readonly: false }],
          adopt_workspace_roots: [chosen],
        });
        pid = res.project.project_id;
        await refreshProjects();
      } catch {
        /* fallback to workspace-only selection */
      }
    }
    goNewConversation(true, chosen, pid);
  }, [client, goNewConversation, managedProjects, pickFolder, refreshProjects]);

  const removeProjectFromSidebar = useCallback(
    (workspaceRoot: string, projectId?: string) => {
      if (projectId) {
        void client
          .call('project.delete', { project_id: projectId })
          .then(async () => {
            await refreshProjects();
            await refreshRecentThreads();
          })
          .catch(() => undefined);
        if (activeProjectId === projectId) {
          setActiveProjectId(null);
        }
        return;
      }
      const key = normalizeWorkspaceKey(workspaceRoot);
      setHiddenWorkspaces((prev) => {
        if (prev.includes(key)) return prev;
        const next = [...prev, key];
        persistHiddenWorkspaces(next);
        return next;
      });
      setRecentWorkspaces((prev) => {
        const next = prev.filter((w) => normalizeWorkspaceKey(w) !== key);
        persistRecentWorkspaces(next);
        if (normalizeWorkspaceKey(activeWorkspaceRoot) === key) {
          setActiveWorkspaceRoot(next[0] ?? '');
        }
        return next;
      });
    },
    [
      activeProjectId,
      activeWorkspaceRoot,
      client,
      refreshProjects,
      refreshRecentThreads,
      setActiveProjectId,
      setActiveWorkspaceRoot,
      setHiddenWorkspaces,
      setRecentWorkspaces,
    ],
  );

  const openProjectSettings = useCallback(
    (workspaceRoot: string, projectId?: string) => {
      unhideWorkspace(workspaceRoot);
      setRecentWorkspaces((prev) => addRecentWorkspace(prev, workspaceRoot));
      setActiveWorkspaceRoot(workspaceRoot);
      const norm = normalizeWorkspaceKey(workspaceRoot);
      const matched = projectId
        ? managedProjects.find((p) => p.project_id === projectId)
        : managedProjects.find((p) => p.folders.some((f) => normalizeWorkspaceKey(f.path) === norm));
      if (matched) {
        setActiveProjectId(matched.project_id);
        setSettingsProjectKey(`proj:${matched.project_id}`);
      } else {
        setActiveProjectId(null);
        setSettingsProjectKey(`legacy:${norm}`);
      }
      setSettingsScope('project');
      setSettingsInitialCategory(null);
      setView('settings');
    },
    [
      managedProjects,
      setActiveProjectId,
      setActiveWorkspaceRoot,
      setRecentWorkspaces,
      setSettingsInitialCategory,
      setSettingsProjectKey,
      setSettingsScope,
      setView,
      unhideWorkspace,
    ],
  );

  const connectRemoteServer = useCallback(async () => {
    const ep = remoteEndpoint.trim();
    if (!ep) {
      setRemoteError('Please enter an HTTP or WebSocket server URL.');
      return;
    }
    setRemoteBusy(true);
    setRemoteError(null);
    try {
      const ok = await ensureConnected({
        endpoint: ep,
        pairingToken: remoteToken.trim() || undefined,
      });
      if (ok) {
        setEnv('remote');
        setRemoteModalOpen(false);
      } else {
        setRemoteError('Could not connect to the remote tobi-app-server.');
      }
    } finally {
      setRemoteBusy(false);
    }
  }, [ensureConnected, remoteEndpoint, remoteToken, setEnv, setRemoteBusy, setRemoteError, setRemoteModalOpen]);

  return {
    unhideWorkspace,
    pickFolder,
    addProjectFolder,
    removeProjectFromSidebar,
    openProjectSettings,
    connectRemoteServer,
  };
}
