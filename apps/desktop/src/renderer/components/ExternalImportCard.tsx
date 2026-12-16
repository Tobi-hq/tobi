/**
 * ExternalImportCard — Pure-RPC card for scanning and selectively importing
 * MCP servers and `SKILL.md` skills from Claude Code (`~/.claude*`) and Codex
 * (`~/.codex*`), shared between Onboarding Step 3 and Settings › Extensions.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type {
  ExternalImportSourceId,
  ExternalMcpCandidate,
  ExternalSkillCandidate,
  ImportApplyResult,
  ImportScanResult,
} from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { Button, Checkbox, ExpandChevron, Expandable, Icon, Tag, useFeedback } from './ui';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function sourceLabel(src: ExternalImportSourceId): string {
  return src === 'claude_code' ? 'Claude Code' : 'Codex';
}

function mcpSubtitle(m: ExternalMcpCandidate): string {
  if (m.transport === 'stdio') {
    const args = m.args && m.args.length > 0 ? ` ${m.args.join(' ')}` : '';
    return `${m.command ?? ''}${args}`.trim();
  }
  return m.url ?? m.transport;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

export interface ExternalImportCardProps {
  client: TobiRpcClient;
  mode: 'onboarding' | 'settings';
  onImported?: (res: ImportApplyResult) => void;
}

/** Interactive selector to import MCP servers & skills from Claude Code / Codex. */
export function ExternalImportCard({ client, mode, onImported }: ExternalImportCardProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [scanning, setScanning] = useState(true);
  const [applying, setApplying] = useState(false);
  const [scan, setScan] = useState<ImportScanResult | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(mode === 'settings');
  const [selectedMcp, setSelectedMcp] = useState<Set<string>>(() => new Set());
  const [selectedSkills, setSelectedSkills] = useState<Set<string>>(() => new Set());
  const [overwrite, setOverwrite] = useState(false);
  const [lastResult, setLastResult] = useState<ImportApplyResult | null>(null);

  const runScan = useCallback(async () => {
    setScanning(true);
    setScanError(null);
    try {
      const res = await client.call('import.scan', {});
      setScan(res);
      setSelectedMcp(new Set(res.mcp_servers.filter((m) => !m.already_exists).map((m) => m.id)));
      setSelectedSkills(new Set(res.skills.filter((s) => !s.already_exists).map((s) => s.id)));
    } catch (e) {
      setScanError(e instanceof Error ? e.message : String(e));
    } finally {
      setScanning(false);
    }
  }, [client]);

  useEffect(() => {
    void runScan();
  }, [runScan]);

  const mcpList: ExternalMcpCandidate[] = scan?.mcp_servers ?? [];
  const skillList: ExternalSkillCandidate[] = scan?.skills ?? [];
  const totalDetected = mcpList.length + skillList.length;

  const hasExisting = useMemo(
    () => mcpList.some((m) => m.already_exists) || skillList.some((s) => s.already_exists),
    [mcpList, skillList],
  );

  const detectedSourceLabels = useMemo(
    () =>
      (scan?.sources ?? [])
        .filter((s) => s.detected)
        .map((s) => s.label)
        .join(' · '),
    [scan],
  );

  const selectedCount = selectedMcp.size + selectedSkills.size;

  const toggleMcp = useCallback((id: string, checked: boolean) => {
    setSelectedMcp((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const toggleSkill = useCallback((id: string, checked: boolean) => {
    setSelectedSkills((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const handleApply = useCallback(async () => {
    if (applying || selectedCount === 0) return;
    setApplying(true);
    setScanError(null);
    try {
      const res = await client.call('import.apply', {
        mcp_ids: Array.from(selectedMcp),
        skill_ids: Array.from(selectedSkills),
        overwrite,
      });
      setLastResult(res);
      toast(
        t('onboarding.import.doneToast', {
          mcp: res.imported_mcp.length,
          skills: res.imported_skills.length,
        }),
        { tone: 'success' },
      );
      onImported?.(res);
      await runScan();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setScanError(msg);
      toast(msg, { tone: 'error' });
    } finally {
      setApplying(false);
    }
  }, [applying, client, onImported, overwrite, runScan, selectedCount, selectedMcp, selectedSkills, t, toast]);

  if (mode === 'onboarding' && (scanning || (!scanError && totalDetected === 0))) {
    return null;
  }

  return (
    <section className="flex flex-col gap-gutter-sm rounded-xl border border-hairline bg-surface-container-low/50 p-inset-md">
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="flex min-w-0 flex-1 items-center gap-gutter-xs text-left"
        >
          <ExpandChevron open={expanded} size={16} className="shrink-0 text-on-surface-variant" />
          <Icon name="download" size={16} className="shrink-0 text-on-surface-variant" />
          <div className="flex min-w-0 flex-col gap-gutter-2xs">
            <span className="font-title text-title-sm text-on-surface">
              {t('onboarding.import.title')}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {totalDetected > 0
                ? t('onboarding.import.detectedSummary', {
                    sources: detectedSourceLabels || 'Claude Code / Codex',
                    mcp: mcpList.length,
                    skills: skillList.length,
                  })
                : t('onboarding.import.subtitle')}
            </span>
          </div>
        </button>

        {mode === 'settings' && (
          <Button
            variant="ghost"
            size="sm"
            icon="refresh"
            spinIcon
            loading={scanning}
            onClick={() => void runScan()}
          >
            {t('onboarding.import.rescan')}
          </Button>
        )}
      </div>

      <Expandable open={expanded}>
        <div className="flex flex-col gap-gutter-sm border-t border-hairline/70 pt-gutter-sm">
          {scanError && (
            <div className="rounded border border-error/30 bg-error-container/30 px-gutter-sm py-gutter-xs font-body text-body-sm text-error">
              {scanError}
            </div>
          )}

          {totalDetected === 0 && !scanning && !scanError && (
            <p className="font-body text-body-sm text-on-surface-variant">
              {t('onboarding.import.empty')}
            </p>
          )}

          {mcpList.length > 0 && (
            <div className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('onboarding.import.mcpSection', { count: mcpList.length })}
              </span>
              <div className="flex flex-col gap-gutter-xs">
                {mcpList.map((m) => (
                  <div
                    key={m.id}
                    className="rounded-lg border border-hairline/80 bg-surface-container-lowest px-gutter-sm py-gutter-xs"
                  >
                    <Checkbox
                      checked={selectedMcp.has(m.id)}
                      onChange={(next) => toggleMcp(m.id, next)}
                      label={
                        <span className="flex flex-wrap items-center gap-gutter-xs">
                          <span className="font-title text-title-sm text-on-surface">{m.name}</span>
                          <Tag>{sourceLabel(m.source)}</Tag>
                          <Tag>{m.transport}</Tag>
                          {m.already_exists && (
                            <Tag tone="running">{t('onboarding.import.alreadyInTobi')}</Tag>
                          )}
                        </span>
                      }
                      description={
                        <span className="flex flex-col gap-gutter-2xs">
                          <span className="truncate font-code text-code-sm text-on-surface-variant">
                            {mcpSubtitle(m)}
                          </span>
                          {m.env_keys.length > 0 && (
                            <span className="font-body text-body-sm text-on-surface-variant">
                              {t('onboarding.import.envKeys', { keys: m.env_keys.join(', ') })}
                            </span>
                          )}
                        </span>
                      }
                    />
                  </div>
                ))}
              </div>
            </div>
          )}

          {skillList.length > 0 && (
            <div className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('onboarding.import.skillsSection', { count: skillList.length })}
              </span>
              <div className="flex flex-col gap-gutter-xs">
                {skillList.map((s) => (
                  <div
                    key={s.id}
                    className="rounded-lg border border-hairline/80 bg-surface-container-lowest px-gutter-sm py-gutter-xs"
                  >
                    <Checkbox
                      checked={selectedSkills.has(s.id)}
                      onChange={(next) => toggleSkill(s.id, next)}
                      label={
                        <span className="flex flex-wrap items-center gap-gutter-xs">
                          <span className="font-title text-title-sm text-on-surface">{s.name}</span>
                          <Tag>{sourceLabel(s.source)}</Tag>
                          {s.already_exists && (
                            <Tag tone="running">{t('onboarding.import.alreadyInTobi')}</Tag>
                          )}
                        </span>
                      }
                      description={
                        <span className="line-clamp-2 font-body text-body-sm text-on-surface-variant">
                          {s.description}
                        </span>
                      }
                    />
                  </div>
                ))}
              </div>
            </div>
          )}

          {totalDetected > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-gutter-xs pt-gutter-2xs">
              <div>
                {hasExisting && (
                  <Checkbox
                    checked={overwrite}
                    onChange={setOverwrite}
                    label={
                      <span className="font-body text-body-sm text-on-surface-variant">
                        {t('onboarding.import.overwrite')}
                      </span>
                    }
                  />
                )}
              </div>

              <Button
                variant="secondary"
                size="sm"
                icon="download"
                loading={applying}
                disabled={selectedCount === 0}
                onClick={() => void handleApply()}
              >
                {t('onboarding.import.applyBtn', { count: selectedCount })}
              </Button>
            </div>
          )}

          {lastResult && (lastResult.imported_mcp.length > 0 || lastResult.imported_skills.length > 0) && (
            <div className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs font-body text-body-sm text-on-surface-variant">
              {t('onboarding.import.doneNotice', {
                mcp: lastResult.imported_mcp.length,
                skills: lastResult.imported_skills.length,
              })}
            </div>
          )}
        </div>
      </Expandable>
    </section>
  );
}
