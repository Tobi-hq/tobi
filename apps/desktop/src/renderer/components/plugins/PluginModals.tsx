/**
 * PluginModals — permission review modal (`InstallPermissionModal`) and
 * federated marketplace sources manager modal (`MarketplaceSourcesModal`).
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  MarketplaceSource,
  PermissionDiff,
  PermissionDiffBucket,
  PluginInspectResult,
  PluginProviderSpec,
  PluginTier,
  PluginTrustTier,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Checkbox, Icon, IconButton, Modal, Tag, getHostPlatform } from '../ui';
import {
  describePermissions,
  tierLabel,
  trustLabel,
  trustTone,
  type PendingInstallTarget,
} from './pluginsHelpers';
import { PluginLogo } from './PluginLogo';

/** Normalize backend PermissionDiff bucket (`dict[str, Any]` or legacy `string[]`) to display rows. */
export function formatPermissionDiffEntries(
  bucket: PermissionDiffBucket | null | undefined,
): string[] {
  if (!bucket) return [];
  if (Array.isArray(bucket)) {
    return bucket.filter((entry): entry is string => typeof entry === 'string' && entry.length > 0);
  }
  if (typeof bucket !== 'object') return [];
  const rows: string[] = [];
  for (const [key, val] of Object.entries(bucket)) {
    if (val === true) {
      rows.push(key);
    } else if (Array.isArray(val) && val.length > 0) {
      rows.push(`${key}: ${val.join(', ')}`);
    } else if (val) {
      rows.push(`${key}: ${String(val)}`);
    }
  }
  return rows;
}

// ---------------------------------------------------------------------------
// Primary Exports
// ---------------------------------------------------------------------------

