/**
 * InspectorSandboxTab — standalone right-hand workbench tab for sandbox
 * performance metrics (CPU, Memory, Disk, RTT, Uptime), session controls,
 * workspace file sync, and port forwarding.
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  RpcMethodMap,
  SandboxFileSyncStatus,
  SandboxPortForwardInfo,
  SandboxSessionStatus,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { SandboxArtifactsPanel } from './sandbox/SandboxArtifactsPanel';
import { SandboxEnvCard } from './sandbox/SandboxEnvCard';
import { SandboxPackagesPanel } from './sandbox/SandboxPackagesPanel';
import { SandboxSnapshotsPanel } from './sandbox/SandboxSnapshotsPanel';
import { useSandboxEnv } from './sandbox/useSandboxEnv';
import {
  Button,
  EmptyState,
  Icon,
  IconButton,
  MiddleTruncate,
  PropertyGrid,
  ScrollArea,
  Tag,
  cx,
} from '../ui';

type SandboxMetricsResult = RpcMethodMap['sandbox.metrics']['result'];

export interface InspectorSandboxTabProps {
  client: TobiRpcClient;
  threadId: string;
  workspaceRoot?: string;
  sandboxStatus: SandboxSessionStatus | null;
  sandboxPorts?: SandboxPortForwardInfo[];
  sandboxSync?: SandboxFileSyncStatus | null;
  sandboxBusy: boolean;
  onSetSandboxBusy: (busy: boolean) => void;
  onSetSandboxStatus: (next: SandboxSessionStatus) => void;
  onSetSandboxSync?: (next: SandboxFileSyncStatus) => void;
  onReloadSandboxPorts?: () => Promise<void> | void;
  onReloadSandboxSync?: () => Promise<void> | void;
  onOpenUrlInBrowser?: (url: string) => void;
}

const MAX_HISTORY = 20;
const POLL_INTERVAL_MS = 3000;

function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(0)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb.toFixed(1)} MB`;
  return `${(mb / 1024).toFixed(2)} GB`;
}

function formatUptime(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return '—';
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${Math.floor(seconds)}s`;
}

function barColorClass(pct: number | null): string {
  if (pct === null) return 'bg-outline-variant';
  if (pct >= 85) return 'bg-error';
  if (pct >= 65) return 'bg-warning';
  return 'bg-primary';
}

const MiniSparkline = memo(function MiniSparkline({
  values,
  colorClass,
}: {
  values: number[];
  colorClass: string;
}) {
  if (values.length < 2) {
    return <div className="h-7 w-full rounded bg-surface-container/40" />;
  }
  const w = 160;
  const h = 28;
  const step = w / Math.max(1, MAX_HISTORY - 1);
  const offset = MAX_HISTORY - values.length;
  const points = values
    .map((v, idx) => {
      const clamped = Math.max(0, Math.min(100, v));
      const x = ((offset + idx) * step).toFixed(1);
      const y = (h - 2 - (clamped / 100) * (h - 4)).toFixed(1);
      return `${x},${y}`;
    })
    .join(' ');
  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      preserveAspectRatio="none"
      className={cx('h-7 w-full overflow-visible', colorClass)}
      aria-hidden="true"
    >
      <polyline
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        points={points}
      />
    </svg>
  );
});

export const InspectorSandboxTab = memo(function InspectorSandboxTab({
  client,
  threadId,
  workspaceRoot,
  sandboxStatus,
  sandboxPorts = [],
  sandboxSync = null,
  sandboxBusy,
  onSetSandboxBusy,
  onSetSandboxStatus,
  onSetSandboxSync,
  onReloadSandboxPorts,
  onReloadSandboxSync,
  onOpenUrlInBrowser,
}: InspectorSandboxTabProps) {
  const { t } = useI18n();
  const [metrics, setMetrics] = useState<SandboxMetricsResult | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const sandboxEnv = useSandboxEnv({
    client,
    workspaceRoot,
    backendId: sandboxStatus?.backend_id,
  });
  const envCapabilities = sandboxEnv.status?.capabilities ?? null;
  const envBackendId = sandboxEnv.status?.backend_id ?? sandboxStatus?.backend_id;
  const envArtifacts = sandboxEnv.status?.artifacts ?? [];
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [livePolling, setLivePolling] = useState(true);
  const [cpuHistory, setCpuHistory] = useState<number[]>([]);
  const [memHistory, setMemHistory] = useState<number[]>([]);
  const reqSeqRef = useRef(0);

  const [remotePortDraft, setRemotePortDraft] = useState('');
  const [localPortDraft, setLocalPortDraft] = useState('');
  const [portBusy, setPortBusy] = useState(false);
  const [portError, setPortError] = useState<string | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncError, setSyncError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [syncConcurrency, setSyncConcurrency] = useState<number>(() => {
    try {
      const raw = Number.parseInt(
        window.localStorage.getItem('tobi.desktop.sandboxSyncConcurrency.v1') ?? '',
        10,
      );
      if (Number.isInteger(raw) && raw >= 1 && raw <= 32) return raw;
    } catch {
      /* ignore storage errors */
    }
    return sandboxSync?.concurrency ?? 8;
  });

  const fetchMetrics = useCallback(async () => {
    if (!threadId) return;
    const seq = ++reqSeqRef.current;
    setMetricsLoading(true);
    try {
      const res = await client.call('sandbox.metrics', { thread_id: threadId });
      if (seq !== reqSeqRef.current) return;
      setMetrics(res);
      setMetricsError(null);
      if (res.cpu_percent !== null) {
        setCpuHistory((prev) => [...prev.slice(-(MAX_HISTORY - 1)), res.cpu_percent as number]);
      }
      if (res.mem_percent !== null) {
        setMemHistory((prev) => [...prev.slice(-(MAX_HISTORY - 1)), res.mem_percent as number]);
      }
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setMetricsError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === reqSeqRef.current) {
        setMetricsLoading(false);
      }
    }
  }, [client, threadId]);

  useEffect(() => {
    setMetrics(null);
    setCpuHistory([]);
    setMemHistory([]);
    void fetchMetrics();
  }, [fetchMetrics, threadId]);

  useEffect(() => {
    if (!livePolling || sandboxStatus?.state === 'suspended') return;
    const timer = window.setInterval(() => {
      void fetchMetrics();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [fetchMetrics, livePolling, sandboxStatus?.state]);

  const handleChangeSyncConcurrency = (nextVal: number) => {
    const clamped = Math.max(1, Math.min(32, nextVal));
    setSyncConcurrency(clamped);
    try {
      window.localStorage.setItem('tobi.desktop.sandboxSyncConcurrency.v1', String(clamped));
    } catch {
      /* ignore storage errors */
    }
  };

  const showPortSection =
    Boolean(sandboxStatus?.supports_port_forward) || sandboxPorts.length > 0;
  const showFileSyncSection =
    Boolean(sandboxStatus?.supports_file_sync) || sandboxStatus?.fs_mode === 'proxied';
  const isWatching = Boolean(sandboxSync?.watch && sandboxSync?.state === 'watching');

  const handleToggleFileSync = async () => {
    setSyncBusy(true);
    setSyncError(null);
    try {
      if (isWatching) {
        await client.call('sandbox.sync.stop', {
          thread_id: threadId,
          sync_id: sandboxSync?.sync_id || undefined,
        });
        await onReloadSandboxSync?.();
      } else {
        const next = await client.call('sandbox.sync.start', {
          thread_id: threadId,
          direction: 'bidirectional',
          watch: true,
          concurrency: syncConcurrency,
        });
        onSetSandboxSync?.(next);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setSyncError(t('workbench.fileSyncFailed', { error: msg }));
    } finally {
      setSyncBusy(false);
    }
  };

  const handleSyncNow = async () => {
    setSyncBusy(true);
    setSyncError(null);
    try {
      const next = await client.call('sandbox.sync.now', {
        thread_id: threadId,
        sync_id: sandboxSync?.sync_id || undefined,
        concurrency: syncConcurrency,
      });
      onSetSandboxSync?.(next);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setSyncError(t('workbench.fileSyncFailed', { error: msg }));
    } finally {
      setSyncBusy(false);
    }
  };

  const handleForwardPort = async (e: React.FormEvent) => {
    e.preventDefault();
    const remotePort = Number.parseInt(remotePortDraft.trim(), 10);
    if (!Number.isInteger(remotePort) || remotePort < 1 || remotePort > 65535) {
      setPortError(t('workbench.portForwardFailed', { error: '1-65535' }));
      return;
    }
    const localTrimmed = localPortDraft.trim();
    let localPort: number | undefined;
    if (localTrimmed) {
      const parsedLocal = Number.parseInt(localTrimmed, 10);
      if (!Number.isInteger(parsedLocal) || parsedLocal < 1 || parsedLocal > 65535) {
        setPortError(t('workbench.portForwardFailed', { error: '1-65535' }));
        return;
      }
      localPort = parsedLocal;
    }
    setPortBusy(true);
    setPortError(null);
    try {
      await client.call('sandbox.port.forward', {
        thread_id: threadId,
        remote_port: remotePort,
        local_port: localPort,
      });
      setRemotePortDraft('');
      setLocalPortDraft('');
      await onReloadSandboxPorts?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setPortError(t('workbench.portForwardFailed', { error: msg }));
    } finally {
      setPortBusy(false);
    }
  };

  const handleUnforwardPort = async (forwardId: string) => {
    setPortBusy(true);
    setPortError(null);
    try {
      await client.call('sandbox.port.unforward', {
        thread_id: threadId,
        forward_id: forwardId,
      });
      await onReloadSandboxPorts?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setPortError(t('workbench.portForwardFailed', { error: msg }));
    } finally {
      setPortBusy(false);
    }
  };

  return (
    <ScrollArea
      axis="y"
      noEndClearance
      viewportRole="tabpanel"
      viewportAriaLabel="Sandbox"
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="flex min-h-0 flex-1 flex-col bg-surface-container-lowest p-gutter-md gap-gutter-md"
    >
      {/* Performance Metrics Card */}
      <section className="flex flex-col gap-3 rounded-xl border border-hairline/70 bg-surface-container-low/70 p-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Icon name="monitoring" size={16} className="text-primary" />
            <span className="font-label text-label-md font-medium text-on-surface">
              {t('workbench.sandboxMetricsTitle')}
            </span>
          </div>
          <div className="flex items-center gap-1">
            <Button
              variant={livePolling ? 'secondary' : 'ghost'}
              size="sm"
              onClick={() => setLivePolling((v) => !v)}
            >
              {livePolling ? t('workbench.sandboxLiveOn') : t('workbench.sandboxLivePaused')}
            </Button>
            <IconButton
              icon="refresh"
              label={t('workbench.sandboxRefreshMetrics')}
              onClick={() => void fetchMetrics()}
              disabled={metricsLoading}
            />
          </div>
        </div>

        {metricsError && (
          <span className="font-body text-body-sm text-error">{metricsError}</span>
        )}

        <div className="grid grid-cols-2 gap-2">
          {/* CPU */}
          <div className="flex flex-col gap-2 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            <div className="flex items-baseline justify-between gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">CPU</span>
              <span className="font-code text-code-sm font-semibold text-on-surface tabular-nums">
                {metrics?.cpu_percent !== null && metrics?.cpu_percent !== undefined
                  ? `${metrics.cpu_percent.toFixed(1)}%`
                  : '—'}
              </span>
            </div>
            <MiniSparkline values={cpuHistory} colorClass="text-primary" />
            <div className="flex items-center justify-between gap-1 font-code text-label-sm text-on-surface-variant tabular-nums">
              <span>
                {metrics?.cpu_count ? `${metrics.cpu_count} vCPU` : '—'}
              </span>
              {metrics?.load_avg && metrics.load_avg.length >= 1 && (
                <span>{`load ${metrics.load_avg[0].toFixed(2)}`}</span>
              )}
            </div>
          </div>

          {/* Memory */}
          <div className="flex flex-col gap-2 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            <div className="flex items-baseline justify-between gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('workbench.sandboxMemory')}
              </span>
              <span className="font-code text-code-sm font-semibold text-on-surface tabular-nums">
                {metrics?.mem_percent !== null && metrics?.mem_percent !== undefined
                  ? `${metrics.mem_percent.toFixed(1)}%`
                  : '—'}
              </span>
            </div>
            <MiniSparkline values={memHistory} colorClass="text-success" />
            <div className="truncate font-code text-label-sm text-on-surface-variant tabular-nums">
              {metrics?.mem_total_bytes
                ? `${formatBytes(metrics.mem_used_bytes)} / ${formatBytes(metrics.mem_total_bytes)}`
                : '—'}
            </div>
          </div>
        </div>

        {/* Disk Bar */}
        <div className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.sandboxDisk')}
            </span>
            <span className="font-code text-label-sm text-on-surface tabular-nums">
              {metrics?.disk_total_bytes
                ? `${formatBytes(metrics.disk_used_bytes)} / ${formatBytes(metrics.disk_total_bytes)} (${metrics.disk_percent?.toFixed(1) ?? '—'}%)`
                : '—'}
            </span>
          </div>
          <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container">
            <div
              className={cx('h-full rounded-full transition-all', barColorClass(metrics?.disk_percent ?? null))}
              style={{ width: `${Math.max(0, Math.min(100, metrics?.disk_percent ?? 0))}%` }}
            />
          </div>
        </div>

        {/* RTT / Uptime / Processes */}
        <div className="grid grid-cols-3 gap-2">
          <div className="flex flex-col rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            <span className="font-label text-label-sm text-on-surface-variant">RTT</span>
            <span className="font-code text-code-sm font-medium text-on-surface tabular-nums">
              {metrics ? `${Math.round(metrics.probe_latency_ms)} ms` : '—'}
            </span>
          </div>
          <div className="flex flex-col rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.sandboxUptime')}
            </span>
            <span className="font-code text-code-sm font-medium text-on-surface tabular-nums">
              {formatUptime(metrics?.uptime_s ?? null)}
            </span>
          </div>
          <div className="flex flex-col rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.sandboxProcesses')}
            </span>
            <span className="font-code text-code-sm font-medium text-on-surface tabular-nums">
              {metrics?.process_count !== null && metrics?.process_count !== undefined
                ? String(metrics.process_count)
                : '—'}
            </span>
          </div>
        </div>
      </section>

      {/* Session Controls + File Sync + Port Forwarding */}
      {sandboxStatus ? (
        <section className="flex flex-col gap-3 rounded-xl border border-hairline/70 bg-surface-container-low/70 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-label text-label-md font-medium text-on-surface">
              {t('workbench.sandboxSession')}
            </span>
            <div className="flex items-center gap-2">
              <Tag tone={sandboxStatus.state === 'ready' ? 'add' : 'neutral'}>
                {sandboxStatus.state}
              </Tag>
              {sandboxStatus.state === 'ready' && (
                <Button
                  variant="ghost"
                  size="sm"
                  loading={sandboxBusy}
                  onClick={() => {
                    onSetSandboxBusy(true);
                    void client
                      .call('sandbox.session.suspend', { thread_id: threadId })
                      .then((next) => onSetSandboxStatus(next))
                      .finally(() => onSetSandboxBusy(false));
                  }}
                >
                  {t('workbench.suspend')}
                </Button>
              )}
              {sandboxStatus.state === 'suspended' && (
                <Button
                  variant="primary"
                  size="sm"
                  loading={sandboxBusy}
                  onClick={() => {
                    onSetSandboxBusy(true);
                    void client
                      .call('sandbox.session.resume', { thread_id: threadId })
                      .then((next) => {
                        onSetSandboxStatus(next);
                        void fetchMetrics();
                      })
                      .finally(() => onSetSandboxBusy(false));
                  }}
                >
                  {t('workbench.resume')}
                </Button>
              )}
            </div>
          </div>

          <PropertyGrid
            columns={2}
            items={[
              {
                key: 'backend',
                label: 'Backend',
                value: `${sandboxStatus.backend_id} (${sandboxStatus.fs_mode})`,
                mono: true,
              },
              {
                key: 'session',
                label: 'Session',
                value: (
                  <MiddleTruncate
                    text={sandboxStatus.session_id}
                    mode="id"
                    className="max-w-full"
                  />
                ),
                mono: true,
              },
            ]}
          />

          {showFileSyncSection && (
            <div className="flex flex-col gap-2 border-t border-hairline/70 pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('workbench.fileSync')}
                </span>
                <div className="flex items-center gap-1">
                  <Button
                    variant="ghost"
                    size="sm"
                    loading={syncBusy}
                    onClick={() => void handleSyncNow()}
                  >
                    {t('workbench.syncNow')}
                  </Button>
                  <Button
                    variant={isWatching ? 'secondary' : 'primary'}
                    size="sm"
                    loading={syncBusy}
                    onClick={() => void handleToggleFileSync()}
                  >
                    {isWatching ? t('workbench.stopSync') : t('workbench.startSync')}
                  </Button>
                </div>
              </div>
              <PropertyGrid
                columns={2}
                items={[
                  {
                    key: 'sync-state',
                    label: 'State',
                    value: `${sandboxSync?.state ?? 'idle'}${sandboxSync?.engine ? ` · ${sandboxSync.engine}` : ''}`,
                    mono: true,
                  },
                  {
                    key: 'sync-counts',
                    label: 'Transferred',
                    value: `↑${sandboxSync?.files_uploaded ?? 0} ↓${sandboxSync?.files_downloaded ?? 0}`,
                    mono: true,
                  },
                ]}
              />
              <div className="flex items-center justify-between gap-2">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('workbench.syncConcurrency')}
                </span>
                <div className="inline-flex items-center gap-1 rounded-md border border-hairline bg-surface-container-low p-1">
                  {[1, 4, 8, 16, 32].map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => handleChangeSyncConcurrency(n)}
                      className={
                        syncConcurrency === n
                          ? 'rounded bg-surface-container-lowest px-2 py-0 font-code text-code-sm font-medium text-on-surface shadow-sm'
                          : 'rounded px-2 py-0 font-code text-code-sm text-on-surface-variant hover:text-on-surface'
                      }
                    >
                      {n}x
                    </button>
                  ))}
                </div>
              </div>
              {syncError && (
                <span className="font-body text-body-sm text-error">{syncError}</span>
              )}
              {sandboxSync?.last_error && !syncError && (
                <span className="font-body text-body-sm text-error">
                  {sandboxSync.last_error}
                </span>
              )}
            </div>
          )}

          {showPortSection && (
            <div className="flex flex-col gap-2 border-t border-hairline/70 pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('workbench.forwardedPorts')}
                </span>
              </div>
              {sandboxStatus.supports_port_forward && (
                <form onSubmit={(e) => void handleForwardPort(e)} className="flex items-center gap-1">
                  <input
                    type="number"
                    min={1}
                    max={65535}
                    value={remotePortDraft}
                    onChange={(e) => setRemotePortDraft(e.target.value)}
                    placeholder={t('workbench.remotePortPlaceholder')}
                    aria-label={t('workbench.remotePortPlaceholder')}
                    className="w-24 rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                  />
                  <input
                    type="number"
                    min={1}
                    max={65535}
                    value={localPortDraft}
                    onChange={(e) => setLocalPortDraft(e.target.value)}
                    placeholder={t('workbench.localPortPlaceholder')}
                    aria-label={t('workbench.localPortPlaceholder')}
                    className="min-w-0 flex-1 rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                  />
                  <Button type="submit" variant="secondary" size="sm" loading={portBusy}>
                    {t('workbench.forwardPort')}
                  </Button>
                </form>
              )}
              {portError && (
                <span className="font-body text-body-sm text-error">{portError}</span>
              )}
              {sandboxPorts.length === 0 ? (
                <EmptyState size="row" title={t('workbench.noForwardedPorts')} />
              ) : (
                <ul className="flex flex-col divide-y divide-hairline/60">
                  {sandboxPorts.map((p) => {
                    const targetUrl =
                      p.local_url ||
                      p.preview_url ||
                      `${p.protocol}://${p.local_host}:${p.local_port ?? p.remote_port}`;
                    const canOpenBrowser =
                      Boolean(onOpenUrlInBrowser) && /^https?:\/\//i.test(targetUrl);
                    return (
                      <li
                        key={p.forward_id}
                        className="flex items-center justify-between gap-2 py-1"
                      >
                        <div className="flex min-w-0 flex-1 items-center gap-2">
                          <span className="shrink-0 font-code text-code-sm font-medium text-on-surface tabular-nums">
                            :{p.remote_port}
                          </span>
                          <MiddleTruncate
                            text={targetUrl}
                            mode="id"
                            tailChars={14}
                            className="min-w-0 flex-1 font-code text-code-sm text-on-surface-variant"
                          />
                          {p.label && (
                            <span className="shrink-0 rounded bg-surface-container px-1 py-0 font-label text-label-sm text-on-surface-variant">
                              {p.label}
                            </span>
                          )}
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          {canOpenBrowser && (
                            <IconButton
                              icon="open_in_new"
                              label={t('workbench.openInBrowser')}
                              onClick={() => onOpenUrlInBrowser?.(targetUrl)}
                            />
                          )}
                          <IconButton
                            icon={copiedId === p.forward_id ? 'check' : 'content_copy'}
                            label={
                              copiedId === p.forward_id
                                ? t('workbench.copied')
                                : t('workbench.copy')
                            }
                            onClick={() => {
                              void navigator.clipboard?.writeText(targetUrl);
                              setCopiedId(p.forward_id);
                              setTimeout(() => {
                                setCopiedId((cur) => (cur === p.forward_id ? null : cur));
                              }, 1500);
                            }}
                          />
                          <IconButton
                            icon="close"
                            label={t('workbench.stopForward')}
                            onClick={() => void handleUnforwardPort(p.forward_id)}
                          />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          )}
        </section>
      ) : (
        <EmptyState
          icon="deployed_code"
          title={t('workbench.sandboxEmptyTitle')}
          description={t('workbench.sandboxEmptyDesc')}
        />
      )}

      {/* Environment & Tier-3 Base Status */}
      <SandboxEnvCard env={sandboxEnv} workspaceRoot={workspaceRoot} />

      {/* Snapshots & Fork / Scale */}
      <SandboxSnapshotsPanel
        client={client}
        threadId={threadId}
        workspaceRoot={workspaceRoot}
        backendId={envBackendId}
        capabilities={envCapabilities}
        onChanged={() => void sandboxEnv.refresh()}
      />

      {/* Tier-3 Dependency Package Manager */}
      <SandboxPackagesPanel
        client={client}
        workspaceRoot={workspaceRoot}
        backendId={envBackendId}
        capabilities={envCapabilities}
        onChanged={() => void sandboxEnv.refresh()}
      />

      {/* Tier-2 Artifacts */}
      <SandboxArtifactsPanel
        client={client}
        threadId={threadId}
        capabilities={envCapabilities}
        artifacts={envArtifacts}
      />
    </ScrollArea>
  );
});
