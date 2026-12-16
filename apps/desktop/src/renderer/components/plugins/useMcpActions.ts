/**
 * useMcpActions — RPC action handlers for toggling and removing MCP server
 * entries inside `PluginsView`.
 */
import { useCallback, type Dispatch, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { McpServerRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { useFeedback } from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface UseMcpActionsOptions {
  client: TobiRpcClient;
  workspaceRoot?: string | null;
  onPluginsChanged?: () => void;
  setServerMcp: Dispatch<SetStateAction<McpServerRecord[]>>;
  setMcpBusyName: Dispatch<SetStateAction<string | null>>;
  setPendingMcpRemove: Dispatch<SetStateAction<McpServerRecord | null>>;
  setMcpRemoveBusy: Dispatch<SetStateAction<boolean>>;
  setRequiresNewThread: Dispatch<SetStateAction<boolean>>;
  setBannerNotice: Dispatch<SetStateAction<string | null>>;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Returns memoized `mcp.toggle` and `mcp.remove` handlers. */
export function useMcpActions({
  client,
  workspaceRoot,
  onPluginsChanged,
  setServerMcp,
  setMcpBusyName,
  setPendingMcpRemove,
  setMcpRemoveBusy,
  setRequiresNewThread,
  setBannerNotice,
}: UseMcpActionsOptions) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const handleToggleMcp = useCallback(
    async (srv: McpServerRecord) => {
      const currentlyEnabled = srv.enabled ?? srv.status !== 'disabled';
      const nextEnabled = !currentlyEnabled;
      setMcpBusyName(srv.name);
      setBannerNotice(null);
      try {
        const res = await client.call('mcp.toggle', {
          name: srv.name,
          enabled: nextEnabled,
          scope: srv.scope === 'project' ? 'project' : 'user',
          ...(workspaceRoot ? { workspace_root: workspaceRoot } : {}),
        });
        if (Array.isArray(res.servers)) setServerMcp(res.servers);
        if (res.requires_new_thread) setRequiresNewThread(true);
        toast(
          t('plugins.toggledNotice', {
            id: srv.name,
            state: nextEnabled ? t('plugins.stateEnabled') : t('plugins.stateDisabled'),
          }),
          { tone: 'success' },
        );
        onPluginsChanged?.();
      } catch (e) {
        setBannerNotice(e instanceof Error ? e.message : String(e));
      } finally {
        setMcpBusyName(null);
      }
    },
    [
      client,
      onPluginsChanged,
      setBannerNotice,
      setMcpBusyName,
      setRequiresNewThread,
      setServerMcp,
      t,
      toast,
      workspaceRoot,
    ],
  );

  const handleRemoveMcp = useCallback(
    async (srv: McpServerRecord) => {
      setMcpRemoveBusy(true);
      setBannerNotice(null);
      try {
        const res = await client.call('mcp.remove', {
          name: srv.name,
          scope: srv.scope === 'project' ? 'project' : 'user',
          ...(workspaceRoot ? { workspace_root: workspaceRoot } : {}),
        });
        if (Array.isArray(res.servers)) setServerMcp(res.servers);
        if (res.requires_new_thread) setRequiresNewThread(true);
        setPendingMcpRemove(null);
        toast(t('plugins.uninstalledNotice', { id: srv.name }), { tone: 'success' });
        onPluginsChanged?.();
      } catch (e) {
        setBannerNotice(e instanceof Error ? e.message : String(e));
      } finally {
        setMcpRemoveBusy(false);
      }
    },
    [
      client,
      onPluginsChanged,
      setBannerNotice,
      setMcpRemoveBusy,
      setPendingMcpRemove,
      setRequiresNewThread,
      setServerMcp,
      t,
      toast,
      workspaceRoot,
    ],
  );

  return { handleToggleMcp, handleRemoveMcp };
}
