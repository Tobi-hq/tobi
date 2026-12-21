/**
 * ComposerRightControls — plan mode toggle, security tier / execution env
 * selector (with honest `sandboxEnforcement` indicator), isolated
 * `LiveTpsBadge`, telemetry context ring, and send/stop button.
 */
import { memo, useEffect, useState, type CSSProperties, type RefObject } from 'react';
import type { PluginUiViewDescriptor, SandboxBackendInfo, Telemetry } from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import {
  COMPOSER_ACTIONS_CHANGED_EVENT,
  getPluginComposerActions,
  type PluginComposerAction,
} from '../../state/composerActions';
import { TelemetryDrawer } from '../TelemetryDrawer';
import { Icon, Switch, Tooltip, cx } from '../ui';
import {
  AGENT_MODES,
  ContextRingIcon,
  ENVS,
  OptionRow,
  TIERS,
  getAvailableEnvs,
  type AgentMode,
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
  llmAutoApprove = false,
  onToggleLlmAutoApprove,
  approverModelLabel,
  telemetryRef,
  telemetryOpen,
  ctxPct,
  ctxRatio,
  onToggleTelemetry,
  telemetry,
  tpsInfo,
  streamStore,
  onCloseTelemetry,
  onOpenContextDetails,
  client,
  threadId,
  provider,
  statusHudViews,
  sandboxBackends = [],
  modeRef,
  modeOpen = false,
  onToggleMode,
  onCloseMode,
  agentMode = 'normal',
  onAgentModeChange,
  running,
  onCancel,
  canSend,
  canQueue = false,
  onSubmit,
  draftText = '',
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
  llmAutoApprove?: boolean;
  onToggleLlmAutoApprove?: (next: boolean) => void;
  approverModelLabel?: string;
  telemetryRef: RefObject<HTMLDivElement>;
  telemetryOpen: boolean;
  ctxPct: string | null;
  ctxRatio: number;
  onToggleTelemetry: () => void;
  telemetry?: Telemetry | null;
  tpsInfo?: LiveTpsInfo | null;
  streamStore?: LiveTpsStreamSource | null;
  onCloseTelemetry?: () => void;
  onOpenContextDetails?: () => void;
  client?: TobiRpcClient;
  threadId?: string | null;
  provider?: string;
  statusHudViews?: PluginUiViewDescriptor[];
  sandboxBackends?: SandboxBackendInfo[];
  modeRef: RefObject<HTMLDivElement>;
  modeOpen?: boolean;
  onToggleMode?: () => void;
  onCloseMode?: () => void;
  agentMode?: AgentMode;
  onAgentModeChange?: (next: AgentMode) => void;
  running: boolean;
  onCancel?: () => void;
  canSend: boolean;
  canQueue?: boolean;
  onSubmit: () => void;
  draftText?: string;
}) {
  const { t } = useI18n();
  const [pluginActions, setPluginActions] = useState<PluginComposerAction[]>(() =>
    getPluginComposerActions(),
  );
  useEffect(() => {
    const sync = () => setPluginActions(getPluginComposerActions());
    window.addEventListener(COMPOSER_ACTIONS_CHANGED_EVENT, sync);
    return () => window.removeEventListener(COMPOSER_ACTIONS_CHANGED_EVENT, sync);
  }, []);
  const visibleEnvs = getAvailableEnvs(sandboxBackends);
  const activeMode = AGENT_MODES.find((m) => m.value === agentMode) ?? AGENT_MODES[0];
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
          {onAgentModeChange && (
            <div ref={modeRef} className="relative">
              <Tooltip
                label={`${t(activeMode.labelKey)} — ${t(activeMode.hintKey)}`}
                disabled={modeOpen}
              >
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={modeOpen}
                  aria-label={`${t('composer.agentMode')}: ${t(activeMode.labelKey)}`}
                  onClick={onToggleMode}
                  className={cx(
                    'inline-flex h-8 items-center gap-1 rounded-md px-2 font-label text-label-sm transition-colors duration-state-change ease-state-change',
                    agentMode === 'plan'
                      ? 'bg-primary/12 text-primary border border-primary/30'
                      : agentMode === 'goal'
                        ? 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border border-amber-500/35'
                        : modeOpen
                          ? 'bg-surface-container text-on-surface'
                          : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                  )}
                >
                  <Icon name={activeMode.icon} size={15} />
                  <span className="hidden md:inline">{t(activeMode.labelKey)}</span>
                  <Icon name="expand_more" size={14} className="opacity-70" />
                </button>
              </Tooltip>

              {modeOpen && (
                <div
                  role="menu"
                  aria-label={t('composer.agentMode')}
                  style={{ '--tobi-origin': 'bottom right', '--tobi-enter-y': '6px' } as CSSProperties}
                  className="tobi-popover-in absolute right-0 bottom-10 z-30 w-64 rounded-lg border border-hairline bg-surface-container-lowest shadow-popover p-1 flex flex-col gap-0"
                >
                  <div className="px-gutter-xs py-gutter-2xs">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('composer.agentMode')}
                    </span>
                  </div>
                  {AGENT_MODES.map((item) => (
                    <OptionRow
                      key={item.value}
                      icon={item.icon}
                      label={t(item.labelKey)}
                      hint={t(item.hintKey)}
                      selected={item.value === agentMode}
                      onSelect={() => {
                        onAgentModeChange(item.value);
                        onCloseMode?.();
                      }}
                    />
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Security tier & env button */}
          <div ref={tierRef} className="relative">
            <Tooltip
              label={
                isolationBadgeLabel
                  ? `${t(activeTier.labelKey)} · ${isolationBadgeLabel}${isolationDetail ? ` — ${isolationDetail}` : ''}`
                  : tier === 'sandbox' && llmAutoApprove
                    ? `${t(activeTier.labelKey)} · ${t('composer.llmAutoApprove')} · ${t(activeEnv.labelKey)}`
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
                  hasNonOsIsolation || (tier === 'sandbox' && llmAutoApprove) ? 'px-2' : 'w-8',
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
                {tier === 'sandbox' && llmAutoApprove && (
                  <Icon name="auto_awesome" size={14} className="text-primary" />
                )}
                {hasNonOsIsolation && (
                  <span className="hidden lg:inline font-label text-label-sm text-amber-700 dark:text-amber-400 whitespace-nowrap">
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

                {onToggleLlmAutoApprove && (
                  <div className="border-t border-hairline px-gutter-xs py-gutter-xs flex items-center justify-between gap-gutter-sm">
                    <div className="flex min-w-0 items-start gap-gutter-xs">
                      <Icon
                        name="auto_awesome"
                        size={16}
                        className={cx(
                          'mt-1 shrink-0',
                          tier === 'sandbox' && llmAutoApprove
                            ? 'text-primary'
                            : 'text-on-surface-variant',
                        )}
                      />
                      <div className="flex min-w-0 flex-col">
                        <span className="font-label text-label-md text-on-surface">
                          {t('composer.llmAutoApprove')}
                        </span>
                        <span className="font-body text-body-sm text-on-surface-variant">
                          {tier === 'sandbox'
                            ? `${t('composer.llmAutoApproveHint')} (${approverModelLabel?.trim() || t('composer.llmAutoApproveModelDefault')})`
                            : t('composer.llmAutoApproveSandboxOnly')}
                        </span>
                      </div>
                    </div>
                    <Switch
                      checked={llmAutoApprove}
                      onChange={onToggleLlmAutoApprove}
                      label={t('composer.llmAutoApprove')}
                    />
                  </div>
                )}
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
              onOpenContextDetails={onOpenContextDetails}
              client={client}
              threadId={threadId}
              provider={provider}
              statusHudViews={statusHudViews}
            />
          </div>
        </>
      )}

      {pluginActions.length > 0 && (
        <div className="flex items-center gap-1">
          {pluginActions.map((act) => (
            <Tooltip key={act.fullId} label={act.tooltip ?? act.label}>
              <button
                type="button"
                aria-label={act.tooltip ?? act.label}
                disabled={act.disabled}
                onClick={() => act.onTrigger(draftText)}
                className={cx(
                  'inline-flex h-8 items-center gap-1 rounded-md px-2 font-label text-label-sm transition-colors duration-state-change ease-state-change',
                  act.disabled
                    ? 'cursor-not-allowed text-on-surface-variant/50'
                    : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                )}
              >
                {act.icon && <Icon name={act.icon} size={15} />}
                <span className="max-w-[120px] truncate">{act.label}</span>
              </button>
            </Tooltip>
          ))}
        </div>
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
