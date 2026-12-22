/**
 * SandboxEnvCard — `.tobi/env.yaml` trust, tier-3 base image status, OCI
 * runtime badge, build/rebuild with streaming log drawer, and GC controls.
 */
import { memo, useEffect, useState } from 'react';
import { useI18n } from '../../../i18n';
import { Button, Icon, IconButton, MiddleTruncate, PropertyGrid, Tag } from '../../ui';
import type { SandboxEnvState } from './useSandboxEnv';

export interface SandboxEnvCardProps {
  env: SandboxEnvState;
  workspaceRoot?: string;
}

export const SandboxEnvCard = memo(function SandboxEnvCard({
  env,
  workspaceRoot,
}: SandboxEnvCardProps) {
  const { t } = useI18n();
  const [showLogs, setShowLogs] = useState(false);
  const { status } = env;

  useEffect(() => {
    if (env.buildRunning || env.buildError || env.logLines.length > 0) {
      setShowLogs(true);
    }
  }, [env.buildError, env.buildRunning, env.logLines.length]);

  const caps = status?.capabilities;
  const hasEnvBuild = Boolean(caps?.env_build);
  const trustNeeded = Boolean(status?.present && !status.trusted && status.sha256);
  const canBuild = Boolean(
    workspaceRoot && status?.present && status.trusted && hasEnvBuild && !env.buildRunning,
  );
  const canGc = Boolean(workspaceRoot && hasEnvBuild && !env.gcBusy);

  const runtime = status?.runtime;
  let runtimeLabel = t('workbench.sandboxEnvRuntimeUnknown');
  let runtimeTone: 'neutral' | 'add' | 'del' = 'neutral';
  if (runtime?.available === true) {
    const parts = [runtime.engine, runtime.version].filter(
      (part): part is string => typeof part === 'string' && part.length > 0,
    );
    runtimeLabel = parts.length > 0 ? parts.join(' ') : t('workbench.sandboxEnvRuntimeUnknown');
    runtimeTone = 'add';
  } else if (runtime?.available === false) {
    runtimeLabel = t('workbench.sandboxEnvRuntimeUnavailable');
    runtimeTone = 'del';
  }

  const trustLabel = status?.trusted
    ? t('workbench.sandboxEnvTrusted')
    : status?.changed
      ? t('workbench.sandboxEnvStaleTrust')
      : t('workbench.sandboxEnvUntrusted');
  const trustTone: 'neutral' | 'add' | 'del' = status?.trusted
    ? 'add'
    : status?.changed
      ? 'del'
      : 'neutral';

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-hairline/70 bg-surface-container-low/70 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Icon name="layers" size={16} className="text-primary" />
          <span className="font-label text-label-md font-medium text-on-surface">
            {t('workbench.sandboxEnvTitle')}
          </span>
        </div>
        <div className="flex items-center gap-1">
          <Tag tone={runtimeTone}>{runtimeLabel}</Tag>
          <IconButton
            icon="refresh"
            label={t('workbench.sandboxEnvRefresh')}
            onClick={() => void env.refresh()}
            disabled={!workspaceRoot || env.loading}
          />
        </div>
      </div>

      {!workspaceRoot && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvNoWorkspace')}
        </span>
      )}

      {env.error && (
        <span className="font-body text-body-sm text-error">{env.error}</span>
      )}

      {workspaceRoot && env.loading && !status && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvLoading')}
        </span>
      )}

      {status && (
        <>
          {!status.present && (
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('workbench.sandboxEnvMissing')}
            </span>
          )}
          {status.validation_error && (
            <span className="font-body text-body-sm text-error">
              {status.validation_error}
            </span>
          )}

          <PropertyGrid
            items={[
              {
                key: 'env-runtime',
                label: t('workbench.sandboxEnvRuntime'),
                value: runtimeLabel,
                mono: true,
              },
              {
                key: 'env-trust',
                label: t('workbench.sandboxEnvTrustLabel'),
                value: <Tag tone={trustTone}>{trustLabel}</Tag>,
              },
              ...(status.present
                ? [
                    {
                      key: 'env-hash',
                      label: t('workbench.sandboxEnvHash'),
                      value: (
                        <MiddleTruncate
                          text={status.env_hash || '—'}
                          mode="id"
                          tailChars={8}
                          className="max-w-full"
                        />
                      ),
                      mono: true,
                    },
                    {
                      key: 'env-sync',
                      label: t('workbench.sandboxEnvSyncState'),
                      value: status.stale
                        ? t('workbench.sandboxEnvOutOfSync')
                        : t('workbench.sandboxEnvInSync'),
                    },
                    {
                      key: 'env-base',
                      label: t('workbench.sandboxEnvBase'),
                      value: status.base_image || status.dockerfile || '—',
                      mono: true,
                    },
                    {
                      key: 'env-deps',
                      label: t('workbench.sandboxEnvDepsDir'),
                      value: status.deps_dir || '—',
                      mono: true,
                    },
                    {
                      key: 'env-lockfiles',
                      label: t('workbench.sandboxEnvLockfiles'),
                      value:
                        status.lockfiles.length > 0 ? status.lockfiles.join(', ') : '—',
                      mono: true,
                    },
                    {
                      key: 'env-artifacts',
                      label: t('workbench.sandboxEnvArtifacts'),
                      value:
                        status.artifacts.length > 0 ? status.artifacts.join(', ') : '—',
                      mono: true,
                    },
                    {
                      key: 'env-keep',
                      label: t('workbench.sandboxEnvKeepPrevious'),
                      value: String(status.keep_previous_bases),
                      mono: true,
                    },
                    {
                      key: 'env-sha',
                      label: t('workbench.sandboxEnvSha'),
                      value: (
                        <MiddleTruncate
                          text={status.sha256 || '—'}
                          mode="id"
                          tailChars={10}
                          className="max-w-full"
                        />
                      ),
                      mono: true,
                    },
                  ]
                : [
                    {
                      key: 'env-file',
                      label: t('workbench.sandboxEnvEnvFile'),
                      value: status.env_file,
                      fullWidth: true,
                      mono: true,
                    },
                  ]),
            ]}
          />

          {status.present && !hasEnvBuild && (
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('workbench.sandboxEnvCapabilityMissing')}
            </span>
          )}

          {trustNeeded && (
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                loading={env.trustBusy}
                onClick={() => void env.trust()}
              >
                {status.changed
                  ? t('workbench.sandboxEnvRetrustAction')
                  : t('workbench.sandboxEnvTrustAction')}
              </Button>
            </div>
          )}
          {env.trustError && (
            <span className="font-body text-body-sm text-error">{env.trustError}</span>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {status.present && (
              <>
                <Button
                  variant="primary"
                  size="sm"
                  loading={env.buildRunning}
                  disabled={!canBuild}
                  onClick={() => void env.build(false)}
                >
                  {t('workbench.sandboxEnvBuildAction')}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!canBuild}
                  onClick={() => void env.build(true)}
                >
                  {t('workbench.sandboxEnvRebuildAction')}
                </Button>
              </>
            )}
            <Button
              variant="ghost"
              size="sm"
              loading={env.gcBusy}
              disabled={!canGc}
              onClick={() => void env.gc()}
            >
              {t('workbench.sandboxEnvGcAction')}
            </Button>
          </div>

          {status.gc_candidates.length > 0 && (
            <div className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('workbench.sandboxEnvGcCandidates')}
              </span>
              <ul className="flex flex-col gap-1 font-code text-code-sm text-on-surface">
                {status.gc_candidates.map((candidate) => (
                  <li key={candidate} className="truncate">
                    {candidate}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {env.buildError && (
            <span className="font-body text-body-sm text-error">{env.buildError}</span>
          )}
          {env.buildResult?.image_ref && (
            <span className="font-body text-body-sm text-success">
              {t('workbench.sandboxEnvBuildDone', { image: env.buildResult.image_ref })}
            </span>
          )}

          {(env.logLines.length > 0 || env.buildRunning || env.buildError) && (
            <div className="flex flex-col gap-2 border-t border-hairline/70 pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('workbench.sandboxEnvBuildLogs', { count: env.logLines.length })}
                </span>
                <Button variant="ghost" size="sm" onClick={() => setShowLogs((v) => !v)}>
                  {showLogs ? t('workbench.sandboxEnvHideLogs') : t('workbench.sandboxEnvShowLogs')}
                </Button>
              </div>
              {showLogs && (
                env.logLines.length === 0 ? (
                  <span className="font-body text-body-sm text-on-surface-variant">
                    {t('workbench.sandboxEnvBuildLogsEmpty')}
                  </span>
                ) : (
                  <pre
                    data-testid="sandbox-build-logs"
                    className="max-h-56 overflow-auto rounded-lg border border-hairline/60 bg-surface-container-lowest p-2 font-code text-code-sm text-on-surface"
                  >
                    {env.logLines.map((entry) => entry.line).join('\n')}
                  </pre>
                )
              )}
            </div>
          )}

          {env.gcError && (
            <span className="font-body text-body-sm text-error">{env.gcError}</span>
          )}
          {env.gcResult && (
            <div className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('workbench.sandboxEnvGcTitle')}
              </span>
              <PropertyGrid
                columns={2}
                items={[
                  {
                    key: 'gc-images',
                    label: t('workbench.sandboxEnvGcRemovedImages'),
                    value:
                      env.gcResult.removed_images.length > 0
                        ? env.gcResult.removed_images.join(', ')
                        : '—',
                    mono: true,
                  },
                  {
                    key: 'gc-containers',
                    label: t('workbench.sandboxEnvGcRemovedContainers'),
                    value:
                      env.gcResult.removed_containers.length > 0
                        ? env.gcResult.removed_containers.join(', ')
                        : '—',
                    mono: true,
                  },
                  {
                    key: 'gc-volumes',
                    label: t('workbench.sandboxEnvGcRemovedVolumes'),
                    value:
                      env.gcResult.removed_volumes.length > 0
                        ? env.gcResult.removed_volumes.join(', ')
                        : '—',
                    mono: true,
                  },
                  {
                    key: 'gc-skipped',
                    label: t('workbench.sandboxEnvGcSkipped'),
                    value:
                      env.gcResult.skipped.length > 0
                        ? env.gcResult.skipped.join(', ')
                        : '—',
                    mono: true,
                  },
                ]}
              />
            </div>
          )}
        </>
      )}
    </section>
  );
});
