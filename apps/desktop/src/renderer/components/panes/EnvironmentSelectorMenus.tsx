/**
 * EnvironmentSelectorMenus — execution environment (`local` / `cloud` / `remote`)
 * and sandbox backend dropdown menus for `NewConversationView`.
 */
import { useMemo, type CSSProperties } from 'react';
import type { SandboxBackendInfo, SandboxTargetInfo } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  ENVS,
  getAvailableEnvs,
  tierToPolicies,
  type ExecEnv,
  type SecurityTier,
} from '../Composer';
import { Icon, Tag, cx, useDismiss } from '../ui';

/** Execution environment selector pill and dropdown (`local` / `cloud` / `remote`). */
export function EnvSelectorMenu({
  env,
  remoteEndpoint,
  sandboxBackends,
  open,
  onToggle,
  onClose,
  onEnvChange,
  onSandboxBackendChange,
  onOpenRemoteDialog,
}: {
  env: ExecEnv;
  remoteEndpoint?: string;
  sandboxBackends: SandboxBackendInfo[];
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  onEnvChange: (next: ExecEnv) => void;
  onSandboxBackendChange?: (backendId: string | undefined) => void;
  onOpenRemoteDialog?: () => void;
}) {
  const { t } = useI18n();
  const envRef = useDismiss(open, onClose);
  const activeEnv = ENVS.find((e) => e.value === env) ?? ENVS[0];
  const availableEnvs = useMemo(() => getAvailableEnvs(sandboxBackends), [sandboxBackends]);

  return (
    <div ref={envRef} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={onToggle}
        className={cx(
          'inline-flex h-8 items-center gap-2 rounded-md px-2 text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container',
          open && 'bg-surface-container',
        )}
      >
        <Icon name={activeEnv.icon} size={16} className="text-on-surface-variant" />
        <span className="font-label text-label-md">{t(activeEnv.labelKey)}</span>
        <Icon name="keyboard_arrow_down" size={14} className="text-on-surface-variant/70" />
      </button>
      {open && (
        <div
          role="listbox"
          aria-label={t('onboarding.step3.environment')}
          style={{ '--tobi-origin': 'top left', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute left-0 top-9 z-20 w-72 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
        >
          {availableEnvs.map((e) => {
            const selected = e.value === env;
            return (
              <button
                key={e.value}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={() => {
                  onClose();
                  onEnvChange(e.value);
                  if (e.value === 'cloud') {
                    const cloudBackend = sandboxBackends.find(
                      (b) => b.backend_id !== 'local-os' && b.configured !== false,
                    );
                    if (cloudBackend) onSandboxBackendChange?.(cloudBackend.backend_id);
                  } else if (e.value === 'local') {
                    onSandboxBackendChange?.(undefined);
                  } else if (e.value === 'remote') {
                    onOpenRemoteDialog?.();
                  }
                }}
                className={cx(
                  'flex w-full items-start justify-between gap-gutter-xs rounded-md px-gutter-xs py-1 text-left',
                  'transition-colors duration-state-change ease-state-change hover:bg-surface-container',
                )}
              >
                <div className="flex min-w-0 items-start gap-rel-related">
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon
                      name={e.icon}
                      size={15}
                      className="text-on-surface-variant"
                    />
                  </span>
                  <div className="min-w-0">
                    <div className="font-label text-label-md text-on-surface">{t(e.labelKey)}</div>
                    <div className="font-body text-body-sm text-on-surface-variant">
                      {e.value === 'remote' && remoteEndpoint ? remoteEndpoint : t(e.hintKey)}
                    </div>
                  </div>
                </div>
                {selected && (
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon name="check" size={15} className="text-on-surface" />
                  </span>
                )}
              </button>
            );
          })}
          {onOpenRemoteDialog && (
            <div className="mt-1 border-t border-hairline pt-1">
              <button
                type="button"
                role="option"
                aria-selected={false}
                onClick={() => {
                  onClose();
                  onOpenRemoteDialog();
                }}
                className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-1 text-left text-on-surface hover:bg-surface-container"
              >
                <Icon name="settings_ethernet" size={15} className="text-on-surface-variant" />
                <span className="font-label text-label-md">
                  {remoteEndpoint ? t('newConv.configureRemote') : t('newConv.connectRemote')}
                </span>
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** Sandbox backend selector pill and dropdown showing policy compatibility. */
export function SandboxBackendMenu({
  sandboxBackends,
  sandboxBackend,
  tier,
  open,
  onToggle,
  onClose,
  onSandboxBackendChange,
}: {
  sandboxBackends: SandboxBackendInfo[];
  sandboxBackend?: string;
  tier: SecurityTier;
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  onSandboxBackendChange: (backendId: string | undefined) => void;
}) {
  const { t } = useI18n();
  const backendRef = useDismiss(open, onClose);
  const activeBackend = sandboxBackends.find((b) => b.backend_id === sandboxBackend);
  const activePolicy = tierToPolicies(tier).sandbox_policy;

  return (
    <div ref={backendRef} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={onToggle}
        className={cx(
          'inline-flex h-8 items-center gap-2 rounded-md px-2 text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container',
          open && 'bg-surface-container',
        )}
      >
        <Icon name="deployed_code" size={16} className="text-on-surface-variant" />
        <span className="font-label text-label-md">
          {activeBackend
            ? activeBackend.backend_id === 'local-os'
              ? t('newConv.sandboxBackendLocalOs')
              : activeBackend.backend_id === 'docker'
                ? t('newConv.sandboxBackendDocker')
                : (activeBackend.name ?? activeBackend.backend_id)
            : t('newConv.sandboxDefault')}
        </span>
        <Icon name="keyboard_arrow_down" size={14} className="text-on-surface-variant/70" />
      </button>
      {open && (
        <div
          role="listbox"
          aria-label={t('automations.modal.sandboxBackend')}
          style={{ '--tobi-origin': 'top left', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute left-0 top-9 z-20 w-80 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
        >
          <button
            type="button"
            role="option"
            aria-selected={!sandboxBackend}
            onClick={() => {
              onSandboxBackendChange(undefined);
              onClose();
            }}
            className="flex w-full items-center justify-between gap-2 rounded-md px-gutter-xs py-1 text-left transition-colors hover:bg-surface-container"
          >
            <div className="min-w-0">
              <div className="font-label text-label-md text-on-surface">
                {t('newConv.sandboxDefaultTitle')}
              </div>
              <div className="font-body text-body-sm text-on-surface-variant">
                {t('newConv.sandboxDefaultDesc')}
              </div>
            </div>
            {!sandboxBackend && <Icon name="check" size={15} className="text-on-surface shrink-0" />}
          </button>
          {sandboxBackends.map((b) => {
            const selected = b.backend_id === sandboxBackend;
            const supportsPolicy = b.supported_policies.includes(activePolicy);
            const displayName =
              b.backend_id === 'local-os'
                ? t('newConv.sandboxBackendLocalOs')
                : b.backend_id === 'docker'
                  ? t('newConv.sandboxBackendDocker')
                  : (b.name ?? b.backend_id);
            const displayKind =
              b.kind === 'local_os'
                ? t('newConv.sandboxKindLocalOs')
                : b.kind === 'local_container'
                  ? t('newConv.sandboxKindLocalContainer')
                  : b.kind === 'remote_cloud'
                    ? t('newConv.sandboxKindRemoteCloud')
                    : b.kind;
            const displayFsMode =
              b.fs_mode === 'host_shared'
                ? t('newConv.sandboxFsHostShared')
                : b.fs_mode === 'proxied'
                  ? t('newConv.sandboxFsProxied')
                  : b.fs_mode;
            return (
              <button
                key={b.backend_id}
                type="button"
                role="option"
                aria-selected={selected}
                disabled={!b.configured}
                onClick={() => {
                  onSandboxBackendChange(b.backend_id);
                  onClose();
                }}
                className={cx(
                  'flex w-full items-start justify-between gap-2 rounded-md px-gutter-xs py-1 text-left transition-colors',
                  b.configured ? 'hover:bg-surface-container' : 'opacity-50 cursor-not-allowed',
                )}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1">
                    <span className="font-label text-label-md text-on-surface">
                      {displayName}
                    </span>
                    <Tag>{displayKind}</Tag>
                    {!b.configured && <Tag tone="del">{t('newConv.sandboxUnconfigured')}</Tag>}
                    {b.configured && !supportsPolicy && (
                      <Tag tone="del">{t('newConv.sandboxNoPolicy', { policy: activePolicy })}</Tag>
                    )}
                  </div>
                  <div className="font-body text-body-xs text-on-surface-variant truncate">
                    {displayFsMode}
                    {b.supports_suspend_resume ? ` · ${t('newConv.sandboxSuspendResume')}` : ''}
                    {b.supports_native_checkpoint ? ` · ${t('newConv.sandboxNativeSnapshot')}` : ''}
                  </div>
                </div>
                {selected && (
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon name="check" size={15} className="text-on-surface" />
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Dropdown selecting a specific target instance/profile for a SandboxBackend supporting `list_targets`. */
export function SandboxTargetMenu({
  targets,
  selectedTargetId,
  loading,
  open,
  onToggle,
  onClose,
  onSelectTarget,
}: {
  targets: SandboxTargetInfo[];
  selectedTargetId?: string;
  loading?: boolean;
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  onSelectTarget: (targetId: string | undefined) => void;
}) {
  const { t } = useI18n();
  const ref = useDismiss(open, onClose);
  const activeTarget = selectedTargetId
    ? targets.find((x) => x.target_id === selectedTargetId)
    : undefined;

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={onToggle}
        className={cx(
          'inline-flex h-8 max-w-[200px] items-center gap-1 rounded-md px-2 text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container',
          open && 'bg-surface-container',
        )}
      >
        <Icon name="cloud" size={15} className="shrink-0 text-on-surface-variant" />
        <span className="truncate font-label text-label-md">
          {loading
            ? t('newConv.sandboxTargetLoading')
            : (activeTarget?.label ?? t('newConv.sandboxTargetDefault'))}
        </span>
        <Icon name="keyboard_arrow_down" size={14} className="shrink-0 text-on-surface-variant/70" />
      </button>
      {open && (
        <div
          role="listbox"
          aria-label={t('automations.modal.sandboxTarget')}
          style={{ '--tobi-origin': 'top left', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute left-0 top-9 z-20 max-h-72 w-72 overflow-y-auto rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
        >
          <button
            type="button"
            role="option"
            aria-selected={!selectedTargetId}
            onClick={() => {
              onSelectTarget(undefined);
              onClose();
            }}
            className="flex w-full items-center justify-between gap-2 rounded-md px-gutter-xs py-1 text-left transition-colors hover:bg-surface-container"
          >
            <div className="min-w-0">
              <div className="font-label text-label-md text-on-surface">
                {t('newConv.sandboxTargetDefault')}
              </div>
              <div className="font-body text-body-xs text-on-surface-variant">
                {t('newConv.sandboxTargetDefaultDesc')}
              </div>
            </div>
            {!selectedTargetId && <Icon name="check" size={15} className="shrink-0 text-on-surface" />}
          </button>
          {targets.length === 0 && !loading && (
            <div className="px-gutter-xs py-2 font-body text-body-xs text-on-surface-variant">
              {t('newConv.sandboxTargetEmpty')}
            </div>
          )}
          {targets.map((item) => {
            const selected = item.target_id === selectedTargetId;
            return (
              <button
                key={item.target_id}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={() => {
                  onSelectTarget(item.target_id);
                  onClose();
                }}
                className="flex w-full items-start justify-between gap-2 rounded-md px-gutter-xs py-1 text-left transition-colors hover:bg-surface-container"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1">
                    <span className="truncate font-label text-label-md text-on-surface">
                      {item.label}
                    </span>
                    {item.status && <Tag>{item.status}</Tag>}
                  </div>
                  {item.description && (
                    <div className="truncate font-body text-body-xs text-on-surface-variant">
                      {item.description}
                    </div>
                  )}
                </div>
                {selected && (
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon name="check" size={15} className="text-on-surface" />
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
