/**
 * AutomationsSettingsSection — OS background automation daemon lifecycle
 * card (install, start, stop, uninstall, status metadata) inside Settings.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { DaemonStatus } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, IconButton, Tag, useFeedback } from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type TranslateFn = ReturnType<typeof useI18n>['t'];
type DaemonAction = 'install' | 'uninstall' | 'start' | 'stop';

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/** Format a concise human-readable summary of the OS daemon state. */
export function formatDaemonStateText(status: DaemonStatus, t: TranslateFn): string {
  const pid = status.pid ? ` · PID ${status.pid}` : '';
  if (status.installed && status.running) {
    return t('automations.daemonInstalledRunning', { platform: status.platform, pid });
  }
  if (status.installed && !status.running) {
    return t('automations.daemonStopped', { platform: status.platform });
  }
  if (!status.installed && status.running) {
    return t('automations.daemonEmbeddedRunning', { platform: status.platform, pid });
  }
  return t('automations.daemonNotInstalled', { platform: status.platform });
}

function resolveDaemonDescription(status: DaemonStatus | null, t: TranslateFn): string {
  if (!status) return t('automations.daemonDescNotInstalled');
  if (status.installed && status.running) return t('automations.daemonDescInstalledRunning');
  if (status.installed && !status.running) return t('automations.daemonDescStopped');
  if (!status.installed && status.running) return t('automations.daemonDescEmbeddedRunning');
  return t('automations.daemonDescNotInstalled');
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the background daemon status and lifecycle action controls. */
export function AutomationsSettingsSection({
  client,
  onNotice,
}: {
  client: TobiRpcClient;
  onNotice: (msg: string | null) => void;
}) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [status, setStatus] = useState<DaemonStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const next = await client.call('daemon.status', {});
      setStatus(next);
    } catch {
      setStatus(null);
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const handleAction = useCallback(
    async (action: DaemonAction) => {
      setBusy(true);
      try {
        const next =
          action === 'install'
            ? await client.call('daemon.install', { auto_start: true })
            : action === 'uninstall'
              ? await client.call('daemon.uninstall', {})
              : action === 'start'
                ? await client.call('daemon.start', {})
                : await client.call('daemon.stop', {});
        setStatus(next);
        toast(t('automations.daemonActionSuccess', { state: formatDaemonStateText(next, t) }));
      } catch (e) {
        onNotice(
          t('automations.daemonActionFailed', { error: e instanceof Error ? e.message : String(e) }),
        );
      } finally {
        setBusy(false);
      }
    },
    [client, onNotice, t, toast],
  );

  const installed = Boolean(status?.installed);
  const running = Boolean(status?.running);
  const stateText = status ? formatDaemonStateText(status, t) : '—';
  const descText = resolveDaemonDescription(status, t);

  return (
    <section className="flex flex-col gap-gutter-sm rounded-xl border border-hairline bg-surface-container-low/50 p-gutter-md">
      <div className="flex flex-wrap items-start justify-between gap-gutter-md">
        <div className="flex min-w-0 flex-1 flex-col gap-gutter-2xs">
          <div className="flex flex-wrap items-center gap-gutter-xs">
            <Icon
              name={running ? 'podcasts' : 'schedule_send'}
              size={16}
              className={installed && running ? 'text-diff-add' : 'text-on-surface-variant'}
            />
            <h2 className="font-title text-title-sm text-on-surface">
              {t('automations.daemonLabel')}
            </h2>
            <span className="font-body text-body-sm text-on-surface-variant">{stateText}</span>
            {status?.scheduler_leader && (
              <Tag tone="add">{t('automations.daemonLeader')}</Tag>
            )}
          </div>
          <p className="font-body text-body-sm text-on-surface-variant">{descText}</p>
        </div>

        <div className="flex shrink-0 items-center gap-gutter-2xs">
          {status && (
            <>
              {!installed && !running && (
                <Button variant="primary" size="sm" loading={busy} onClick={() => void handleAction('install')}>
                  {t('automations.daemonInstall')}
                </Button>
              )}
              {!installed && running && (
                <Button variant="secondary" size="sm" loading={busy} onClick={() => void handleAction('install')}>
                  {t('automations.daemonInstallAutoStart')}
                </Button>
              )}
              {installed && running && (
                <Button variant="secondary" size="sm" loading={busy} onClick={() => void handleAction('stop')}>
                  {t('automations.daemonStop')}
                </Button>
              )}
              {installed && !running && (
                <Button variant="primary" size="sm" loading={busy} onClick={() => void handleAction('start')}>
                  {t('automations.daemonStart')}
                </Button>
              )}
              {installed && (
                <Button variant="ghost" size="sm" loading={busy} onClick={() => void handleAction('uninstall')}>
                  {t('automations.daemonUninstall')}
                </Button>
              )}
            </>
          )}
          <IconButton
            icon="refresh"
            label={t('automations.refresh')}
            size={15}
            spinning={loading}
            disabled={busy}
            onClick={() => void refresh().then(() => toast(t('common.refreshed')))}
          />
        </div>
      </div>

      {status && (
        <div className="grid grid-cols-[auto_1fr] gap-x-gutter-md gap-y-1 border-t border-hairline pt-gutter-xs">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('automations.daemonMetaService')}
          </span>
          <span className="truncate font-code text-code-sm text-on-surface">
            {status.service_name}
          </span>
          {status.server_url && (
            <>
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('automations.daemonMetaEndpoint')}
              </span>
              <span className="truncate font-code text-code-sm text-on-surface">
                {status.server_url}
              </span>
            </>
          )}
          {status.log_path && (
            <>
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('automations.daemonMetaLog')}
              </span>
              <span className="truncate font-code text-code-sm text-on-surface">
                {status.log_path}
              </span>
            </>
          )}
        </div>
      )}
    </section>
  );
}
