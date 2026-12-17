/**
 * InspectorPluginsTab — displays active-thread plugins, MCP servers, and
 * sandbox session suspend/resume controls inside the Inspector.
 */
import { memo } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { InstalledPluginInfo, SandboxSessionStatus } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, DelayedSkeleton, EmptyState, ScrollArea } from '../ui';

export interface InspectorPluginsTabProps {
  client: TobiRpcClient;
  threadId: string;
  loading: boolean;
  plugins: InstalledPluginInfo[];
  mcpServers: Record<string, unknown>[];
  sandboxStatus: SandboxSessionStatus | null;
  sandboxBusy: boolean;
  onSetSandboxBusy: (busy: boolean) => void;
  onSetSandboxStatus: (next: SandboxSessionStatus) => void;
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
  sandboxBusy,
  onSetSandboxBusy,
  onSetSandboxStatus,
  onOpenPlugins,
}: InspectorPluginsTabProps) {
  const { t } = useI18n();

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
        <section className="flex flex-col gap-2 rounded-lg border border-hairline bg-surface-container-low/60 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.sandboxSession')}
            </span>
            <span className="font-code text-code-sm text-on-surface">
              {sandboxStatus.backend_id} · {sandboxStatus.state}
            </span>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="font-code text-code-sm text-on-surface-variant truncate">
              {sandboxStatus.fs_mode} · {sandboxStatus.session_id}
            </span>
            <div className="flex items-center gap-1">
              {sandboxStatus.state === 'ready' && (
                <Button
                  variant="secondary"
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
