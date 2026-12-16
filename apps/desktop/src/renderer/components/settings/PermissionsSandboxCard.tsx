/**
 * PermissionsSandboxCard — TOML-backed Settings card for sandbox backend
 * selection (`local-os` / `docker`), honest `sandbox_enforcement` isolation
 * badge, `[permissions]` (`allow` / `ask` / `deny`), `[sandbox.env]`, and
 * `[sandbox.docker]` options.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { SandboxBackendInfo } from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { Icon, Segmented, Switch, Tag, Tooltip, cx, useFeedback } from '../ui';
import type { SettingsScope } from './model';
import {
  asFiniteNumber,
  asStringList,
  isPlainRecord,
  mergeAndSaveTomlSection,
  readTomlSection,
} from './tomlConfigHelpers';
import { PatternListEditor, TomlNumberField } from './TomlFieldControls';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SandboxEnforcementInfo {
  enforced: boolean;
  backend: string;
  isolation_level: 'os_enforced' | 'process_job_only' | 'none';
  reason: string;
}

export interface PermissionsSandboxCardProps {
  client: TobiRpcClient;
  scope: SettingsScope;
  onNotice: (msg: string | null) => void;
}

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

function deriveEnforcementFromBackends(
  backends: SandboxBackendInfo[],
  selectedBackend: string,
  doctorChecks?: unknown,
): SandboxEnforcementInfo {
  if (selectedBackend === 'docker') {
    const dockerInfo = backends.find((b) => b.backend_id === 'docker');
    if (dockerInfo?.configured) {
      return {
        enforced: true,
        backend: 'docker',
        isolation_level: 'os_enforced',
        reason: dockerInfo.description ?? 'Container isolation via Docker',
      };
    }
  }
  const localInfo = backends.find((b) => b.backend_id === 'local-os');
  if (localInfo && (localInfo.supports_ro_git || localInfo.supports_network_isolation)) {
    return {
      enforced: true,
      backend: 'local-os',
      isolation_level: 'os_enforced',
      reason: localInfo.description ?? 'Native OS sandbox confinement active',
    };
  }
  let doctorReason = '';
  if (Array.isArray(doctorChecks)) {
    const sbCheck = doctorChecks.find(
      (c): c is { name?: string; detail?: string } =>
        isPlainRecord(c) && c.name === 'sandbox',
    );
    if (typeof sbCheck?.detail === 'string') doctorReason = sbCheck.detail;
  }
  return {
    enforced: false,
    backend: selectedBackend || 'local-os',
    isolation_level: 'process_job_only',
    reason:
      doctorReason ||
      'Command-level policy + process-tree cleanup only (no OS filesystem confinement)',
  };
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Settings card managing `[permissions]` and `[sandbox]` (`env`, `docker`). */
export function PermissionsSandboxCard({
  client,
  scope,
  onNotice,
}: PermissionsSandboxCardProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [backends, setBackends] = useState<SandboxBackendInfo[]>([]);
  const [selectedBackend, setSelectedBackend] = useState<string>('local-os');
  const [enforcement, setEnforcement] = useState<SandboxEnforcementInfo>(() =>
    deriveEnforcementFromBackends([], 'local-os'),
  );

  const [permAllow, setPermAllow] = useState<string[]>([]);
  const [permAsk, setPermAsk] = useState<string[]>([]);
  const [permDeny, setPermDeny] = useState<string[]>([]);

  const [envAllow, setEnvAllow] = useState<string[]>([]);
  const [envDeny, setEnvDeny] = useState<string[]>([]);

  const [dockerImage, setDockerImage] = useState('python:3.12-slim');
  const [dockerAllowNetwork, setDockerAllowNetwork] = useState(false);
  const [dockerMemoryLimit, setDockerMemoryLimit] = useState('');
  const [dockerCpus, setDockerCpus] = useState('');
  const [dockerPidsLimit, setDockerPidsLimit] = useState<number | undefined>(undefined);

  useEffect(() => {
    let active = true;
    void (async () => {
      const [permCfg, sbxCfg, backendsRes, doctorRes] = await Promise.all([
        readTomlSection(client, 'permissions', scope),
        readTomlSection(client, 'sandbox', scope),
        client.call('sandbox.backend.list', {}).catch(() => ({ backends: [] as SandboxBackendInfo[] })),
        client.call('doctor.check', {}).catch(() => null),
      ]);
      if (!active) return;

      const list = Array.isArray(backendsRes.backends) ? backendsRes.backends : [];
      setBackends(list);

      const backendVal =
        typeof sbxCfg.backend === 'string' && sbxCfg.backend.trim()
          ? sbxCfg.backend.trim()
          : 'local-os';
      setSelectedBackend(backendVal);

      const docEnf = isPlainRecord(doctorRes?.sandbox_enforcement)
        ? (doctorRes.sandbox_enforcement as unknown as SandboxEnforcementInfo)
        : null;
      setEnforcement(
        docEnf && typeof docEnf.isolation_level === 'string'
          ? docEnf
          : deriveEnforcementFromBackends(list, backendVal, doctorRes?.checks),
      );

      setPermAllow(asStringList(permCfg.allow));
      setPermAsk(asStringList(permCfg.ask));
      setPermDeny(asStringList(permCfg.deny));

      const envTbl = isPlainRecord(sbxCfg.env) ? sbxCfg.env : {};
      setEnvAllow(asStringList(envTbl.allow));
      setEnvDeny(asStringList(envTbl.deny));

      const dkrTbl = isPlainRecord(sbxCfg.docker) ? sbxCfg.docker : {};
      setDockerImage(
        typeof dkrTbl.image === 'string' && dkrTbl.image.trim()
          ? dkrTbl.image
          : 'python:3.12-slim',
      );
      setDockerAllowNetwork(Boolean(dkrTbl.allow_network));
      setDockerMemoryLimit(
        typeof dkrTbl.memory_limit === 'string' ? dkrTbl.memory_limit : '',
      );
      setDockerCpus(
        dkrTbl.cpus !== undefined && dkrTbl.cpus !== null ? String(dkrTbl.cpus) : '',
      );
      setDockerPidsLimit(asFiniteNumber(dkrTbl.pids_limit));
    })();
    return () => {
      active = false;
    };
  }, [client, scope]);

  const saveSection = useCallback(
    async (sectionKey: 'permissions' | 'sandbox', patch: Record<string, unknown>) => {
      const res = await mergeAndSaveTomlSection(client, sectionKey, patch, scope);
      if (!res.ok) {
        onNotice(t('settings.savedLocallyRejected', { error: res.error ?? 'unknown error' }));
        return;
      }
      if (res.requiresNewThread) {
        onNotice(t('settings.appliesNewThread' as MsgKey));
      } else {
        toast(t('common.saved'), { tone: 'success' });
      }
    },
    [client, onNotice, scope, t, toast],
  );

  const hasDockerBackend = backends.some((b) => b.backend_id === 'docker');
  const isOsEnforced = enforcement.isolation_level === 'os_enforced';
  const addLbl = t('settings.tomlCommon.add' as MsgKey);
  const emptyLbl = t('settings.tomlCommon.empty' as MsgKey);
  const permissionRows = [
    { key: 'allow', label: 'settings.sandboxCard.permAllow', hint: 'settings.sandboxCard.permAllowHint', items: permAllow, setter: setPermAllow, placeholder: 'git status *' },
    { key: 'ask', label: 'settings.sandboxCard.permAsk', hint: 'settings.sandboxCard.permAskHint', items: permAsk, setter: setPermAsk, placeholder: 'git push *' },
    { key: 'deny', label: 'settings.sandboxCard.permDeny', hint: 'settings.sandboxCard.permDenyHint', items: permDeny, setter: setPermDeny, placeholder: 'rm -rf *' },
  ] as const;

  return (
    <section className="flex flex-col gap-gutter-xs">
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
        <h2 className="font-label text-label-md text-on-surface-variant">
          {t('settings.sandboxCard.title' as MsgKey)}
        </h2>
        <Tooltip label={enforcement.reason}>
          {isOsEnforced ? (
            <Tag tone="add">{t('settings.sandboxCard.isolationOsEnforced' as MsgKey)}</Tag>
          ) : (
            <span className="inline-flex items-center gap-rel-tight rounded border border-amber-500/40 bg-amber-500/15 px-inset-xs py-0 leading-5 font-label text-label-sm text-amber-700 dark:text-amber-300">
              <Icon name="shield" size={13} />
              <span>{t('settings.sandboxCard.isolationProcessGate' as MsgKey)}</span>
            </span>
          )}
        </Tooltip>
      </div>

      <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-lowest px-gutter-md py-gutter-xs">
        <div className="flex flex-col gap-gutter-xs py-gutter-sm">
          <div className="flex flex-wrap items-center justify-between gap-gutter-md">
            <div className="flex min-w-0 flex-col gap-rel-tight">
              <div className="flex items-center gap-gutter-xs">
                <span className="font-body text-body-md text-on-surface">
                  {t('settings.sandboxCard.backendLabel' as MsgKey)}
                </span>
                <Tag>{t('settings.tagNewThread')}</Tag>
              </div>
              <span className="font-body text-body-sm text-on-surface-variant">
                {enforcement.reason}
              </span>
            </div>
            <Segmented<string>
              label={t('settings.sandboxCard.backendLabel' as MsgKey)}
              value={selectedBackend}
              onChange={(next) => {
                setSelectedBackend(next);
                setEnforcement(deriveEnforcementFromBackends(backends, next));
                void saveSection('sandbox', { backend: next });
              }}
              options={[
                { value: 'local-os', label: t('settings.sandboxCard.backendLocalOs' as MsgKey) },
                ...(hasDockerBackend
                  ? [{ value: 'docker', label: t('settings.sandboxCard.backendDocker' as MsgKey) }]
                  : []),
              ]}
            />
          </div>
        </div>

        {selectedBackend === 'docker' && (
          <div className="flex flex-col gap-gutter-xs py-gutter-sm">
            <span className="font-label text-label-md text-on-surface">
              {t('settings.sandboxCard.dockerTitle' as MsgKey)}
            </span>
            <label className="flex items-center justify-between gap-gutter-md py-gutter-xs">
              <span className="font-body text-body-md text-on-surface">
                {t('settings.sandboxCard.dockerImage' as MsgKey)}
              </span>
              <input
                type="text"
                value={dockerImage}
                onChange={(e) => setDockerImage(e.target.value)}
                onBlur={() =>
                  void saveSection('sandbox', {
                    docker: { image: dockerImage.trim() || 'python:3.12-slim' },
                  })
                }
                className={cx(
                  'w-56 rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none',
                )}
              />
            </label>
            <div className="flex items-center justify-between gap-gutter-md py-gutter-xs">
              <span className="font-body text-body-md text-on-surface">
                {t('settings.sandboxCard.dockerAllowNetwork' as MsgKey)}
              </span>
              <Switch
                checked={dockerAllowNetwork}
                label={t('settings.sandboxCard.dockerAllowNetwork' as MsgKey)}
                onChange={(next) => {
                  setDockerAllowNetwork(next);
                  void saveSection('sandbox', { docker: { allow_network: next } });
                }}
              />
            </div>
            <div className="grid grid-cols-1 gap-gutter-sm sm:grid-cols-2">
              <label className="flex items-center justify-between gap-2 py-1">
                <span className="font-body text-body-sm text-on-surface">
                  {t('settings.sandboxCard.dockerMemoryLimit' as MsgKey)}
                </span>
                <input
                  type="text"
                  value={dockerMemoryLimit}
                  placeholder="2g"
                  onChange={(e) => setDockerMemoryLimit(e.target.value)}
                  onBlur={() =>
                    void saveSection('sandbox', {
                      docker: { memory_limit: dockerMemoryLimit.trim() || null },
                    })
                  }
                  className="w-24 rounded border border-hairline bg-surface-container-low px-2 py-1 text-right font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                />
              </label>
              <label className="flex items-center justify-between gap-2 py-1">
                <span className="font-body text-body-sm text-on-surface">
                  {t('settings.sandboxCard.dockerCpus' as MsgKey)}
                </span>
                <input
                  type="text"
                  value={dockerCpus}
                  placeholder="2.0"
                  onChange={(e) => setDockerCpus(e.target.value)}
                  onBlur={() => {
                    const raw = dockerCpus.trim();
                    const num = Number(raw);
                    const val = !raw ? null : Number.isFinite(num) ? num : raw;
                    void saveSection('sandbox', { docker: { cpus: val } });
                  }}
                  className="w-24 rounded border border-hairline bg-surface-container-low px-2 py-1 text-right font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                />
              </label>
            </div>
            <TomlNumberField
              label={t('settings.sandboxCard.dockerPidsLimit' as MsgKey)}
              value={dockerPidsLimit}
              placeholder="256"
              min={1}
              onCommit={(next) => {
                setDockerPidsLimit(next);
                void saveSection('sandbox', { docker: { pids_limit: next } });
              }}
            />
          </div>
        )}

        <div className="flex flex-col gap-gutter-xs py-gutter-sm">
          {permissionRows.map((row) => (
            <PatternListEditor
              key={row.key}
              label={t(row.label as MsgKey)}
              hint={t(row.hint as MsgKey)}
              items={row.items}
              placeholder={row.placeholder}
              addLabel={addLbl}
              emptyLabel={emptyLbl}
              onChange={(next) => {
                row.setter(next);
                void saveSection('permissions', { [row.key]: next });
              }}
            />
          ))}
        </div>

        <div className="flex flex-col gap-gutter-xs py-gutter-sm">
          <PatternListEditor
            label={t('settings.sandboxCard.envAllow' as MsgKey)}
            hint={t('settings.sandboxCard.envAllowHint' as MsgKey)}
            items={envAllow}
            placeholder="HTTP_PROXY"
            addLabel={addLbl}
            emptyLabel={emptyLbl}
            onChange={(next) => {
              setEnvAllow(next);
              void saveSection('sandbox', { env: { allow: next } });
            }}
          />
          <PatternListEditor
            label={t('settings.sandboxCard.envDeny' as MsgKey)}
            hint={t('settings.sandboxCard.envDenyHint' as MsgKey)}
            items={envDeny}
            placeholder="AWS_*"
            addLabel={addLbl}
            emptyLabel={emptyLbl}
            onChange={(next) => {
              setEnvDeny(next);
              void saveSection('sandbox', { env: { deny: next } });
            }}
          />
        </div>
      </div>
    </section>
  );
}
