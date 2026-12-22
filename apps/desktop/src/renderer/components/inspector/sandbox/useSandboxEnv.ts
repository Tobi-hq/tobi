/**
 * useSandboxEnv — owns the `sandbox.env.*` status, SHA-256 trust, streaming
 * build logs, and GC RPC state for the standalone sandbox inspector tab.
 *
 * Pure RPC: every mutation flows through `tobi-app-server`; nothing is
 * fabricated locally when the server reports missing capabilities or failures.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../../rpc/client';
import {
  RpcErrorCode,
  TobiRpcError,
  type SandboxEnvBuildResult,
  type SandboxEnvGcResult,
  type SandboxEnvStatus,
} from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { sandboxErrorMessage } from './utils';

export interface SandboxBuildLogLine {
  seq: number;
  line: string;
}

export interface UseSandboxEnvOptions {
  client: TobiRpcClient;
  workspaceRoot?: string;
  backendId?: string;
}

export interface SandboxEnvState {
  status: SandboxEnvStatus | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  trust: () => Promise<void>;
  trustBusy: boolean;
  trustError: string | null;
  build: (force?: boolean) => Promise<void>;
  buildRunning: boolean;
  buildError: string | null;
  buildResult: SandboxEnvBuildResult | null;
  logLines: SandboxBuildLogLine[];
  gc: () => Promise<void>;
  gcBusy: boolean;
  gcError: string | null;
  gcResult: SandboxEnvGcResult | null;
}

function appendLogsFromText(
  text: string,
  setLogLines: (updater: (prev: SandboxBuildLogLine[]) => SandboxBuildLogLine[]) => void,
) {
  const lines = text.split(/\r?\n/).filter((line) => line.length > 0);
  if (lines.length === 0) return;
  setLogLines((prev) => [
    ...prev,
    ...lines.map((line, idx) => ({ seq: prev.length + idx + 1, line })),
  ]);
}

export function useSandboxEnv({
  client,
  workspaceRoot,
  backendId,
}: UseSandboxEnvOptions): SandboxEnvState {
  const { t } = useI18n();
  const [status, setStatus] = useState<SandboxEnvStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [trustBusy, setTrustBusy] = useState(false);
  const [trustError, setTrustError] = useState<string | null>(null);
  const [buildRunning, setBuildRunning] = useState(false);
  const [buildError, setBuildError] = useState<string | null>(null);
  const [buildResult, setBuildResult] = useState<SandboxEnvBuildResult | null>(null);
  const [logLines, setLogLines] = useState<SandboxBuildLogLine[]>([]);
  const [gcBusy, setGcBusy] = useState(false);
  const [gcError, setGcError] = useState<string | null>(null);
  const [gcResult, setGcResult] = useState<SandboxEnvGcResult | null>(null);

  const statusRef = useRef<SandboxEnvStatus | null>(null);
  statusRef.current = status;
  const eventLogCountRef = useRef(0);
  const reqSeqRef = useRef(0);

  const refresh = useCallback(async () => {
    if (!workspaceRoot) {
      setStatus(null);
      setError(null);
      setLoading(false);
      return;
    }
    const seq = ++reqSeqRef.current;
    setLoading(true);
    try {
      const res = await client.call('sandbox.env.status', {
        workspace_root: workspaceRoot,
        backend_id: backendId || undefined,
      });
      if (seq !== reqSeqRef.current) return;
      setStatus(res);
      setError(null);
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setStatus(null);
      setError(sandboxErrorMessage(err, t, 'workbench.sandboxEnvStatusFailed'));
    } finally {
      if (seq === reqSeqRef.current) setLoading(false);
    }
  }, [backendId, client, t, workspaceRoot]);

  useEffect(() => {
    setBuildResult(null);
    setBuildError(null);
    setLogLines([]);
    setGcResult(null);
    setGcError(null);
    setTrustError(null);
    eventLogCountRef.current = 0;
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (typeof client.onNotification !== 'function') return undefined;
    return client.onNotification((msg) => {
      if (
        msg.method !== 'sandbox.env.build.started' &&
        msg.method !== 'sandbox.env.build.log' &&
        msg.method !== 'sandbox.env.build.finished'
      ) {
        return;
      }
      const payload =
        msg.params && typeof msg.params === 'object'
          ? (msg.params as Record<string, unknown>)
          : {};
      const current = statusRef.current;
      const eventWorkspace =
        typeof payload.workspace_root === 'string' ? payload.workspace_root : '';
      if (current && eventWorkspace && eventWorkspace !== current.workspace_root) return;

      if (msg.method === 'sandbox.env.build.started') {
        setLogLines([]);
        setBuildError(null);
        setBuildResult(null);
        eventLogCountRef.current = 0;
        return;
      }
      if (msg.method === 'sandbox.env.build.log') {
        const line = typeof payload.line === 'string' ? payload.line : '';
        if (!line) return;
        const seq =
          typeof payload.seq === 'number' && Number.isFinite(payload.seq)
            ? payload.seq
            : eventLogCountRef.current + 1;
        eventLogCountRef.current += 1;
        setLogLines((prev) => {
          if (prev.some((entry) => entry.seq === seq)) return prev;
          return [...prev, { seq, line }];
        });
      }
    });
  }, [client]);

  const trust = useCallback(async () => {
    const current = statusRef.current;
    if (!workspaceRoot || !current?.sha256) return;
    setTrustBusy(true);
    setTrustError(null);
    try {
      await client.call('sandbox.env.trust', {
        workspace_root: workspaceRoot,
        sha256: current.sha256,
      });
      await refresh();
    } catch (err) {
      setTrustError(sandboxErrorMessage(err, t, 'workbench.sandboxEnvTrustFailed'));
    } finally {
      setTrustBusy(false);
    }
  }, [client, refresh, t, workspaceRoot]);

  const build = useCallback(
    async (force = false) => {
      const current = statusRef.current;
      if (!workspaceRoot || !current) return;
      if (!current.present || !current.trusted || !current.capabilities.env_build) return;
      setBuildRunning(true);
      setBuildError(null);
      setBuildResult(null);
      setLogLines([]);
      eventLogCountRef.current = 0;
      try {
        const res = await client.call('sandbox.env.build', {
          workspace_root: workspaceRoot,
          backend_id: current.backend_id,
          force,
          gc_old: true,
        });
        if (eventLogCountRef.current === 0 && res.logs) {
          appendLogsFromText(res.logs, setLogLines);
        }
        setBuildResult(res);
      } catch (err) {
        if (eventLogCountRef.current === 0 && err instanceof TobiRpcError) {
          if (err.code === RpcErrorCode.SANDBOX_ENV_BUILD_FAILED) {
            const data =
              err.data && typeof err.data === 'object'
                ? (err.data as Record<string, unknown>)
                : null;
            if (data && typeof data.logs === 'string' && data.logs) {
              appendLogsFromText(data.logs, setLogLines);
            }
          }
        }
        setBuildError(sandboxErrorMessage(err, t, 'workbench.sandboxEnvBuildFailed'));
      } finally {
        setBuildRunning(false);
        await refresh();
      }
    },
    [client, refresh, t, workspaceRoot],
  );

  const gc = useCallback(async () => {
    const current = statusRef.current;
    if (!workspaceRoot || !current?.capabilities.env_build) return;
    setGcBusy(true);
    setGcError(null);
    setGcResult(null);
    try {
      const res = await client.call('sandbox.env.gc', {
        workspace_root: workspaceRoot,
        backend_id: current.backend_id,
        prune_orphans: true,
      });
      setGcResult(res);
      await refresh();
    } catch (err) {
      setGcError(sandboxErrorMessage(err, t, 'workbench.sandboxEnvGcFailed'));
    } finally {
      setGcBusy(false);
    }
  }, [client, refresh, t, workspaceRoot]);

  return {
    status,
    loading,
    error,
    refresh,
    trust,
    trustBusy,
    trustError,
    build,
    buildRunning,
    buildError,
    buildResult,
    logLines,
    gc,
    gcBusy,
    gcError,
    gcResult,
  };
}
