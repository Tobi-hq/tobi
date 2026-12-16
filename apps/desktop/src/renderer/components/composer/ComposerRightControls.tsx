/**
 * ComposerRightControls — plan mode toggle, security tier / execution env
 * selector (with honest `sandboxEnforcement` indicator), isolated
 * `LiveTpsBadge`, telemetry context ring, and send/stop button.
 */
import { memo, type CSSProperties, type RefObject } from 'react';
import type { PluginUiViewDescriptor, SandboxBackendInfo, Telemetry } from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import { TelemetryDrawer } from '../TelemetryDrawer';
import { Icon, Tooltip, cx } from '../ui';
import {
  ContextRingIcon,
  ENVS,
  OptionRow,
  TIERS,
  getAvailableEnvs,
  type ExecEnv,
  type SandboxEnforcementInfo,
  type SecurityTier,
} from './composerMeta';
import { LiveTpsBadge } from './LiveTpsBadge';
import type { LiveTpsInfo, LiveTpsStreamSource } from './useLiveTps';

/** Render right-aligned composer toolbar controls and send/stop actions. */
export const ComposerRightControls = memo(function ComposerRightControls({
  compact,
  tierRef,
  tierOpen,
  activeTier,
  activeEnv,
  env,
  tier,
  sandboxEnforcement,
  onToggleTier,
  onEnvChange,
  onCloseTier,
  onConfigureRemote,
  onTierChange,
  telemetryRef,
  telemetryOpen,
  ctxPct,
  ctxRatio,
  onToggleTelemetry,
  telemetry,
  tpsInfo,
  streamStore,
  onCloseTelemetry,
  client,
  threadId,
  statusHudViews,
  sandboxBackends = [],
  planMode = false,
  onTogglePlanMode,
  running,
  onCancel,
  canSend,
  canQueue = false,
  onSubmit,
}: {
  compact: boolean;
  tierRef: RefObject<HTMLDivElement>;
  tierOpen: boolean;
  activeTier: (typeof TIERS)[number];
  activeEnv: (typeof ENVS)[number];
  env: ExecEnv;
  tier: SecurityTier;
  sandboxEnforcement?: SandboxEnforcementInfo | null;
  onToggleTier: () => void;
  onEnvChange?: (next: ExecEnv) => void;
  onCloseTier: () => void;
  onConfigureRemote?: () => void;
  onTierChange: (next: SecurityTier) => void;
  telemetryRef: RefObject<HTMLDivElement>;
  telemetryOpen: boolean;
  ctxPct: string | null;
  ctxRatio: number;
  onToggleTelemetry: () => void;
  telemetry?: Telemetry | null;
  tpsInfo?: LiveTpsInfo | null;
  streamStore?: LiveTpsStreamSource | null;
  onCloseTelemetry?: () => void;
  client?: TobiRpcClient;
  threadId?: string | null;
  statusHudViews?: PluginUiViewDescriptor[];
  sandboxBackends?: SandboxBackendInfo[];
  planMode?: boolean;
  onTogglePlanMode?: () => void;
  running: boolean;
  onCancel?: () => void;
  canSend: boolean;
  canQueue?: boolean;
  onSubmit: () => void;
}) {
  const { t } = useI18n();
  const visibleEnvs = getAvailableEnvs(sandboxBackends);
  const isolationLevel = sandboxEnforcement?.isolation_level;
  const hasNonOsIsolation = Boolean(isolationLevel && isolationLevel !== 'os_enforced');
  const isOsEnforced = isolationLevel === 'os_enforced';
  const isolationBadgeLabel = hasNonOsIsolation
    ? t('composer.isolationProcessApproval' as MsgKey)
    : isOsEnforced
      ? t('composer.isolationOsEnforced' as MsgKey)
      : null;
  const isolationDetail =
    sandboxEnforcement?.reason?.trim() ||
    (hasNonOsIsolation ? t('composer.isolationProcessApprovalHint' as MsgKey) : '');

  return (
    <div className="flex shrink-0 items-center gap-1">
      {!compact && (
        <>
          {onTogglePlanMode && (
            <Tooltip label={planMode ? t('composer.planModeOnHint') : t('composer.planModeOffHint')}>
              <button
                type="button"
                aria-pressed={planMode}
                aria-label={t('composer.planMode')}
                onClick={onTogglePlanMode}
                className={cx(
                  'inline-flex h-8 items-center gap-1 rounded-md px-2 font-label text-label-sm transition-colors duration-state-change ease-state-change',
                  planMode
                    ? 'bg-primary/12 text-primary border border-primary/30'
                    : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                )}
              >
                <Icon name="assignment" size={15} />
                <span className="hidden md:inline">{t('composer.planMode')}</span>
              </button>
            </Tooltip>
          )}

          {/* Security tier & env button */}
          <div ref={tierRef} className="relative">
            <Tooltip
              label={
                isolationBadgeLabel
                  ? `${t(activeTier.labelKey)} · ${isolationBadgeLabel}${isolationDetail ? ` — ${isolationDetail}` : ''}`
                  : `${t(activeTier.labelKey)} · ${t(activeEnv.labelKey)}`
              }
              disabled={tierOpen}
            >
              <button
                type="button"
                aria-label={`${t('composer.securityTier')}: ${t(activeTier.labelKey)}`}
                aria-expanded={tierOpen}
                aria-haspopup="dialog"
                onClick={onToggleTier}
                className={cx(
                  'inline-flex h-8 items-center justify-center gap-1 rounded-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container hover:text-on-surface',
                  hasNonOsIsolation ? 'px-2' : 'w-8',
                  tierOpen && 'bg-surface-container text-on-surface',
                )}
              >
                <Icon
                  name={activeTier.icon}
                  size={18}
                  className={cx(
                    hasNonOsIsolation && 'text-amber-600 dark:text-amber-400',
                    isOsEnforced && 'text-diff-add',
                  )}
                />
                {hasNonOsIsolation && (
                  <span className="hidden lg:inline font-label text-[11px] text-amber-700 dark:text-amber-400 whitespace-nowrap">
                    {isolationBadgeLabel}
                  </span>
                )}
              </button>
            </Tooltip>

            {tierOpen && (
              <div
                role="dialog"
                aria-label="Execution Environment and Security Tier"
                style={{ '--tobi-origin': 'bottom right', '--tobi-enter-y': '6px' } as CSSProperties}
                className="tobi-popover-in absolute right-0 bottom-10 z-30 w-80 rounded-lg border border-hairline bg-surface-container-lowest shadow-popover p-1 flex flex-col gap-1"
              >
                {isolationBadgeLabel && (
                  <div
                    className={cx(
                      'mx-inset-micro mt-inset-micro rounded-md border px-inset-xs py-inset-xs text-[11px]',
                      hasNonOsIsolation
                        ? 'border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-300'
                        : 'border-diff-add/35 bg-diff-add-bg text-diff-add',
                    )}
                  >
                    <div className="font-label font-medium">{isolationBadgeLabel}</div>
                    {isolationDetail && (
                      <div className="mt-rel-tight font-body opacity-90">{isolationDetail}</div>
                    )}
                  </div>
                )}

                <div className="flex flex-col gap-0">
                  <div className="px-gutter-xs py-gutter-2xs">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('composer.execEnv')}
                    </span>
                  </div>
                  {visibleEnvs.map((e) => (
                    <OptionRow
                      key={e.value}
                      icon={e.icon}
                      label={t(e.labelKey)}
                      hint={t(e.hintKey)}
                      selected={e.value === env}
                      onSelect={() => {
                        onEnvChange?.(e.value);
                        if (e.value === 'remote') {
                          onCloseTier();
                          onConfigureRemote?.();
                        }
                      }}
                    />
                  ))}
                </div>

                <div className="border-t border-hairline pt-gutter-xs flex flex-col gap-0">
                  <div className="px-gutter-xs py-gutter-2xs">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('composer.securityTier')}
                    </span>
                  </div>
                  {TIERS.map((item) => (
                    <OptionRow
                      key={item.value}
                      icon={item.icon}
                      label={t(item.labelKey)}
                      hint={t(item.hintKey)}
                      selected={item.value === tier}
                      onSelect={() => {
                        onTierChange(item.value);
                        onCloseTier();
                      }}
                    />
                  ))}
                </div>
              </div>
            )}
          </div>

          <LiveTpsBadge
            tpsInfo={tpsInfo}
            streamStore={streamStore}
            running={running}
            telemetry={telemetry}
            threadId={threadId ?? ''}
            telemetryOpen={telemetryOpen}
            onToggleTelemetry={onToggleTelemetry}
          />

          <div ref={telemetryRef} className="relative">
            <Tooltip
              label={
                ctxPct
                  ? `${t('telemetry.contextWindow')} · ${ctxPct}`
                  : t('telemetry.contextWindow')
              }
              disabled={telemetryOpen}
            >
              <button
                type="button"
                aria-label={t('telemetry.contextWindow')}
                aria-expanded={telemetryOpen}
                aria-haspopup="dialog"
                onClick={onToggleTelemetry}
                className={cx(
                  'inline-flex h-8 w-8 items-center justify-center rounded-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container hover:text-on-surface',
                  telemetryOpen && 'bg-surface-container text-on-surface',
                )}
              >
                <ContextRingIcon ratio={ctxRatio} />
              </button>
            </Tooltip>

            <TelemetryDrawer
              telemetry={telemetry ?? null}
              open={telemetryOpen}
              onClose={onCloseTelemetry}
              client={client}
              threadId={threadId}
              statusHudViews={statusHudViews}
            />
          </div>
        </>
      )}

      {running ? (
        <div className="flex items-center gap-1">
          {canQueue && (
            <Tooltip label={t('composer.queueMessage')}>
              <button
                type="button"
                aria-label={t('composer.queueMessage')}
                onClick={onSubmit}
                className="inline-flex items-center justify-center w-8 h-8 rounded-full bg-surface-container-highest text-on-surface transition-colors duration-state-change ease-state-change hover:bg-primary hover:text-on-primary"
              >
                <Icon name="arrow_upward" size={18} />
              </button>
            </Tooltip>
          )}
          <Tooltip label={t('composer.stop')}>
            <button
              type="button"
              aria-label={t('composer.stop')}
              onClick={onCancel}
              className="inline-flex items-center justify-center w-8 h-8 rounded-full bg-primary text-on-primary transition-colors duration-state-change ease-state-change hover:bg-on-secondary-container"
            >
              <Icon name="stop" size={18} />
            </button>
          </Tooltip>
        </div>
      ) : (
        <Tooltip label={t('composer.send')} disabled={!canSend}>
          <button
            type="button"
            aria-label={t('composer.send')}
            disabled={!canSend}
            onClick={onSubmit}
            className={cx(
              'inline-flex items-center justify-center w-8 h-8 rounded-full transition-colors duration-state-change ease-state-change',
              canSend
                ? 'bg-primary text-on-primary hover:bg-on-secondary-container'
                : 'bg-surface-container-highest text-on-surface-variant cursor-not-allowed',
            )}
          >
            <Icon name="arrow_upward" size={18} />
          </button>
        </Tooltip>
      )}
    </div>
  );
});
