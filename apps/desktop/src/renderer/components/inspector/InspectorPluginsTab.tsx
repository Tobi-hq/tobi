/**
 * InspectorPluginsTab — displays active-thread plugins and MCP servers
 * inside the Inspector. Sandbox metrics, sync, and port forwarding live in
 * `InspectorSandboxTab`.
 */
import { memo } from 'react';
import type { InstalledPluginInfo } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  Button,
  DelayedSkeleton,
  EmptyState,
  ScrollArea,
} from '../ui';

export interface InspectorPluginsTabProps {
  loading: boolean;
  plugins: InstalledPluginInfo[];
  mcpServers: Record<string, unknown>[];
  onOpenPlugins?: () => void;
}

/** Render the active-thread plugins and MCP servers panel. */
export const InspectorPluginsTab = memo(function InspectorPluginsTab({
  loading,
  plugins,
  mcpServers,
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
