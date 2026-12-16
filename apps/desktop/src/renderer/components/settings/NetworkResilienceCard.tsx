/**
 * NetworkResilienceCard — collapsible Settings card under Advanced managing
 * `[retry]` (`max_retries`, `base_delay_s`, `max_delay_s`), `[pricing].offline`,
 * and `[trace]` (`extra_redact_patterns`, `extra_sensitive_env_vars`).
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import { ExpandChevron, Expandable, Switch, useFeedback } from '../ui';
import type { SettingsScope } from './model';
import {
  asFiniteNumber,
  asStringList,
  mergeAndSaveTomlSection,
  readTomlSection,
} from './tomlConfigHelpers';
import { PatternListEditor, TomlNumberField } from './TomlFieldControls';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface NetworkResilienceCardProps {
  client: TobiRpcClient;
  scope: SettingsScope;
  onNotice: (msg: string | null) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Collapsible Advanced card for `[retry]`, `[pricing].offline`, and `[trace]`. */
export function NetworkResilienceCard({
  client,
  scope,
  onNotice,
}: NetworkResilienceCardProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [expanded, setExpanded] = useState(false);
  const [maxRetries, setMaxRetries] = useState<number | undefined>(undefined);
  const [baseDelayS, setBaseDelayS] = useState<number | undefined>(undefined);
  const [maxDelayS, setMaxDelayS] = useState<number | undefined>(undefined);
  const [pricingOffline, setPricingOffline] = useState(false);
  const [redactPatterns, setRedactPatterns] = useState<string[]>([]);
  const [sensitiveEnvVars, setSensitiveEnvVars] = useState<string[]>([]);

  useEffect(() => {
    let active = true;
    void (async () => {
      const [retryCfg, pricingCfg, traceCfg] = await Promise.all([
        readTomlSection(client, 'retry', scope),
        readTomlSection(client, 'pricing', scope),
        readTomlSection(client, 'trace', scope),
      ]);
      if (!active) return;

      setMaxRetries(asFiniteNumber(retryCfg.max_retries));
      setBaseDelayS(asFiniteNumber(retryCfg.base_delay_s));
      setMaxDelayS(asFiniteNumber(retryCfg.max_delay_s));
      setPricingOffline(pricingCfg.offline === true);
      setRedactPatterns(asStringList(traceCfg.extra_redact_patterns));
      setSensitiveEnvVars(asStringList(traceCfg.extra_sensitive_env_vars));
    })();
    return () => {
      active = false;
    };
  }, [client, scope]);

  const saveSection = useCallback(
    async (sectionKey: 'retry' | 'pricing' | 'trace', patch: Record<string, unknown>) => {
      const res = await mergeAndSaveTomlSection(client, sectionKey, patch, scope);
      if (!res.ok) {
        onNotice(t('settings.savedLocallyRejected', { error: res.error ?? 'unknown error' }));
        return;
      }
      toast(t('common.saved'), { tone: 'success' });
    },
    [client, onNotice, scope, t, toast],
  );

  return (
    <section className="flex flex-col gap-gutter-xs">
      <div className="overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full items-center justify-between gap-rel-sibling bg-surface-container-low/60 px-inset-md py-inset-sm text-left transition-colors hover:bg-surface-container"
        >
          <div className="flex min-w-0 flex-col gap-rel-tight">
            <span className="font-title text-title-sm text-on-surface">
              {t('settings.networkCard.title' as MsgKey)}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('settings.networkCard.subtitle' as MsgKey)}
            </span>
          </div>
          <ExpandChevron open={expanded} size={16} className="shrink-0 text-on-surface-variant" />
        </button>

        <Expandable open={expanded}>
          <div className="flex flex-col divide-y divide-hairline border-t border-hairline px-gutter-md py-gutter-xs">
            <div className="flex flex-col divide-y divide-hairline/60 py-gutter-xs">
              <span className="py-1 font-label text-label-sm text-on-surface-variant">
                {t('settings.networkCard.retryTitle' as MsgKey)}
              </span>
              <TomlNumberField
                label={t('settings.networkCard.maxRetries' as MsgKey)}
                value={maxRetries}
                placeholder="3"
                min={0}
                max={20}
                onCommit={(next) => {
                  setMaxRetries(next);
                  void saveSection('retry', { max_retries: Math.max(0, Math.round(next)) });
                }}
              />
              <TomlNumberField
                label={t('settings.networkCard.baseDelay' as MsgKey)}
                value={baseDelayS}
                placeholder="0.5"
                min={0}
                step={0.1}
                onCommit={(next) => {
                  setBaseDelayS(next);
                  void saveSection('retry', { base_delay_s: Math.max(0, next) });
                }}
              />
              <TomlNumberField
                label={t('settings.networkCard.maxDelay' as MsgKey)}
                value={maxDelayS}
                placeholder="8.0"
                min={0}
                step={0.5}
                onCommit={(next) => {
                  setMaxDelayS(next);
                  void saveSection('retry', { max_delay_s: Math.max(0, next) });
                }}
              />
            </div>

            <div className="flex items-center justify-between gap-rel-group py-inset-sm">
              <div className="flex min-w-0 flex-col gap-rel-tight">
                <span className="font-body text-body-md text-on-surface">
                  {t('settings.networkCard.pricingOffline' as MsgKey)}
                </span>
                <span className="font-body text-body-sm text-on-surface-variant">
                  {t('settings.networkCard.pricingOfflineHint' as MsgKey)}
                </span>
              </div>
              <Switch
                checked={pricingOffline}
                label={t('settings.networkCard.pricingOffline' as MsgKey)}
                onChange={(next) => {
                  setPricingOffline(next);
                  void saveSection('pricing', { offline: next });
                }}
              />
            </div>

            <div className="flex flex-col gap-gutter-xs py-gutter-sm">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('settings.networkCard.traceTitle' as MsgKey)}
              </span>
              <PatternListEditor
                label={t('settings.networkCard.redactPatterns' as MsgKey)}
                hint={t('settings.networkCard.redactPatternsHint' as MsgKey)}
                items={redactPatterns}
                placeholder="INTERNAL_TOKEN_[A-Z0-9]+"
                addLabel={t('settings.tomlCommon.add' as MsgKey)}
                emptyLabel={t('settings.tomlCommon.empty' as MsgKey)}
                onChange={(next) => {
                  setRedactPatterns(next);
                  void saveSection('trace', { extra_redact_patterns: next });
                }}
              />
              <PatternListEditor
                label={t('settings.networkCard.sensitiveEnvVars' as MsgKey)}
                hint={t('settings.networkCard.sensitiveEnvVarsHint' as MsgKey)}
                items={sensitiveEnvVars}
                placeholder="CORP_SSO_SECRET"
                addLabel={t('settings.tomlCommon.add' as MsgKey)}
                emptyLabel={t('settings.tomlCommon.empty' as MsgKey)}
                onChange={(next) => {
                  setSensitiveEnvVars(next);
                  void saveSection('trace', { extra_sensitive_env_vars: next });
                }}
              />
            </div>
          </div>
        </Expandable>
      </div>
    </section>
  );
}
