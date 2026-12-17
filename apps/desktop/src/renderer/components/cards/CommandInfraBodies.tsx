/**
 * CommandInfraBodies — visual body renderers for `/hooks`, `/sandbox`,
 * `/worktree`, `/archive`, `/mcp`, `/plugins`, `/memory`, and `/diff`
 * inside `CommandResultCard`.
 */
import type { CommandExecuteResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { parseKvTokens } from '../commandCardHelpers';
import { Delta, ScrollArea, Tag } from '../ui';

/** Visual `/hooks` middleware registry list. */
export function HooksBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const items = data?.items;
  if (!Array.isArray(items)) return null;
  if (items.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">{t('commandOutput.noHooks')}</p>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {items.map((raw, idx) => {
        const obj = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : null;
        const ev = obj ? String(obj.event ?? obj.name ?? 'hook') : String(raw);
        const cnt = obj && typeof obj.count === 'number' ? obj.count : null;
        const handlers = obj?.middlewares ?? obj?.handlers ?? obj?.names;
        const detail = Array.isArray(handlers) ? handlers.map(String).join(', ') : '';
        return (
          <div
            key={`${ev}-${idx}`}
            className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
          >
            <span className="font-code text-code-sm text-on-surface">{ev}</span>
            <div className="flex items-center gap-1">
              {detail && (
                <span className="font-body text-body-sm text-on-surface-variant">{detail}</span>
              )}
              {cnt !== null && <Tag tone="neutral">{cnt}</Tag>}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** Visual `/sandbox` active policy & available backend list. */
export function SandboxBody({ data, text }: { data?: CommandExecuteResult; text: string }) {
  const { t } = useI18n();
  const backends = data?.backends;
  if (!Array.isArray(backends)) return null;
  const kv = parseKvTokens(text);

  return (
    <div className="flex flex-col gap-2">
      {(kv.policy || kv.backend || kv.fs_mode) && (
        <div className="flex flex-wrap items-center gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('commandOutput.activeSandbox')}:
          </span>
          {kv.policy && <Tag tone="add">{kv.policy}</Tag>}
          {kv.backend && <Tag tone="neutral">{kv.backend}</Tag>}
          {kv.fs_mode && <Tag tone="neutral">{kv.fs_mode}</Tag>}
        </div>
      )}
      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('commandOutput.availableBackends')}
        </span>
        {backends.map((b) => (
          <div
            key={b.backend_id}
            className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
          >
            <div className="flex flex-col min-w-0">
              <span className="font-title text-title-sm text-on-surface truncate">
                {b.name || b.backend_id}
              </span>
              {b.description && (
                <span className="font-body text-body-sm text-on-surface-variant truncate">
                  {b.description}
                </span>
              )}
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <Tag tone="neutral">{b.kind}</Tag>
              <Tag tone={b.configured ? 'add' : 'neutral'}>{b.fs_mode}</Tag>
            </div>
          </div>
        ))}
      </div>
      <p className="font-body text-label-sm text-on-surface-variant">
        {t('commandOutput.sandboxFrozenTip')}
      </p>
    </div>
  );
}

/** Visual `/worktree` list showing branch tags and paths. */
export function WorktreeBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const trees = data?.worktrees;
  if (!Array.isArray(trees)) return null;
  if (trees.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.noWorktrees')}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {trees.map((wt, idx) => (
        <div
          key={`${wt.worktree_id ?? idx}`}
          className="flex items-center justify-between gap-2 rounded-lg border border-hairline bg-surface-container-low/50 px-2 py-1"
        >
          <div className="flex items-center gap-2 min-w-0">
            <Tag tone="neutral">{wt.branch || t('commandOutput.detached')}</Tag>
            <span className="font-code text-code-sm text-on-surface-variant truncate">
              {wt.path || ''}
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

/** Visual `/archive` step inspector or clickable archived step ID index. */
export function ArchiveBody({
  data,
  text,
  onRunCommand,
}: {
  data?: CommandExecuteResult;
  text: string;
  onRunCommand?: (rawCmd: string) => void;
}) {
  const { t } = useI18n();
  if (data?.step && typeof data.step === 'object') {
    const st = data.step;
    return (
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          {st.step_id !== undefined && <Tag tone="neutral">{`step_${st.step_id}`}</Tag>}
          {st.exit_code !== undefined && st.exit_code !== null && (
            <Tag tone={st.exit_code === 0 ? 'add' : 'del'}>
              {t('commandOutput.exitCode', { code: st.exit_code })}
            </Tag>
          )}
        </div>
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="rounded-md border border-hairline bg-surface-container-low"
          viewportClassName="max-h-72 p-2"
        >
          <pre className="whitespace-pre-wrap break-words font-code text-code-sm text-on-surface selectable">
            {st.content || text}
          </pre>
        </ScrollArea>
      </div>
    );
  }

  const steps = data?.steps;
  if (!Array.isArray(steps)) return null;
  if (steps.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.noArchive')}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <span className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.archiveClickHint')}
      </span>
      <div className="flex flex-wrap items-center gap-1">
        {steps.map((sid) => (
          <button
            key={sid}
            type="button"
            onClick={() => onRunCommand?.(`/archive ${sid}`)}
            className="rounded-md border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface transition-colors hover:bg-surface-container"
          >
            {`step_${sid}`}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Visual `/mcp` server status list. */
export function McpBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const servers = data?.servers;
  if (!Array.isArray(servers)) return null;
  if (servers.length === 0) {
    return <p className="font-body text-body-sm text-on-surface-variant">{t('plugins.noMcp')}</p>;
  }

  return (
    <div className="flex flex-col gap-1">
      {servers.map((s, idx) => {
        const target = s.url || [s.command || '', ...(s.args ?? [])].join(' ').trim();
        const tone = s.status === 'disabled' ? 'neutral' : s.connected === false ? 'del' : 'add';
        return (
          <div
            key={`${s.name}-${idx}`}
            className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
          >
            <div className="flex flex-col min-w-0">
              <div className="flex items-center gap-1">
                <span className="font-title text-title-sm text-on-surface truncate">{s.name}</span>
                {s.transport && <Tag tone="neutral">{s.transport}</Tag>}
                {s.scope && <Tag tone="neutral">{s.scope}</Tag>}
              </div>
              {target && (
                <span className="font-code text-code-sm text-on-surface-variant truncate">
                  {target}
                </span>
              )}
            </div>
            {s.status && <Tag tone={tone}>{s.status}</Tag>}
          </div>
        );
      })}
    </div>
  );
}

/** Visual `/plugins` installed plugin status list. */
export function PluginsBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const plugs = data?.plugins;
  if (!Array.isArray(plugs)) return null;
  if (plugs.length === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('plugins.noInstalledTitle')}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {plugs.map((p, idx) => {
        const pid = p.plugin_id || p.id || p.name || `plugin-${idx}`;
        return (
          <div
            key={pid}
            className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
          >
            <div className="flex items-center gap-1 min-w-0">
              <span className="font-title text-title-sm text-on-surface truncate">{pid}</span>
              {p.version && <Tag tone="neutral">{`v${p.version}`}</Tag>}
              {p.tier && <Tag tone="neutral">{p.tier}</Tag>}
            </div>
            <Tag tone={p.enabled === false ? 'neutral' : 'add'}>
              {p.enabled === false ? t('plugins.stateDisabled') : t('plugins.stateEnabled')}
            </Tag>
          </div>
        );
      })}
    </div>
  );
}

/** Visual `/memory` rules and memory file list. */
export function MemoryBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const rules = data?.rules;
  const memFiles = data?.memory_files;
  if (!Array.isArray(rules) && !Array.isArray(memFiles)) return null;
  const total = (rules?.length ?? 0) + (memFiles?.length ?? 0);
  if (total === 0) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.noMemoryFiles')}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      {rules && rules.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('commandOutput.rulesGroup')}
          </span>
          {rules.map((r, idx) => (
            <div
              key={`${r.label}-${idx}`}
              className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
            >
              <span className="font-code text-code-sm text-on-surface truncate">{r.label}</span>
              {r.metadata?.scope && <Tag tone="neutral">{r.metadata.scope}</Tag>}
            </div>
          ))}
        </div>
      )}
      {memFiles && memFiles.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('commandOutput.memoryGroup')}
          </span>
          {memFiles.map((mf) => (
            <div
              key={mf}
              className="rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1 font-code text-code-sm text-on-surface truncate"
            >
              {mf}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Visual `/diff` git working-tree status & per-file line delta summary. */
export function DiffBody({ data }: { data?: CommandExecuteResult }) {
  const { t } = useI18n();
  const status = data?.status;
  if (!status) return null;
  if (status.git === false) {
    return (
      <p className="font-body text-body-sm text-on-surface-variant">
        {t('commandOutput.notGitRepo')}
      </p>
    );
  }

  const staged = status.staged?.length ?? 0;
  const unstaged = status.unstaged?.length ?? 0;
  const untracked = status.untracked?.length ?? 0;
  const files = data?.diff?.files ?? [];
  const summary = data?.diff?.stats?.summary;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {status.branch && <Tag tone="neutral">{status.branch}</Tag>}
        <Tag tone={staged > 0 ? 'add' : 'neutral'}>{`${t('commandOutput.staged')}: ${staged}`}</Tag>
        <Tag tone={unstaged > 0 ? 'del' : 'neutral'}>
          {`${t('commandOutput.unstaged')}: ${unstaged}`}
        </Tag>
        <Tag tone="neutral">{`${t('commandOutput.untracked')}: ${untracked}`}</Tag>
      </div>
      {files.length > 0 ? (
        <div className="flex flex-col gap-1">
          {files.slice(0, 20).map((f) => (
            <div
              key={f.path}
              className="flex items-center justify-between gap-2 rounded-md border border-hairline bg-surface-container-low/50 px-2 py-1"
            >
              <span className="font-code text-code-sm text-on-surface truncate">{f.path}</span>
              <Delta add={f.additions} del={f.deletions} />
            </div>
          ))}
        </div>
      ) : summary ? (
        <p className="font-code text-code-sm text-on-surface-variant">{summary}</p>
      ) : (
        <p className="font-body text-body-sm text-on-surface-variant">
          {t('commandOutput.cleanWorkingTree')}
        </p>
      )}
    </div>
  );
}
