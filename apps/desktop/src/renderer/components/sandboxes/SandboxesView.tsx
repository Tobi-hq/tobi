/**
 * SandboxesView — global cross-project Sandbox Control Center (pure RPC).
 *
 * Aggregates all active/suspended thread sandboxes, spawned OCI fork instances,
 * discovered `.tobi/env.yaml` environments, snapshots, and global GC controls.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { SandboxGlobalListResult } from '../../../rpc/protocol/methodsPlatform';
import { useI18n } from '../../i18n';
import {
  Button,
  EmptyState,
  Icon,
  ScrollArea,
  Tag,
  useFeedback,
} from '../ui';

export interface SandboxesViewProps {
  client: TobiRpcClient;
  onOpenThread: (threadId: string) => void;
}

export function SandboxesView({ client, onOpenThread }: SandboxesViewProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [data, setData] = useState<SandboxGlobalListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await client.call('sandbox.global.list', { include_snapshots: true });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleGlobalGc = useCallback(async () => {
    setBusyId('gc');
    try {
      const res = await client.call('sandbox.env.gc', {
        backend_id: 'sandbox-oci',
        prune_orphans: true,
      });
      const removed =
        (res.removed_images?.length ?? 0) +
        (res.removed_containers?.length ?? 0) +
        (res.removed_volumes?.length ?? 0);
      toast(t('sandboxes.gcDone', { count: removed }));
      await load();
    } catch (err) {
      toast(err instanceof Error ? err.message : String(err), { tone: 'error' });
    } finally {
      setBusyId(null);
    }
  }, [client, load, t, toast]);

  const handleDestroyFork = useCallback(
    async (instanceId: string, backendId?: string) => {
      setBusyId(`fork:${instanceId}`);
      try {
        await client.call('sandbox.fork.destroy', {
          instance_id: instanceId,
          backend_id: backendId || 'sandbox-oci',
        });
        toast(t('sandboxes.forkDestroyed', { id: instanceId }));
        await load();
      } catch (err) {
        toast(err instanceof Error ? err.message : String(err), { tone: 'error' });
      } finally {
        setBusyId(null);
      }
    },
    [client, load, t, toast],
  );

  const runtime = data?.runtime;
  const sessions = data?.sessions ?? [];
  const forks = data?.forks ?? [];
  const environments = data?.environments ?? [];
  const snapshots = data?.snapshots ?? [];

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-surface-container-lowest">
      <header className="flex shrink-0 items-center justify-between gap-rel-sibling border-b border-outline-variant/60 px-inset-lg py-inset-md">
        <div className="flex min-w-0 flex-col gap-rel-tight">
          <div className="flex items-center gap-rel-related">
            <Icon name="deployed_code" size={20} className="text-primary" />
            <h1 className="font-title text-title-md text-on-surface">{t('sandboxes.title')}</h1>
            {runtime && (
              <Tag tone={runtime.available ? 'add' : 'del'}>
                {runtime.available
                  ? `${runtime.engine ?? 'oci'}${runtime.version ? ` ${runtime.version}` : ''}`
                  : t('sandboxes.runtimeUnavailable')}
              </Tag>
            )}
          </div>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('sandboxes.subtitle')}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-rel-related">
          <Button
            variant="secondary"
            size="sm"
            loading={busyId === 'gc'}
            onClick={() => void handleGlobalGc()}
          >
            {t('sandboxes.runGc')}
          </Button>
          <Button variant="ghost" size="sm" loading={loading} onClick={() => void load()}>
            {t('sandboxes.refresh')}
          </Button>
        </div>
      </header>

      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex flex-col gap-gutter-md p-inset-lg"
      >
        {error && (
          <div className="rounded-lg border border-error/40 bg-error-container/50 p-inset-md font-body text-body-sm text-on-error-container">
            {error}
          </div>
        )}

        {/* Active / Suspended Thread Sandboxes */}
        <section className="flex flex-col gap-rel-related">
          <div className="flex items-center justify-between">
            <h2 className="font-title text-title-sm text-on-surface">
              {t('sandboxes.sessionsTitle')} ({sessions.length})
            </h2>
          </div>
          {sessions.length === 0 ? (
            <EmptyState
              icon="deployed_code"
              title={t('sandboxes.noSessions')}
              description={t('sandboxes.noSessionsHint')}
            />
          ) : (
            <div className="grid grid-cols-1 gap-rel-related md:grid-cols-2">
              {sessions.map((s) => (
                <div
                  key={s.thread_id}
                  className="flex flex-col gap-rel-tight rounded-xl border border-outline-variant/60 bg-surface-container-low p-inset-md"
                >
                  <div className="flex items-center justify-between gap-rel-related">
                    <span className="truncate font-title text-body-md text-on-surface">
                      {s.title || s.thread_id}
                    </span>
                    <div className="flex shrink-0 items-center gap-rel-tight">
                      <Tag tone={s.state === 'ready' ? 'add' : 'del'}>{s.state}</Tag>
                      <Tag>{s.backend_id}</Tag>
                    </div>
                  </div>
                  <span className="truncate font-code text-label-sm text-on-surface-variant">
                    {s.workspace_root || '—'}
                  </span>
                  <div className="mt-rel-tight flex items-center justify-between">
                    <span className="font-body text-label-sm text-on-surface-variant">
                      {s.policy}
                      {s.active_turn ? ` · ${t('sandboxes.running')}` : ''}
                    </span>
                    <Button variant="ghost" size="sm" onClick={() => onOpenThread(s.thread_id)}>
                      {t('sandboxes.openSession')}
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Active Forked Instances */}
        <section className="flex flex-col gap-rel-related">
          <h2 className="font-title text-title-sm text-on-surface">
            {t('sandboxes.forksTitle')} ({forks.length})
          </h2>
          {forks.length === 0 ? (
            <p className="font-body text-body-sm text-on-surface-variant">
              {t('sandboxes.noForks')}
            </p>
          ) : (
            <div className="flex flex-col gap-rel-tight">
              {forks.map((f) => (
                <div
                  key={f.instance_id}
                  className="flex items-center justify-between gap-rel-related rounded-xl border border-outline-variant/60 bg-surface-container-low p-inset-md"
                >
                  <div className="flex min-w-0 flex-col gap-rel-tight">
                    <div className="flex items-center gap-rel-tight">
                      <span className="font-code text-body-sm text-on-surface">
                        {f.instance_id}
                      </span>
                      <Tag>{f.mode || 'worktree'}</Tag>
                      {f.snapshot_id && <Tag tone="running">{f.snapshot_id}</Tag>}
                    </div>
                    <span className="truncate font-code text-label-sm text-on-surface-variant">
                      {f.workspace_root}
                    </span>
                  </div>
                  <Button
                    variant="danger"
                    size="sm"
                    loading={busyId === `fork:${f.instance_id}`}
                    onClick={() => void handleDestroyFork(f.instance_id, f.backend_id)}
                  >
                    {t('sandboxes.destroyFork')}
                  </Button>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Project Environments (.tobi/env.yaml) */}
        <section className="flex flex-col gap-rel-related">
          <h2 className="font-title text-title-sm text-on-surface">
            {t('sandboxes.environmentsTitle')} ({environments.length})
          </h2>
          {environments.length === 0 ? (
            <p className="font-body text-body-sm text-on-surface-variant">
              {t('sandboxes.noEnvironments')}
            </p>
          ) : (
            <div className="flex flex-col gap-rel-tight">
              {environments.map((env) => (
                <div
                  key={env.workspace_root}
                  className="flex items-center justify-between gap-rel-related rounded-xl border border-outline-variant/60 bg-surface-container-low p-inset-md"
                >
                  <div className="flex min-w-0 flex-col gap-rel-tight">
                    <div className="flex items-center gap-rel-tight">
                      <span className="font-title text-body-sm text-on-surface">
                        {env.env_id || 'env.yaml'}
                      </span>
                      <Tag tone={env.trusted ? 'add' : 'del'}>
                        {env.trust_state || (env.trusted ? 'trusted' : 'untrusted')}
                      </Tag>
                      {env.env_hash && <Tag>{env.env_hash}</Tag>}
                    </div>
                    <span className="truncate font-code text-label-sm text-on-surface-variant">
                      {env.workspace_root}
                    </span>
                  </div>
                  {env.base && (
                    <span className="shrink-0 font-code text-label-sm text-on-surface-variant">
                      {env.base}
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Snapshots */}
        {snapshots.length > 0 && (
          <section className="flex flex-col gap-rel-related">
            <h2 className="font-title text-title-sm text-on-surface">
              {t('sandboxes.snapshotsTitle')} ({snapshots.length})
            </h2>
            <div className="flex flex-col gap-rel-tight">
              {snapshots.map((snap) => (
                <div
                  key={`${snap.workspace_root}:${snap.snapshot_id}`}
                  className="flex items-center justify-between gap-rel-related rounded-xl border border-outline-variant/60 bg-surface-container-low p-inset-md"
                >
                  <div className="flex min-w-0 items-center gap-rel-tight">
                    <span className="font-code text-body-sm text-on-surface">
                      {snap.name || snap.snapshot_id}
                    </span>
                    {snap.kind && <Tag>{snap.kind}</Tag>}
                    {snap.env_hash && <Tag>{snap.env_hash}</Tag>}
                  </div>
                  <span className="truncate font-code text-label-sm text-on-surface-variant">
                    {snap.workspace_root}
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}
      </ScrollArea>
    </div>
  );
}