/** Permission review and confirmation modal before installing or updating a plugin. */
export function InstallPermissionModal({
  client,
  target,
  onClose,
  onInstalled,
}: {
  client: TobiRpcClient;
  target: PendingInstallTarget | null;
  onClose: () => void;
  onInstalled: (result: {
    plugin_id: string;
    version: string;
    requires_new_thread: boolean;
    providers?: PluginProviderSpec[];
  }) => Promise<void>;
}) {
  const { t } = useI18n();
  const [urlValue, setUrlValue] = useState('');
  const [localPathValue, setLocalPathValue] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inspected, setInspected] = useState<PluginInspectResult | null>(null);
  const [inspecting, setInspecting] = useState(false);
  const [inspectError, setInspectError] = useState<string | null>(null);

  useEffect(() => {
    setUrlValue(target?.url ?? '');
    setLocalPathValue(target?.local_path ?? '');
    setAccepted(false);
    setError(null);
    setInspected(null);
    setInspecting(false);
    setInspectError(null);
  }, [target]);

  const runInspect = useCallback(
    async (req: { local_path?: string; url?: string }) => {
      setInspecting(true);
      setInspectError(null);
      try {
        const res = await client.call('plugin.inspect', req);
        setInspected(res);
      } catch (e) {
        setInspected(null);
        setInspectError(e instanceof Error ? e.message : String(e));
      } finally {
        setInspecting(false);
      }
    },
    [client],
  );

  useEffect(() => {
    if (!target || target.mode !== 'local') return;
    const trimmed = localPathValue.trim();
    if (!trimmed) {
      setInspected(null);
      setInspecting(false);
      setInspectError(null);
      return;
    }
    let cancelled = false;
    setInspecting(true);
    setInspectError(null);
    const timer = window.setTimeout(() => {
      void client
        .call('plugin.inspect', { local_path: trimmed })
        .then((res) => {
          if (!cancelled) {
            setInspected(res);
            setInspectError(null);
          }
        })
        .catch((e) => {
          if (!cancelled) {
            setInspected(null);
            setInspectError(e instanceof Error ? e.message : String(e));
          }
        })
        .finally(() => {
          if (!cancelled) setInspecting(false);
        });
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [client, localPathValue, target]);

  const handlePickLocalDir = async () => {
    if (typeof window.tobi?.pickWorkspaceDir !== 'function') return;
    const picked = await window.tobi.pickWorkspaceDir();
    if (picked) setLocalPathValue(picked);
  };

  if (!target) return null;

  const detail = target.detail;
  const summary = target.summary;
  const displayName =
    inspected?.name ?? detail?.name ?? summary?.name ?? target.plugin_id ?? 'Custom Plugin';
  const displayVersion = inspected?.version ?? target.version;
  const displaySummary = inspected?.summary ?? detail?.summary ?? summary?.summary;
  const displayIcon = inspected?.icon ?? detail?.icon ?? summary?.icon;
  const trust: PluginTrustTier =
    target.mode === 'marketplace'
      ? detail?.trust_tier ?? summary?.trust_tier ?? 'community'
      : target.mode === 'url'
        ? 'unverified'
        : 'local';
  const tier: PluginTier = inspected?.tier ?? detail?.tier ?? summary?.tier ?? 'stable';
  const permRows = describePermissions(
    inspected?.permissions ?? detail?.permissions ?? summary?.permissions,
    t,
  );
  const diff: PermissionDiff | null | undefined =
    inspected?.permission_diff ?? detail?.permission_diff;
  const declaredSecretKeys = inspected?.secrets ? Object.keys(inspected.secrets) : [];
  const declaredProviders = inspected?.providers ?? detail?.providers ?? summary?.providers ?? [];

  const canSubmit =
    accepted &&
    !installing &&
    !inspecting &&
    (target.mode === 'marketplace'
      ? Boolean(target.plugin_id)
      : target.mode === 'url'
        ? Boolean(urlValue.trim())
        : Boolean(localPathValue.trim()) && !inspectError);

  const submitInstall = async () => {
    setInstalling(true);
    setError(null);
    try {
      const res = await client.call('plugin.install', {
        plugin_id: target.mode === 'marketplace' ? target.plugin_id : undefined,
        source: target.mode === 'marketplace' ? target.source : undefined,
        version: target.mode === 'marketplace' ? target.version : undefined,
        url: target.mode === 'url' ? urlValue.trim() : undefined,
        local_path: target.mode === 'local' ? localPathValue.trim() : undefined,
        accepted_permissions: true,
      });
      await onInstalled(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setInstalling(false);
    }
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={
        target.mode === 'marketplace'
          ? t('plugins.installModal.titleNamed', { name: displayName })
          : t('plugins.installModal.titleGeneric')
      }
      subtitle={t('plugins.installModal.subtitle')}
      icon="download"
      width="max-w-xl"
      variant="preview"
    >
      {target.mode === 'url' && (
        <div className="flex flex-col gap-gutter-xs">
          <label htmlFor="plugin-url-input" className="font-label text-label-md text-on-surface">
            {t('plugins.installModal.urlLabel')}
          </label>
          <div className="flex items-center gap-gutter-xs">
            <input
              id="plugin-url-input"
              type="url"
              value={urlValue}
              onChange={(e) => {
                setUrlValue(e.target.value);
                setInspected(null);
                setInspectError(null);
              }}
              placeholder="https://github.com/publisher/tobi-plugin.git"
              className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
            />
            <Button
              variant="secondary"
              disabled={!urlValue.trim() || inspecting}
              onClick={() => void runInspect({ url: urlValue.trim() })}
            >
              {t('plugins.installModal.inspect')}
            </Button>
          </div>
        </div>
      )}

      {target.mode === 'local' && (
        <div className="flex flex-col gap-gutter-xs">
          <label htmlFor="plugin-local-path-input" className="font-label text-label-md text-on-surface">
            {t('plugins.installModal.localPathLabel')}
          </label>
          <div className="flex items-center gap-gutter-xs">
            <input
              id="plugin-local-path-input"
              type="text"
              value={localPathValue}
              onChange={(e) => setLocalPathValue(e.target.value)}
              placeholder={
                getHostPlatform() === 'win32' ? 'C:\\path\\to\\my-plugin' : '/path/to/my-plugin'
              }
              className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
            />
            {typeof window.tobi?.pickWorkspaceDir === 'function' && (
              <Button variant="secondary" icon="folder_open" onClick={() => void handlePickLocalDir()}>
                {t('plugins.installModal.browse')}
              </Button>
            )}
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 rounded border border-hairline bg-surface-container-low p-gutter-sm">
        <PluginLogo icon={displayIcon} name={displayName} size="sm" />
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-1">
            <span className="font-title text-title-sm text-on-surface">{displayName}</span>
            {displayVersion && (
              <span className="font-code text-code-sm text-on-surface-variant">v{displayVersion}</span>
            )}
            <Tag tone={trustTone(trust)}>{trustLabel(trust, t)}</Tag>
            <Tag tone={tier === 'kernel' ? 'del' : 'neutral'}>{tierLabel(tier, t)}</Tag>
          </div>
          {displaySummary && (
            <span className="font-body text-body-sm text-on-surface-variant">{displaySummary}</span>
          )}
          {inspected?.install_target_path && (
            <span className="font-code text-code-sm text-on-surface-variant break-all">
              {t('plugins.installModal.copyDest', { path: inspected.install_target_path })}
            </span>
          )}
        </div>
      </div>

      {tier === 'kernel' && (
        <div className="flex items-start gap-rel-related rounded border border-hairline bg-diff-del-bg px-inset-sm py-inset-xs font-body text-body-sm text-diff-del">
          <span className="inline-flex h-5 shrink-0 items-center">
            <Icon name="warning" size={16} />
          </span>
          <span>{t('plugins.installModal.kernelWarning')}</span>
        </div>
      )}

      {/* Permission Diff (on upgrades) */}
      {(() => {
        const addedPerms = formatPermissionDiffEntries(diff?.added);
        const removedPerms = formatPermissionDiffEntries(diff?.removed);
        if (!diff || (addedPerms.length === 0 && removedPerms.length === 0)) return null;
        return (
          <div className="flex flex-col gap-gutter-xs">
            <span className="font-title text-title-sm text-on-surface">
              {t('plugins.installModal.permChanges', {
                prev: diff.previous_version ?? t('plugins.installedBadge'),
                next: diff.target_version ?? target.version ?? '',
              })}
            </span>
            <ul className="divide-y divide-hairline rounded border border-hairline bg-surface-container-lowest">
              {addedPerms.map((perm) => (
                <li key={`add-${perm}`} className="flex items-center gap-2 bg-diff-add-bg px-3 py-1 font-code text-code-sm text-diff-add">
                  <span>+ {perm}</span>
                </li>
              ))}
              {removedPerms.map((perm) => (
                <li key={`rem-${perm}`} className="flex items-center gap-2 bg-diff-del-bg px-3 py-1 font-code text-code-sm text-diff-del">
                  <span>- {perm}</span>
                </li>
              ))}
            </ul>
          </div>
        );
      })()}

      {/* Registered Model Providers */}
      {declaredProviders.length > 0 && (
        <div className="flex flex-col gap-gutter-xs">
          <span className="font-title text-title-sm text-on-surface">
            {t('plugins.installModal.providersDeclared')}
          </span>
          <ul className="divide-y divide-hairline rounded border border-hairline bg-surface-container-lowest">
            {declaredProviders.map((prov, idx) => (
              <li
                key={prov.provider_id || prov.protocol_id || idx}
                className="flex items-center justify-between gap-gutter-xs px-gutter-sm py-gutter-xs"
              >
                <div className="flex min-w-0 flex-col">
                  <span className="font-title text-title-sm text-on-surface">
                    {prov.label || prov.protocol_label || prov.provider_id || prov.protocol_id}
                  </span>
                  <span className="font-code text-code-sm text-on-surface-variant">
                    {prov.mode === 'custom_transport' && prov.protocol_id
                      ? `${prov.mode} · ${prov.protocol_id}`
                      : `${prov.mode || 'native_adapter'} · ${(prov.auth_modes ?? []).join(', ')}`}
                  </span>
                </div>
                {prov.mode === 'native_adapter' && (
                  <Tag tone="add">{t('plugins.providerNoMessagesTag')}</Tag>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Requested Permissions */}
      <div className="flex flex-col gap-gutter-xs">
        <span className="font-title text-title-sm text-on-surface">{t('plugins.installModal.permRequested')}</span>
        {inspecting ? (
          <div className="rounded border border-hairline bg-surface-container-low px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {t('plugins.installModal.inspecting')}
          </div>
        ) : permRows.length === 0 ? (
          <div className="rounded border border-hairline bg-surface-container-low px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {target.mode === 'marketplace' || inspected
              ? t('plugins.installModal.noElevated')
              : t('plugins.installModal.verifyAtInstall')}
          </div>
        ) : (
          <ul className="divide-y divide-hairline rounded border border-hairline bg-surface-container-lowest">
            {permRows.map((p) => (
              <li key={p.label} className="flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs">
                <Icon
                  name={p.risky ? 'warning' : 'visibility'}
                  size={15}
                  className={p.risky ? 'text-diff-del' : 'text-on-surface-variant'}
                />
                <span className="font-body text-body-sm text-on-surface">{p.label}</span>
              </li>
            ))}
          </ul>
        )}
        {declaredSecretKeys.length > 0 && (
          <span className="font-code text-code-sm text-on-surface-variant">
            {t('plugins.installModal.secretsDeclared', { keys: declaredSecretKeys.join(', ') })}
          </span>
        )}
      </div>

      <Checkbox
        checked={accepted}
        onChange={setAccepted}
        label={t('plugins.installModal.acceptCheckbox')}
      />

      {(inspectError || error) && (
        <div className="rounded border border-hairline bg-diff-del-bg px-3 py-2 font-body text-body-sm text-diff-del">
          {error ?? inspectError}
        </div>
      )}

      <div className="flex items-center justify-end gap-gutter-xs border-t border-hairline pt-gutter-xs">
        <Button variant="secondary" size="md" disabled={installing} onClick={onClose}>
          {t('common.cancel')}
        </Button>
        <Button
          variant="primary"
          size="md"
          disabled={!canSubmit}
          onClick={() => void submitInstall()}
        >
          {installing ? t('plugins.installModal.installing') : t('plugins.installModal.confirm')}
        </Button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
/** Modal for adding and removing federated Git marketplace sources. */
export function MarketplaceSourcesModal({
  open,
  client,
  sources,
  onClose,
  onChanged,
}: {
  open: boolean;
  client: TobiRpcClient;
  sources: MarketplaceSource[];
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { t } = useI18n();
  const [alias, setAlias] = useState('');
  const [url, setUrl] = useState('');
  const [branch, setBranch] = useState('main');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const addSource = async () => {
    if (!alias.trim() || !url.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await client.call('marketplace.source.add', {
        alias: alias.trim(),
        url: url.trim(),
        branch: branch.trim() || 'main',
        enabled: true,
      });
      setAlias('');
      setUrl('');
      setBranch('main');
      await onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const removeSource = async (targetAlias: string) => {
    setBusy(true);
    setError(null);
    try {
      await client.call('marketplace.source.remove', { alias: targetAlias });
      await onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('plugins.sourcesModal.title')}
      subtitle={t('plugins.sourcesModal.subtitle')}
      icon="hub"
      width="max-w-xl"
      variant="preview"
    >
      {sources.length === 0 ? (
        <p className="font-body text-body-sm text-on-surface-variant">
          {t('plugins.sourcesModal.empty')}
        </p>
      ) : (
        <ul className="divide-y divide-hairline rounded border border-hairline bg-surface-container-lowest">
          {sources.map((s) => (
            <li key={s.alias} className="flex items-center justify-between gap-2 px-3 py-2">
              <div className="flex min-w-0 flex-col">
                <div className="flex items-center gap-2">
                  <span className="font-title text-title-sm text-on-surface">{s.alias}</span>
                  {s.branch && <span className="font-code text-code-sm text-on-surface-variant">{s.branch}</span>}
                  {typeof s.plugin_count === 'number' && (
                    <Tag>{t('plugins.sourcesModal.pluginCount', { count: s.plugin_count })}</Tag>
                  )}
                </div>
                <span className="truncate font-code text-code-sm text-on-surface-variant">{s.url}</span>
                {s.error && <span className="font-body text-body-sm text-diff-del">{s.error}</span>}
              </div>
              <IconButton
                icon="delete"
                label={t('plugins.sourcesModal.removeLabel', { alias: s.alias })}
                disabled={busy}
                onClick={() => void removeSource(s.alias)}
              />
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-col gap-2 rounded border border-hairline bg-surface-container-low p-3">
        <span className="font-title text-title-sm text-on-surface">{t('plugins.sourcesModal.addTitle')}</span>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[140px_1fr_100px]">
          <input
            type="text"
            value={alias}
            onChange={(e) => setAlias(e.target.value)}
            placeholder={t('plugins.sourcesModal.aliasPlaceholder')}
            className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
          />
          <input
            type="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://github.com/org/tobi-marketplace.git"
            className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
          />
          <input
            type="text"
            value={branch}
            onChange={(e) => setBranch(e.target.value)}
            placeholder="main"
            className="rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
          />
        </div>
        <div className="flex items-center justify-end">
          <Button
            variant="primary"
            disabled={busy || !alias.trim() || !url.trim()}
            onClick={() => void addSource()}
          >
            {t('plugins.sourcesModal.addBtn')}
          </Button>
        </div>
      </div>

      {error && (
        <p className="font-body text-body-sm text-diff-del">{error}</p>
      )}
    </Modal>
  );
}
