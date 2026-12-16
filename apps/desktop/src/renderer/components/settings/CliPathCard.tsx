/**
 * CliPathCard — macOS/Linux card inside Settings › Terminal Shell allowing the
 * user to symlink/remove the bundled `tobi` CLI command in PATH (`/usr/local/bin`
 * on macOS, `~/.local/bin` on Linux).
 */
import { useCallback, useEffect, useState } from 'react';
import type { CliPathStatus } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { Button, Tag, useFeedback } from '../ui';

/** Manage PATH symlink registration for the bundled `tobi` CLI on macOS/Linux. */
export function CliPathCard() {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [status, setStatus] = useState<CliPathStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    const fn = window.tobi?.getCliPathStatus;
    if (!fn) return undefined;
    void fn()
      .then((res) => {
        if (active) setStatus(res);
      })
      .catch(() => {
        if (active) setStatus(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const handleToggle = useCallback(async () => {
    if (busy || !status?.supported) return;
    const action = status.installed
      ? window.tobi?.uninstallCliFromPath
      : window.tobi?.installCliInPath;
    if (!action) return;
    setBusy(true);
    try {
      const res = await action();
      setStatus(res);
      if (res.cancelled) {
        toast(t('settings.cliPath.cancelledToast'), { tone: 'info' });
      } else if (!res.ok) {
        toast(t('settings.cliPath.failedToast', { error: res.error || 'unknown error' }), {
          tone: 'error',
        });
      } else if (res.installed) {
        toast(t('settings.cliPath.installedToast', { path: res.linkPath }), { tone: 'success' });
      } else {
        toast(t('settings.cliPath.uninstalledToast'), { tone: 'success' });
      }
    } catch (e) {
      toast(
        t('settings.cliPath.failedToast', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    } finally {
      setBusy(false);
    }
  }, [busy, status, t, toast]);

  if (!status?.supported) return null;

  return (
    <section className="flex flex-col gap-gutter-xs">
      <h2 className="font-label text-label-md text-on-surface-variant">
        {t('settings.cliPath.title')}
      </h2>

      <div className="flex flex-wrap items-center justify-between gap-rel-group rounded-xl border border-hairline bg-surface-container-lowest px-inset-md py-inset-sm">
        <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
          <div className="flex flex-wrap items-center gap-gutter-xs">
            <span className="font-body text-body-md text-on-surface">
              {t('settings.cliPath.label')}
            </span>
            <Tag tone={status.installed ? 'add' : 'neutral'}>
              {status.installed
                ? t('settings.cliPath.installedTag')
                : t('settings.cliPath.notInstalledTag')}
            </Tag>
          </div>
          <span className="font-body text-body-sm text-on-surface-variant">
            {status.installed
              ? t('settings.cliPath.installedHint', { path: status.linkPath })
              : t('settings.cliPath.notInstalledHint', { dir: status.targetDir })}
          </span>
        </div>

        <Button
          variant={status.installed ? 'secondary' : 'primary'}
          loading={busy}
          onClick={() => void handleToggle()}
        >
          {status.installed
            ? t('settings.cliPath.uninstallBtn')
            : t('settings.cliPath.installBtn')}
        </Button>
      </div>
    </section>
  );
}
