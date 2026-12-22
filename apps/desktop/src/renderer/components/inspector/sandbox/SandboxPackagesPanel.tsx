/**
 * SandboxPackagesPanel — GUI package manager for tier-3 dependencies.
 * Lists detected toolchains via `sandbox.env.packages.list` and mutates them
 * via `sandbox.env.packages.mutate` (optionally rebuilding + GC'ing the base).
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../../rpc/client';
import type {
  SandboxEnvCapabilities,
  SandboxEnvPackagesMutateResult,
  SandboxPackageAction,
  SandboxPackageManagerInfo,
} from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { Button, Checkbox, EmptyState, Icon, IconButton } from '../../ui';
import { sandboxErrorMessage, splitList } from './utils';

export interface SandboxPackagesPanelProps {
  client: TobiRpcClient;
  workspaceRoot?: string;
  backendId?: string;
  capabilities: SandboxEnvCapabilities | null;
  onChanged?: () => void;
}

const SELECT_CLASS =
  'rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50';

export const SandboxPackagesPanel = memo(function SandboxPackagesPanel({
  client,
  workspaceRoot,
  backendId,
  capabilities,
  onChanged,
}: SandboxPackagesPanelProps) {
  const { t } = useI18n();
  const [managers, setManagers] = useState<SandboxPackageManagerInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [manager, setManager] = useState('');
  const [action, setAction] = useState<SandboxPackageAction>('add');
  const [packagesDraft, setPackagesDraft] = useState('');
  const [dev, setDev] = useState(false);
  const [rebuildBase, setRebuildBase] = useState(true);
  const [busy, setBusy] = useState(false);
  const [mutateError, setMutateError] = useState<string | null>(null);
  const [result, setResult] = useState<SandboxEnvPackagesMutateResult | null>(null);

  const seqRef = useRef(0);
  const canManage = Boolean(
    workspaceRoot && backendId && capabilities?.env_build,
  );

  const loadPackages = useCallback(async () => {
    if (!canManage || !workspaceRoot || !backendId) {
      setManagers([]);
      return;
    }
    const seq = ++seqRef.current;
    setLoading(true);
    try {
      const res = await client.call('sandbox.env.packages.list', {
        workspace_root: workspaceRoot,
        backend_id: backendId,
      });
      if (seq !== seqRef.current) return;
      const next = Array.isArray(res.managers) ? res.managers : [];
      setManagers(next);
      setListError(null);
      setManager((current) => {
        if (current && next.some((item) => item.manager === current)) return current;
        return next[0]?.manager ?? '';
      });
    } catch (err) {
      if (seq !== seqRef.current) return;
      setManagers([]);
      setListError(sandboxErrorMessage(err, t, 'workbench.sandboxPackagesFailed'));
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }, [backendId, canManage, client, t, workspaceRoot]);

  useEffect(() => {
    setManagers([]);
    setListError(null);
    setResult(null);
    setMutateError(null);
    setManager('');
    void loadPackages();
  }, [loadPackages]);

  const handleMutate = async () => {
    if (!canManage || !workspaceRoot || !backendId) return;
    const packages = splitList(packagesDraft);
    if (!manager || packages.length === 0) return;
    setBusy(true);
    setMutateError(null);
    setResult(null);
    try {
      const res = await client.call('sandbox.env.packages.mutate', {
        workspace_root: workspaceRoot,
        backend_id: backendId,
        manager,
        action,
        packages,
        dev,
        rebuild_base: rebuildBase,
      });
      setResult(res);
      setPackagesDraft('');
      await loadPackages();
      onChanged?.();
    } catch (err) {
      setMutateError(sandboxErrorMessage(err, t, 'workbench.sandboxPackagesFailed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-hairline/70 bg-surface-container-low/70 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Icon name="package_2" size={16} className="text-primary" />
          <span className="font-label text-label-md font-medium text-on-surface">
            {t('workbench.sandboxPackagesTitle')}
          </span>
        </div>
        <IconButton
          icon="refresh"
          label={t('workbench.sandboxPackagesRefresh')}
          onClick={() => void loadPackages()}
          disabled={!canManage || loading}
        />
      </div>

      {!capabilities && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvLoadFirst')}
        </span>
      )}
      {capabilities && !capabilities.env_build && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvCapabilityPackages')}
        </span>
      )}

      {loading && managers.length === 0 && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxPackagesLoading')}
        </span>
      )}
      {listError && <span className="font-body text-body-sm text-error">{listError}</span>}

      {!loading && managers.length === 0 && canManage && !listError && (
        <EmptyState size="row" title={t('workbench.sandboxPackagesEmpty')} />
      )}

      {managers.length > 0 && (
        <ul className="flex flex-col gap-2">
          {managers.map((entry) => (
            <li
              key={entry.manager}
              className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-code text-code-sm font-medium text-on-surface">
                  {entry.manager}
                </span>
                <span className="font-code text-label-sm text-on-surface-variant">
                  {(entry.packages ?? []).length}
                </span>
              </div>
              {(entry.packages ?? []).length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {(entry.packages ?? []).map((pkg) => (
                    <span
                      key={pkg.name}
                      className="rounded bg-surface-container px-2 py-0 font-code text-label-sm text-on-surface-variant"
                    >
                      {pkg.name}
                      {pkg.version ? ` ${pkg.version}` : ''}
                    </span>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-col gap-2 border-t border-hairline/70 pt-3">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label={t('workbench.sandboxPackagesManager')}
            className={SELECT_CLASS}
            value={manager}
            disabled={!canManage || managers.length === 0}
            onChange={(e) => setManager(e.target.value)}
          >
            {managers.length === 0 && <option value="">—</option>}
            {managers.map((entry) => (
              <option key={entry.manager} value={entry.manager}>
                {entry.manager}
              </option>
            ))}
          </select>
          <select
            aria-label={t('workbench.sandboxPackagesAction')}
            className={SELECT_CLASS}
            value={action}
            disabled={!canManage}
            onChange={(e) => setAction(e.target.value as SandboxPackageAction)}
          >
            <option value="add">{t('workbench.sandboxPackagesActionAdd')}</option>
            <option value="remove">{t('workbench.sandboxPackagesActionRemove')}</option>
            <option value="upgrade">{t('workbench.sandboxPackagesActionUpgrade')}</option>
          </select>
        </div>
        <input
          type="text"
          value={packagesDraft}
          onChange={(e) => setPackagesDraft(e.target.value)}
          placeholder={t('workbench.sandboxPackagesInputPlaceholder')}
          aria-label={t('workbench.sandboxPackagesInput')}
          disabled={!canManage}
          className="rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50"
        />
        <div className="flex flex-wrap items-center gap-3">
          <Checkbox
            checked={dev}
            onChange={setDev}
            disabled={!canManage || action !== 'add'}
            label={t('workbench.sandboxPackagesDev')}
          />
          <Checkbox
            checked={rebuildBase}
            onChange={setRebuildBase}
            disabled={!canManage}
            label={t('workbench.sandboxPackagesRebuild')}
          />
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="primary"
            size="sm"
            loading={busy}
            disabled={!canManage || !manager || splitList(packagesDraft).length === 0}
            onClick={() => void handleMutate()}
          >
            {t('workbench.sandboxPackagesApply')}
          </Button>
        </div>
        {mutateError && (
          <span className="font-body text-body-sm text-error">{mutateError}</span>
        )}
        {result && (
          <div className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.sandboxPackagesChanged')}
            </span>
            <span className="font-code text-code-sm text-on-surface">
              {result.changed.length > 0 ? result.changed.join(', ') : '—'}
            </span>
            {result.error && (
              <span className="font-body text-body-sm text-error">{result.error}</span>
            )}
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('workbench.sandboxPackagesLockfiles')}
            </span>
            <span className="font-code text-code-sm text-on-surface">
              {result.lockfiles.length > 0 ? result.lockfiles.join(', ') : '—'}
            </span>
            {result.logs && (
              <>
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('workbench.sandboxPackagesLogs')}
                </span>
                <pre className="max-h-40 overflow-auto rounded border border-hairline/60 bg-surface-container p-2 font-code text-label-sm text-on-surface">
                  {result.logs}
                </pre>
              </>
            )}
          </div>
        )}
      </div>
    </section>
  );
});
