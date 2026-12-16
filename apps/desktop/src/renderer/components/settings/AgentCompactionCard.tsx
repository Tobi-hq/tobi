/**
 * AgentCompactionCard — TOML-backed Settings card managing `[agent]`,
 * `[agent.subagents]`, and `[compaction]` parameters via deep-merged
 * `config.get` / `config.set` RPCs.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import { Tag, useFeedback } from '../ui';
import type { SettingsScope } from './model';
import {
  asFiniteNumber,
  isPlainRecord,
  mergeAndSaveTomlSection,
  readTomlSection,
} from './tomlConfigHelpers';
import { TomlNumberField } from './TomlFieldControls';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AgentCompactionCardProps {
  client: TobiRpcClient;
  scope: SettingsScope;
  onNotice: (msg: string | null) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Settings card for `[agent]`, `[agent.subagents]`, and `[compaction]`. */
export function AgentCompactionCard({
  client,
  scope,
  onNotice,
}: AgentCompactionCardProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [maxSteps, setMaxSteps] = useState<number | undefined>(undefined);
  const [maxTokens, setMaxTokens] = useState<number | undefined>(undefined);
  const [temperature, setTemperature] = useState<number | undefined>(undefined);
  const [repeatWarn, setRepeatWarn] = useState<number | undefined>(undefined);
  const [repeatBreak, setRepeatBreak] = useState<number | undefined>(undefined);

  const [subMaxSteps, setSubMaxSteps] = useState<number | undefined>(undefined);
  const [subTimeoutS, setSubTimeoutS] = useState<number | undefined>(undefined);

  const [triggerRatio, setTriggerRatio] = useState<number | undefined>(undefined);
  const [keepRecentTurns, setKeepRecentTurns] = useState<number | undefined>(undefined);
  const [contextBudget, setContextBudget] = useState<number | undefined>(undefined);

  useEffect(() => {
    let active = true;
    void (async () => {
      const [agentCfg, compCfg] = await Promise.all([
        readTomlSection(client, 'agent', scope),
        readTomlSection(client, 'compaction', scope),
      ]);
      if (!active) return;

      setMaxSteps(asFiniteNumber(agentCfg.max_steps));
      setMaxTokens(asFiniteNumber(agentCfg.max_tokens));
      setTemperature(asFiniteNumber(agentCfg.temperature));
      setRepeatWarn(asFiniteNumber(agentCfg.repeat_warn_threshold));
      setRepeatBreak(asFiniteNumber(agentCfg.repeat_break_threshold));

      const subTbl = isPlainRecord(agentCfg.subagents) ? agentCfg.subagents : {};
      setSubMaxSteps(asFiniteNumber(subTbl.max_steps));
      setSubTimeoutS(asFiniteNumber(subTbl.timeout_s));

      setTriggerRatio(asFiniteNumber(compCfg.compact_trigger_ratio));
      setKeepRecentTurns(asFiniteNumber(compCfg.keep_recent_turns));
      setContextBudget(asFiniteNumber(compCfg.context_budget));
    })();
    return () => {
      active = false;
    };
  }, [client, scope]);

  const saveSection = useCallback(
    async (sectionKey: 'agent' | 'compaction', patch: Record<string, unknown>) => {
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

  return (
    <section className="flex flex-col gap-gutter-xs">
      <div className="flex items-center gap-gutter-xs">
        <h2 className="font-label text-label-md text-on-surface-variant">
          {t('settings.agentCard.title' as MsgKey)}
        </h2>
        <Tag>{t('settings.tagNewThread')}</Tag>
      </div>

      <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-lowest px-gutter-md py-gutter-xs">
        <div className="flex flex-col divide-y divide-hairline/60 py-gutter-xs">
          <TomlNumberField
            label={t('settings.agentCard.maxSteps' as MsgKey)}
            hint={t('settings.agentCard.maxStepsHint' as MsgKey)}
            value={maxSteps}
            placeholder="30"
            min={1}
            max={500}
            onCommit={(next) => {
              setMaxSteps(next);
              void saveSection('agent', { max_steps: Math.max(1, Math.round(next)) });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.maxTokens' as MsgKey)}
            value={maxTokens}
            placeholder="8192"
            min={256}
            step={256}
            onCommit={(next) => {
              setMaxTokens(next);
              void saveSection('agent', { max_tokens: Math.max(1, Math.round(next)) });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.temperature' as MsgKey)}
            value={temperature}
            placeholder="0.2"
            min={0}
            max={2}
            step={0.05}
            onCommit={(next) => {
              setTemperature(next);
              void saveSection('agent', { temperature: next });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.repeatWarn' as MsgKey)}
            hint={t('settings.agentCard.repeatWarnHint' as MsgKey)}
            value={repeatWarn}
            placeholder="3"
            min={2}
            max={50}
            onCommit={(next) => {
              setRepeatWarn(next);
              void saveSection('agent', { repeat_warn_threshold: Math.max(2, Math.round(next)) });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.repeatBreak' as MsgKey)}
            value={repeatBreak}
            placeholder="5"
            min={3}
            max={100}
            onCommit={(next) => {
              setRepeatBreak(next);
              void saveSection('agent', { repeat_break_threshold: Math.max(3, Math.round(next)) });
            }}
          />
        </div>

        <div className="flex flex-col divide-y divide-hairline/60 py-gutter-xs">
          <span className="py-1 font-label text-label-sm text-on-surface-variant">
            {t('settings.agentCard.subagentsTitle' as MsgKey)}
          </span>
          <TomlNumberField
            label={t('settings.agentCard.subMaxSteps' as MsgKey)}
            value={subMaxSteps}
            placeholder="12"
            min={1}
            max={200}
            onCommit={(next) => {
              setSubMaxSteps(next);
              void saveSection('agent', { subagents: { max_steps: Math.max(1, Math.round(next)) } });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.subTimeout' as MsgKey)}
            value={subTimeoutS}
            placeholder="90"
            min={1}
            step={5}
            onCommit={(next) => {
              setSubTimeoutS(next);
              void saveSection('agent', { subagents: { timeout_s: Math.max(1, next) } });
            }}
          />
        </div>

        <div className="flex flex-col divide-y divide-hairline/60 py-gutter-xs">
          <span className="py-1 font-label text-label-sm text-on-surface-variant">
            {t('settings.agentCard.compactionTitle' as MsgKey)}
          </span>
          <TomlNumberField
            label={t('settings.agentCard.compactTriggerRatio' as MsgKey)}
            hint={t('settings.agentCard.compactTriggerRatioHint' as MsgKey)}
            value={triggerRatio}
            placeholder="0.72"
            min={0.1}
            max={0.99}
            step={0.02}
            onCommit={(next) => {
              setTriggerRatio(next);
              void saveSection('compaction', { compact_trigger_ratio: next });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.keepRecentTurns' as MsgKey)}
            value={keepRecentTurns}
            placeholder="3"
            min={0}
            max={50}
            onCommit={(next) => {
              setKeepRecentTurns(next);
              void saveSection('compaction', { keep_recent_turns: Math.max(0, Math.round(next)) });
            }}
          />
          <TomlNumberField
            label={t('settings.agentCard.contextBudget' as MsgKey)}
            value={contextBudget}
            placeholder="200000"
            min={4096}
            step={4096}
            onCommit={(next) => {
              setContextBudget(next);
              void saveSection('compaction', { context_budget: Math.max(1, Math.round(next)) });
            }}
          />
        </div>
      </div>
    </section>
  );
}
