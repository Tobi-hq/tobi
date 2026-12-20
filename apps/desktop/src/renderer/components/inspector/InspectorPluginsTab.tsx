/**
 * InspectorPluginsTab — displays active-thread plugins, MCP servers, and
 * sandbox session suspend/resume controls inside the Inspector.
 */
import { memo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  SandboxFileSyncStatus,
  SandboxPortForwardInfo,
  SandboxSessionStatus,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  Button,
  DelayedSkeleton,
  EmptyState,
  IconButton,
  MiddleTruncate,
  PropertyGrid,
  ScrollArea,
  Tag,
} from '../ui';

export interface InspectorPluginsTabProps {
  client: TobiRpcClient;
  threadId: string;
  loading: boolean;
  plugins: InstalledPluginInfo[];
  mcpServers: Record<string, unknown>[];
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
  onOpenPlugins?: () => void;
}

/** Render the active-thread plugins, MCP servers, and sandbox session panel. */
export const InspectorPluginsTab = memo(function InspectorPluginsTab({
  client,
  threadId,
  loading,
  plugins,
  mcpServers,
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
  onOpenPlugins,
}: InspectorPluginsTabProps) {
  const { t } = useI18n();
  const [remotePortDraft, setRemotePortDraft] = useState('');
  const [localPortDraft, setLocalPortDraft] = useState('');
  const [portBusy, setPortBusy] = useState(false);
  const [portError, setPortError] = useState<string | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncError, setSyncError] = useState<string | null>(null);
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

  const handleChangeSyncConcurrency = (nextVal: number) => {
    const clamped = Math.max(1, Math.min(32, nextVal));
    setSyncConcurrency(clamped);
    try {
      window.localStorage.setItem('tobi.desktop.sandboxSyncConcurrency.v1', String(clamped));
    } catch {
      /* ignore storage errors */
    }
  };
  const [copiedId, setCopiedId] = useState<string | null>(null);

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
      viewportAriaLabel="Plugins"
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="flex min-h-0 flex-1 flex-col bg-surface-container-lowest p-gutter-md gap-gutter-md"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.pluginsBanner')}
        </span>
        {onOpenPlugins && (
          <Button variant="secondary" size="sm" icon="extension" onClick={onOpenPlugins}>
            {t('workbench.managePlugins')}
          </Button>
        )}
      </div>

      {sandboxStatus && (
        <section className="flex flex-col gap-3 rounded-xl bg-surface-container-low/70 p-3">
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
                      .then((next) => onSetSandboxStatus(next))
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
      )}

      <DelayedSkeleton
        loading={loading && plugins.length === 0 && mcpServers.length === 0}
        rows={4}
        variant="list"
      />

      {!loading && plugins.length === 0 && mcpServers.length === 0 && (
        <EmptyState
          icon="extension"
          title={t('workbench.noPluginsTitle')}
          description={t('workbench.noPluginsDesc')}
        />
      )}

      {plugins.length > 0 && (
        <section className="flex flex-col gap-2">
          <h3 className="font-label text-label-sm text-on-surface-variant">
            {t('plugins.title')}
          </h3>
          <ul className="flex flex-col gap-1">
            {plugins.map((p, idx) => (
              <li
                key={String(p.plugin_id ?? p.name ?? p.id ?? idx)}
                className="flex items-center justify-between rounded-lg border border-hairline bg-surface-container-low/60 px-3 py-2"
              >
                <span className="font-label text-label-md text-on-surface">
                  {String(p.name ?? p.plugin_id ?? p.id ?? `Plugin ${idx + 1}`)}
                </span>
                <span className="font-code text-code-sm text-on-surface-variant">
                  {String(p.version ?? p.tier ?? 'active')}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {mcpServers.length > 0 && (
        <section className="flex flex-col gap-2">
          <h3 className="font-label text-label-sm text-on-surface-variant">
            {t('plugins.mcpSection')}
          </h3>
          <ul className="flex flex-col gap-1">
            {mcpServers.map((s, idx) => (
              <li
                key={String(s.name ?? s.id ?? idx)}
                className="flex items-center justify-between rounded-lg border border-hairline bg-surface-container-low/60 px-3 py-2"
              >
                <span className="font-label text-label-md text-on-surface">
                  {String(s.name ?? s.id ?? `MCP ${idx + 1}`)}
                </span>
                <span className="font-code text-code-sm text-on-surface-variant">
                  {String(s.transport ?? s.status ?? 'connected')}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </ScrollArea>
  );
});
