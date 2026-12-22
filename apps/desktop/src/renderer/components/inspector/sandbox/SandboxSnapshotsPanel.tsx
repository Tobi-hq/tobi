/**
 * SandboxSnapshotsPanel — saved snapshot list plus one-click Fork / Scale
 * (`sandbox.snapshot.*` and `sandbox.fork`). Controls are disabled whenever
 * the backend does not advertise the matching capability.
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../../rpc/client';
import type {
  SandboxEnvCapabilities,
  SandboxForkResult,
  SandboxForkWorkspaceMode,
  SandboxSnapshotInfo,
} from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { Button, Checkbox, EmptyState, Icon, IconButton, PropertyGrid, Tag } from '../../ui';
import { sandboxErrorMessage } from './utils';

export interface SandboxSnapshotsPanelProps {
  client: TobiRpcClient;
  threadId: string;
  workspaceRoot?: string;
  backendId?: string;
  capabilities: SandboxEnvCapabilities | null;
  onChanged?: () => void;
}

const SELECT_CLASS =
  'rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50';

export const SandboxSnapshotsPanel = memo(function SandboxSnapshotsPanel({
  client,
  threadId,
  workspaceRoot,
  backendId,
  capabilities,
  onChanged,
}: SandboxSnapshotsPanelProps) {
  const { t } = useI18n();
  const [snapshots, setSnapshots] = useState<SandboxSnapshotInfo[]>([]);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [snapshotName, setSnapshotName] = useState('');
  const [includeTier2, setIncludeTier2] = useState(true);
  const [snapshotBusy, setSnapshotBusy] = useState(false);
  const [snapshotNotice, setSnapshotNotice] = useState<string | null>(null);
  const [deleteBusyId, setDeleteBusyId] = useState<string | null>(null);

  const [forkSource, setForkSource] = useState('thread');
  const [forkCount, setForkCount] = useState('1');
  const [workspaceMode, setWorkspaceMode] = useState<SandboxForkWorkspaceMode>('worktree');
  const [relayArtifacts, setRelayArtifacts] = useState(false);
  const [forkBusy, setForkBusy] = useState(false);
  const [forkError, setForkError] = useState<string | null>(null);
  const [forkResult, setForkResult] = useState<SandboxForkResult | null>(null);

  const listSeqRef = useRef(0);
  const canSnapshots = Boolean(capabilities?.snapshots && backendId);
  const canFork = Boolean(capabilities?.fork);
  const canRelay = Boolean(capabilities?.artifact_relay);

  const loadSnapshots = useCallback(async () => {
    if (!canSnapshots || !backendId) {
      setSnapshots([]);
      return;
    }
    const seq = ++listSeqRef.current;
    setListLoading(true);
    try {
      const res = await client.call('sandbox.snapshot.list', {
        backend_id: backendId,
        workspace_root: workspaceRoot || undefined,
      });
      if (seq !== listSeqRef.current) return;
      setSnapshots(Array.isArray(res.snapshots) ? res.snapshots : []);
      setListError(null);
    } catch (err) {
      if (seq !== listSeqRef.current) return;
      setSnapshots([]);
      setListError(sandboxErrorMessage(err, t, 'workbench.sandboxSnapshotFailed'));
    } finally {
      if (seq === listSeqRef.current) setListLoading(false);
    }
  }, [backendId, canSnapshots, client, t, workspaceRoot]);

  useEffect(() => {
    setSnapshots([]);
    setListError(null);
    setSnapshotNotice(null);
    setForkResult(null);
    setForkError(null);
    setForkSource('thread');
    void loadSnapshots();
  }, [loadSnapshots]);

  useEffect(() => {
    if (forkSource === 'thread') return;
    const snapshotId = forkSource.slice('snapshot:'.length);
    if (!snapshots.some((snapshot) => snapshot.snapshot_id === snapshotId)) {
      setForkSource('thread');
    }
  }, [forkSource, snapshots]);

  const handleSaveSnapshot = async () => {
    const name = snapshotName.trim();
    if (!canSnapshots || !name) return;
    setSnapshotBusy(true);
    setSnapshotNotice(null);
    setListError(null);
    try {
      const res = await client.call('sandbox.snapshot.save', {
        thread_id: threadId,
        name,
        include_tier2: includeTier2,
      });
      setSnapshotName('');
      setSnapshotNotice(t('workbench.sandboxSnapshotSaved', { id: res.snapshot_id }));
      await loadSnapshots();
      onChanged?.();
    } catch (err) {
      setListError(sandboxErrorMessage(err, t, 'workbench.sandboxSnapshotFailed'));
    } finally {
      setSnapshotBusy(false);
    }
  };

  const handleDeleteSnapshot = async (snapshotId: string) => {
    if (!canSnapshots || !backendId) return;
    setDeleteBusyId(snapshotId);
    setListError(null);
    try {
      await client.call('sandbox.snapshot.delete', {
        backend_id: backendId,
        snapshot_id: snapshotId,
      });
      await loadSnapshots();
      onChanged?.();
    } catch (err) {
      setListError(sandboxErrorMessage(err, t, 'workbench.sandboxSnapshotFailed'));
    } finally {
      setDeleteBusyId(null);
    }
  };

  const handleFork = async () => {
    if (!canFork) return;
    const parsedCount = Number.parseInt(forkCount, 10);
    const count = Math.max(
      1,
      Math.min(8, Number.isFinite(parsedCount) ? parsedCount : 1),
    );
    setForkBusy(true);
    setForkError(null);
    setForkResult(null);
    try {
      const params =
        forkSource === 'thread'
          ? {
              source_thread_id: threadId,
              count,
              workspace_mode: workspaceMode,
              relay_artifacts: canRelay && relayArtifacts,
            }
          : {
              snapshot_id: forkSource.slice('snapshot:'.length),
              count,
              workspace_mode: workspaceMode,
              relay_artifacts: canRelay && relayArtifacts,
            };
      const res = await client.call('sandbox.fork', params);
      setForkResult(res);
    } catch (err) {
      setForkError(sandboxErrorMessage(err, t, 'workbench.sandboxForkFailed'));
    } finally {
      setForkBusy(false);
    }
  };

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-hairline/70 bg-surface-container-low/70 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Icon name="photo_library" size={16} className="text-primary" />
          <span className="font-label text-label-md font-medium text-on-surface">
            {t('workbench.sandboxSnapshotsTitle')}
          </span>
        </div>
        <IconButton
          icon="refresh"
          label={t('workbench.sandboxSnapshotsList')}
          onClick={() => void loadSnapshots()}
          disabled={!canSnapshots || listLoading}
        />
      </div>

      {!capabilities && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvLoadFirst')}
        </span>
      )}
      {capabilities && !capabilities.snapshots && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvCapabilitySnapshots')}
        </span>
      )}
      {capabilities && !capabilities.fork && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvCapabilityFork')}
        </span>
      )}
      {listError && <span className="font-body text-body-sm text-error">{listError}</span>}
      {snapshotNotice && (
        <span className="font-body text-body-sm text-success">{snapshotNotice}</span>
      )}

      <div className="flex flex-col gap-2">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('workbench.sandboxSnapshotsList')}
        </span>
        <div className="flex items-center gap-1">
          <input
            type="text"
            value={snapshotName}
            onChange={(e) => setSnapshotName(e.target.value)}
            placeholder={t('workbench.sandboxSnapshotNamePlaceholder')}
            aria-label={t('workbench.sandboxSnapshotNamePlaceholder')}
            disabled={!canSnapshots}
            className="min-w-0 flex-1 rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-body text-body-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50"
          />
          <Button
            variant="primary"
            size="sm"
            loading={snapshotBusy}
            disabled={!canSnapshots || !snapshotName.trim()}
            onClick={() => void handleSaveSnapshot()}
          >
            {t('workbench.sandboxSnapshotSave')}
          </Button>
        </div>
        <Checkbox
          checked={includeTier2}
          onChange={setIncludeTier2}
          disabled={!canSnapshots}
          label={t('workbench.sandboxSnapshotIncludeTier2')}
        />
        {snapshots.length === 0 ? (
          <EmptyState size="row" title={t('workbench.sandboxSnapshotsEmpty')} />
        ) : (
          <ul className="flex flex-col divide-y divide-hairline/60">
            {snapshots.map((snapshot) => (
              <li
                key={snapshot.snapshot_id}
                className="flex items-center justify-between gap-2 py-1"
              >
                <div className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate font-code text-code-sm text-on-surface">
                    {snapshot.name || snapshot.snapshot_id}
                  </span>
                  <span className="truncate font-code text-label-sm text-on-surface-variant">
                    {snapshot.snapshot_id}
                    {snapshot.env_hash ? ` · ${snapshot.env_hash}` : ''}
                    {snapshot.includes_tier2 ? ' · tier2' : ''}
                  </span>
                </div>
                <Button
                  variant="ghost"
                  size="sm"
                  loading={deleteBusyId === snapshot.snapshot_id}
                  disabled={!canSnapshots}
                  onClick={() => void handleDeleteSnapshot(snapshot.snapshot_id)}
                >
                  {t('workbench.sandboxSnapshotDelete')}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="flex flex-col gap-2 border-t border-hairline/70 pt-3">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('workbench.sandboxForkTitle')}
        </span>
        <PropertyGrid
          columns={2}
          items={[
            {
              key: 'fork-source',
              label: t('workbench.sandboxForkSource'),
              value: (
                <select
                  aria-label={t('workbench.sandboxForkSource')}
                  className={SELECT_CLASS}
                  value={forkSource}
                  disabled={!canFork}
                  onChange={(e) => setForkSource(e.target.value)}
                >
                  <option value="thread">{t('workbench.sandboxForkSourceThread')}</option>
                  {snapshots.map((snapshot) => (
                    <option key={snapshot.snapshot_id} value={`snapshot:${snapshot.snapshot_id}`}>
                      {snapshot.name || snapshot.snapshot_id}
                    </option>
                  ))}
                </select>
              ),
            },
            {
              key: 'fork-mode',
              label: t('workbench.sandboxForkMode'),
              value: (
                <select
                  aria-label={t('workbench.sandboxForkMode')}
                  className={SELECT_CLASS}
                  value={workspaceMode}
                  disabled={!canFork}
                  onChange={(e) =>
                    setWorkspaceMode(e.target.value as SandboxForkWorkspaceMode)
                  }
                >
                  <option value="worktree">{t('workbench.sandboxForkModeWorktree')}</option>
                  <option value="readonly">{t('workbench.sandboxForkModeReadonly')}</option>
                </select>
              ),
            },
            {
              key: 'fork-count',
              label: t('workbench.sandboxForkCount'),
              value: (
                <input
                  type="number"
                  min={1}
                  max={8}
                  aria-label={t('workbench.sandboxForkCount')}
                  value={forkCount}
                  disabled={!canFork}
                  onChange={(e) => setForkCount(e.target.value)}
                  className="w-24 rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50"
                />
              ),
            },
          ]}
        />
        <Checkbox
          checked={relayArtifacts && canRelay}
          onChange={setRelayArtifacts}
          disabled={!canFork || !canRelay}
          label={t('workbench.sandboxForkRelay')}
        />
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            loading={forkBusy}
            disabled={!canFork}
            onClick={() => void handleFork()}
          >
            {t('workbench.sandboxForkAction')}
          </Button>
          {forkResult && (
            <Tag tone="add">
              {t('workbench.sandboxForkInstances')}: {forkResult.instances.length}
            </Tag>
          )}
        </div>
        {forkError && (
          <span className="font-body text-body-sm text-error">{forkError}</span>
        )}
        {forkResult && (
          <div className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            {forkResult.relay_id && (
              <span className="font-code text-label-sm text-on-surface-variant">
                {t('workbench.sandboxForkRelayId')}: {forkResult.relay_id}
              </span>
            )}
            {forkResult.instances.length === 0 ? (
              <span className="font-body text-body-sm text-on-surface-variant">
                {t('workbench.sandboxForkEmpty')}
              </span>
            ) : (
              <ul className="flex flex-col gap-1 font-code text-code-sm text-on-surface">
                {forkResult.instances.map((instance, idx) => (
                  <li key={instance.instance_id || idx} className="truncate">
                    {instance.instance_id || `#${idx + 1}`}
                    {instance.workspace_mode ? ` · ${instance.workspace_mode}` : ''}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </section>
  );
});
