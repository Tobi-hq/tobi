/**
 * CommandDiagnosticsBodies — visual body renderers for `/doctor`, `/status`,
 * `/skills`, `/agents`, and `/tasks` inside `CommandResultCard`.
 */
import type { CommandExecuteResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { SpecCell, parseKvTokens } from '../commandCardHelpers';
import { Icon, Tag } from '../ui';

/** Visual `/doctor` health check report card list. */
export function DoctorBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const report = data?.report;
  if (!report || !Array.isArray(report.checks)) return null;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <Tag tone={report.ok ? 'add' : 'del'}>
          {report.ok ? t('commandOutput.healthy') : t('commandOutput.issuesFound')}
        </Tag>
      </div>
      <div className="flex flex-col gap-1">
        {report.checks.map((c, idx) => (
          <div
            key={`${c.name}-${idx}`}
            className="flex items-start gap-rel-related rounded-md border border-hairline bg-surface-container-low/50 p-inset-xs"
          >
            <span className="inline-flex h-5 shrink-0 items-center">
              <Icon
                name={c.ok ? 'check_circle' : 'error'}
                size={15}
                className={c.ok ? 'text-diff-add' : 'text-diff-del'}
              />
            </span>
            <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
              <span className="font-title text-title-sm text-on-surface">{c.name}</span>
              <span className="font-body text-body-sm text-on-surface-variant">{c.detail}</span>
              {c.hint && (
                <span className="mt-rel-tight self-start rounded-sm bg-surface-container px-inset-micro py-0 font-code text-[11px] text-on-surface-variant">
                  {t('commandOutput.hintLabel', { hint: c.hint })}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

/** Visual `/status` key/value grid parsed from command text. */
export function StatusBody({ text }: { text: string }) {
  const { t } = useI18n();
  const kv = parseKvTokens(text);
  if (!kv.thread_id && !kv.model && !kv.profile) return null;

  return (
    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
      <SpecCell label={t('commandOutput.threadId')} value={kv.thread_id || '-'} mono />
      <SpecCell label={t('commandOutput.headSeq')} value={kv.head_seq || '-'} mono />
      <SpecCell
        label={t('commandOutput.providerModel')}
        value={`${kv.provider || 'auto'} / ${kv.model || '-'}`}
        mono
      />
      <SpecCell label={t('commandOutput.profile')} value={kv.profile || '-'} />
      <SpecCell label={t('commandOutput.sandboxPolicy')} value={kv.sandbox || '-'} mono />
      <SpecCell label={t('commandOutput.toolsetDigest')} value={kv.digest || '-'} mono />
    </div>
  );
}

/** Visual `/skills` list with scope tags and descriptions. */
export function SkillsBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const skills = data?.skills;
  if (!Array.isArray(skills)) return null;
  if (skills.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.noSkills')}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {skills.map((sk, idx) => (
        <div
          key={`${sk.label}-${idx}`}
          title={sk.metadata?.path}
          className="flex items-start gap-rel-related rounded-md border border-hairline bg-surface-container-low/50 p-inset-xs"
        >
          <span className="inline-flex h-5 shrink-0 items-center">
            <Icon name="auto_stories" size={15} className="text-on-surface-variant" />
          </span>
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="flex items-center gap-1">
              <span className="font-title text-title-sm text-on-surface truncate">{sk.label}</span>
              {sk.metadata?.scope && <Tag tone="neutral">{sk.metadata.scope}</Tag>}
            </div>
            {sk.description && (
              <span className="font-body text-body-sm text-on-surface-variant">
                {sk.description}
              </span>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Visual `/agents` profile and active subagent run summary. */
export function AgentsBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const profiles = data?.profiles;
  if (!Array.isArray(profiles)) return null;
  const runs = Array.isArray(data?.runs) ? data.runs : [];
  const activeRuns = runs.filter((r) => r.status === 'running').length;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-end">
        <Tag tone={activeRuns > 0 ? 'add' : 'neutral'}>
          {t('commandOutput.activeRuns', { count: activeRuns })}
        </Tag>
      </div>
      <div className="flex flex-col gap-1">
        {profiles.map((p, idx) => (
          <div
            key={`${p.name}-${idx}`}
            className="flex flex-col gap-1 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-2"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-title text-title-sm text-on-surface">{p.name}</span>
              {Array.isArray(p.tools) && p.tools.length > 0 && (
                <div className="flex flex-wrap items-center gap-1">
                  {p.tools.slice(0, 4).map((tool) => (
                    <Tag key={tool} tone="neutral">
                      {tool}
                    </Tag>
                  ))}
                </div>
              )}
            </div>
            {p.description && (
              <span className="font-body text-body-sm text-on-surface-variant">{p.description}</span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/** Visual `/tasks` background shell task summary list. */
export function TasksBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const tasks = data?.tasks;
  if (!Array.isArray(tasks)) return null;
  if (tasks.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">{t('tasks.noShellTasks')}</p>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {tasks.map((tk) => (
        <div
          key={tk.task_id}
          className="flex flex-col gap-1 rounded-lg border border-hairline bg-surface-container-low/50 px-2 py-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              <span className="font-code text-code-sm font-medium text-on-surface">{tk.task_id}</span>
              <Tag
                tone={
                  tk.status === 'completed'
                    ? 'add'
                    : tk.status === 'failed' || tk.status === 'killed'
                      ? 'del'
                      : 'neutral'
                }
              >
                {tk.status}
              </Tag>
              {tk.is_daemon && <Tag tone="neutral">{t('tasks.daemonBadge')}</Tag>}
            </div>
            {tk.pid != null && (
              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                PID {tk.pid}
              </span>
            )}
          </div>
          <span className="font-code text-code-sm text-on-surface truncate">{tk.command}</span>
        </div>
      ))}
    </div>
  );
}
