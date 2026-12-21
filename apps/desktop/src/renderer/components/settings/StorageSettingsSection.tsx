/**
 * StorageSettingsSection — Settings -> Storage tab showing disk usage across
 * `~/.tobi` via Pure-RPC (`storage.inspect` / `storage.clean`) with a segmented
 * breakdown bar and safe targeted cleanup actions.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  StorageCategoryId,
  StorageCategoryInfo,
  StorageCleanTarget,
  StorageInspectResult,
} from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { Button, Icon, cx } from '../ui';

const CATEGORY_VISUALS: Record<
  StorageCategoryId,
  { icon: string; barClass: string; dotClass: string }
> = {
  orphan_sessions: {
    icon: 'delete_sweep',
    barClass: 'bg-rose-500/85',
    dotClass: 'bg-rose-500',
  },
  caches_logs: {
    icon: 'cached',
    barClass: 'bg-amber-500/85',
    dotClass: 'bg-amber-500',
  },
  archived_sessions: {
    icon: 'inventory_2',
    barClass: 'bg-orange-500/80',
    dotClass: 'bg-orange-500',
  },
  active_step_archives: {
    icon: 'history',
    barClass: 'bg-sky-500/85',
    dotClass: 'bg-sky-500',
  },
  active_attachments: {
    icon: 'attach_file',
    barClass: 'bg-indigo-500/85',
    dotClass: 'bg-indigo-500',
  },
  state_db: {
    icon: 'database',
    barClass: 'bg-emerald-500/85',
    dotClass: 'bg-emerald-500',
  },
  themes_assets: {
    icon: 'palette',
    barClass: 'bg-fuchsia-500/80',
    dotClass: 'bg-fuchsia-500',
  },
  plugins: {
    icon: 'extension',
    barClass: 'bg-violet-500/85',
    dotClass: 'bg-violet-500',
  },
  other: {
    icon: 'folder',
    barClass: 'bg-slate-400/80',
    dotClass: 'bg-slate-400',
  },
};

function formatBytes(bytes: number): string {
  const n = Math.max(0, Number(bytes) || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function StorageSettingsSection({
  client,
  onNotice,
}: {
  client: TobiRpcClient;
  onNotice: (msg: string | null) => void;
}) {
  const { t } = useI18n();
  const [snapshot, setSnapshot] = useState<StorageInspectResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [cleaningTarget, setCleaningTarget] = useState<string | null>(null);
  const [confirmTarget, setConfirmTarget] = useState<StorageCleanTarget | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const res = await client.call('storage.inspect', {});
      setSnapshot(res);
    } catch (err) {
      onNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [client, onNotice]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runClean = useCallback(
    async (targets: StorageCleanTarget[], busyKey: string) => {
      setCleaningTarget(busyKey);
      setConfirmTarget(null);
      try {
        const res = await client.call('storage.clean', { targets });
        setSnapshot(res.snapshot);
        if (res.errors.length > 0) {
          onNotice(
            t('settings.storage.cleanPartial' as MsgKey, {
              freed: formatBytes(res.freed_bytes),
              count: res.errors.length,
            }),
          );
        } else {
          onNotice(
            t('settings.storage.cleanSuccess' as MsgKey, {
              freed: formatBytes(res.freed_bytes),
              files: res.deleted_files,
            }),
          );
        }
      } catch (err) {
        onNotice(err instanceof Error ? err.message : String(err));
      } finally {
        setCleaningTarget(null);
      }
    },
    [client, onNotice, t],
  );

  const totalBytes = snapshot?.total_bytes ?? 0;
  const safeBytes = snapshot?.safe_reclaimable_bytes ?? 0;
  const categories = snapshot?.categories ?? [];
  const barSegments = categories.filter((c) => c.bytes > 0 && totalBytes > 0);
  const busy = cleaningTarget !== null;

  return (
    <div className="flex flex-col gap-6">
      <div className="rounded-xl border border-hairline bg-surface-container-low/60 p-4 flex flex-col gap-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex flex-col gap-1 min-w-0">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('settings.storage.totalUsed' as MsgKey)}
            </span>
            <div className="flex items-baseline gap-2">
              <span className="font-display text-2xl font-semibold tabular-nums text-on-surface">
                {loading && !snapshot ? '…' : formatBytes(totalBytes)}
              </span>
              {snapshot && (
                <span className="font-body text-body-sm text-on-surface-variant tabular-nums">
                  {t('settings.storage.fileCount' as MsgKey, { count: snapshot.total_files })}
                </span>
              )}
            </div>
            {snapshot?.root_path && (
              <span className="truncate font-code text-[11px] text-on-surface-variant/80">
                {snapshot.root_path}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              size="sm"
              variant="secondary"
              disabled={loading || busy}
              onClick={() => void refresh()}
            >
              <Icon name="refresh" size={15} spin={loading} />
              <span>{t('settings.storage.refresh' as MsgKey)}</span>
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={loading || busy || !snapshot}
              onClick={() =>
                void runClean(['orphan_sessions', 'caches_logs', 'vacuum_db'], '__safe_all__')
              }
            >
              <Icon
                name={cleaningTarget === '__safe_all__' ? 'progress_activity' : 'cleaning_services'}
                size={15}
                spin={cleaningTarget === '__safe_all__'}
              />
              <span>
                {safeBytes > 0
                  ? t('settings.storage.cleanSafeWithSize' as MsgKey, {
                      size: formatBytes(safeBytes),
                    })
                  : t('settings.storage.cleanSafe' as MsgKey)}
              </span>
            </Button>
          </div>
        </div>

        <div className="flex flex-col gap-2">
          <div className="flex h-3 w-full overflow-hidden rounded-full bg-surface-container">
            {barSegments.map((cat) => {
              const pct = Math.max(1.5, (cat.bytes / totalBytes) * 100);
              const vis = CATEGORY_VISUALS[cat.id];
              return (
                <div
                  key={cat.id}
                  style={{ width: `${pct}%` }}
                  title={`${t(`settings.storage.cat.${cat.id}.title` as MsgKey)}: ${formatBytes(cat.bytes)}`}
                  className={cx('h-full transition-all duration-300', vis.barClass)}
                />
              );
            })}
          </div>
          {barSegments.length > 0 && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              {barSegments.map((cat) => {
                const vis = CATEGORY_VISUALS[cat.id];
                return (
                  <span
                    key={cat.id}
                    className="inline-flex items-center gap-1 font-label text-[11px] text-on-surface-variant"
                  >
                    <span className={cx('h-2 w-2 rounded-full shrink-0', vis.dotClass)} />
                    <span>{t(`settings.storage.cat.${cat.id}.title` as MsgKey)}</span>
                    <span className="tabular-nums text-on-surface-variant/75">
                      {formatBytes(cat.bytes)}
                    </span>
                  </span>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <h3 className="font-label text-label-md text-on-surface">
            {t('settings.storage.breakdownTitle' as MsgKey)}
          </h3>
          <span className="font-body text-body-sm text-on-surface-variant">
            {t('settings.storage.safetyHint' as MsgKey)}
          </span>
        </div>

        <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-low/40 overflow-hidden">
          {categories.map((cat: StorageCategoryInfo) => {
            const vis = CATEGORY_VISUALS[cat.id];
            const action = cat.action;
            const isVacuum = action === 'vacuum_db';
            const isConfirming = action !== undefined && confirmTarget === action;
            const isRunningThis = action !== undefined && cleaningTarget === action;
            const canAct = Boolean(action && (isVacuum ? cat.bytes > 0 : cat.bytes > 0 || cat.file_count > 0));

            return (
              <div
                key={cat.id}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <div className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-surface-container text-on-surface-variant">
                    <Icon name={vis.icon} size={16} />
                  </div>
                  <div className="flex min-w-0 flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={cx('h-2 w-2 rounded-full shrink-0', vis.dotClass)} />
                      <span className="font-label text-label-md text-on-surface">
                        {t(`settings.storage.cat.${cat.id}.title` as MsgKey)}
                      </span>
                      {!cat.cleanable && (
                        <span className="rounded-full bg-surface-container px-2 py-0 leading-4 font-label text-[11px] text-on-surface-variant">
                          {t('settings.storage.protectedBadge' as MsgKey)}
                        </span>
                      )}
                    </div>
                    <span className="font-body text-body-sm text-on-surface-variant">
                      {t(`settings.storage.cat.${cat.id}.desc` as MsgKey)}
                    </span>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-3">
                  <div className="flex flex-col items-end">
                    <span className="font-label text-label-md tabular-nums text-on-surface">
                      {formatBytes(cat.bytes)}
                    </span>
                    <span className="font-body text-[11px] tabular-nums text-on-surface-variant">
                      {t('settings.storage.fileCount' as MsgKey, { count: cat.file_count })}
                    </span>
                  </div>

                  {action && (
                    <div className="flex items-center gap-1">
                      {isConfirming ? (
                        <>
                          <Button
                            size="sm"
                            variant="danger"
                            disabled={busy}
                            onClick={() => void runClean([action], action)}
                          >
                            {t('settings.storage.confirmClean' as MsgKey)}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={busy}
                            onClick={() => setConfirmTarget(null)}
                          >
                            {t('common.cancel')}
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy || !canAct}
                          onClick={() => {
                            if (cat.safe_auto) {
                              void runClean([action], action);
                            } else {
                              setConfirmTarget(action);
                            }
                          }}
                        >
                          {isRunningThis && <Icon name="progress_activity" size={14} spin />}
                          <span>
                            {isVacuum
                              ? t('settings.storage.compactDb' as MsgKey)
                              : t('settings.storage.cleanAction' as MsgKey)}
                          </span>
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
