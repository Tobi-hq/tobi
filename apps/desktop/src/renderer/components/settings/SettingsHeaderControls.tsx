/**
 * SettingsHeaderControls — category header with scope switcher, active project
 * selector popover, dismissible status banner, and saved auto-approval rules row.
 */
import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import {
  isLocalRestartableTransport,
  type TobiRpcClient,
  type TransportStatus,
} from '../../../rpc/client';
import type { ApprovalRule } from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { Button, Icon, IconButton, Segmented, useDismiss } from '../ui';
import type { SettingsCategory, SettingsScope } from './model';

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

/** Category title, User/Project scope switcher, and project picker dropdown. */
export function SettingsCategoryHeader({
  category,
  scope,
  onScopeChange,
  projects,
  activeProject,
  onProjectChange,
}: {
  category: SettingsCategory;
  scope: SettingsScope;
  onScopeChange: (next: SettingsScope) => void;
  projects: string[];
  activeProject: string;
  onProjectChange: (p: string) => void;
}) {
  const { locale, t } = useI18n();
  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const projectMenuRef = useDismiss(projectMenuOpen, () => setProjectMenuOpen(false));

  const subtitle =
    category === 'archived'
      ? t('settings.cat.archivedDesc')
      : category === 'storage'
        ? t('settings.cat.storageDesc' as MsgKey)
        : category === 'credits'
          ? t('settings.cat.creditsDesc')
          : scope === 'user'
            ? t('settings.changesImmediate')
            : locale === 'zh'
              ? `正在编辑项目 ${activeProject} 的独立配置 (.tobi/config.toml)`
              : `Editing project overrides for ${activeProject} (.tobi/config.toml)`;

  return (
    <div className="flex flex-wrap items-start justify-between gap-gutter-md">
      <div className="flex flex-col gap-gutter-2xs">
        <h1 className="font-headline text-headline-md text-on-surface">
          {t(`settings.cat.${category}` as MsgKey)}
        </h1>
        <p className="font-body text-body-sm text-on-surface-variant">{subtitle}</p>
      </div>

      {category !== 'archived' && category !== 'storage' && category !== 'credits' && (
        <div className="flex items-center gap-gutter-xs">
          {scope === 'project' && (
            <div ref={projectMenuRef} className="relative">
              <button
                type="button"
                aria-expanded={projectMenuOpen}
                aria-haspopup="listbox"
                onClick={() => setProjectMenuOpen((v) => !v)}
                className="inline-flex h-7 items-center gap-gutter-xs rounded border border-hairline bg-surface-container-lowest px-gutter-sm text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
              >
                <Icon name="folder" size={14} className="text-on-surface-variant" />
                <span className="font-label text-label-md">{activeProject}</span>
                <Icon name="unfold_more" size={14} className="text-on-surface-variant" />
              </button>
              {projectMenuOpen && (
                <div
                  role="listbox"
                  style={
                    { '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties
                  }
                  className="tobi-popover-in absolute right-0 top-8 z-20 w-64 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
                >
                  {projects.map((p) => (
                    <button
                      key={p}
                      type="button"
                      role="option"
                      aria-selected={p === activeProject}
                      onClick={() => {
                        onProjectChange(p);
                        setProjectMenuOpen(false);
                      }}
                      className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container"
                    >
                      <Icon
                        name={p === activeProject ? 'check' : 'folder'}
                        size={14}
                        className="text-on-surface-variant"
                      />
                      <span className="font-label text-label-md text-on-surface">{p}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <Segmented<SettingsScope>
            label="Configuration scope"
            value={scope}
            onChange={onScopeChange}
            options={[
              { value: 'user', label: t('settings.userScope') },
              { value: 'project', label: t('settings.projectScope') },
            ]}
          />
        </div>
      )}
    </div>
  );
}

/** Dismissible notice banner shown after saving settings or encountering errors. */
export function SettingsNoticeBanner({
  notice,
  needsRestart,
  restartingServer,
  transportStatus,
  onRestartServer,
  onDismiss,
}: {
  notice: string | null;
  needsRestart: boolean;
  restartingServer: boolean;
  transportStatus?: TransportStatus;
  onRestartServer?: () => void;
  onDismiss: () => void;
}) {
  const { t } = useI18n();
  if (!notice) return null;

  return (
    <div className="flex items-center gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-xs">
      <Icon name="info" size={14} className="text-on-surface-variant" />
      <span className="flex-1 font-body text-body-sm text-on-surface">{notice}</span>
      {needsRestart && onRestartServer && isLocalRestartableTransport(transportStatus) && (
        <Button
          variant="secondary"
          size="sm"
          loading={restartingServer}
          onClick={() => {
            onDismiss();
            onRestartServer();
          }}
        >
          {t('server.restartBackend')}
        </Button>
      )}
      <IconButton
        icon="close"
        label={t('pluginUi.dismissNotice')}
        onClick={onDismiss}
        size={14}
      />
    </div>
  );
}

/** Displays and deletes saved command auto-approval rules under General › Security. */
export function AutoApprovalRulesRow({ client }: { client: TobiRpcClient }) {
  const { t } = useI18n();
  const [rules, setRules] = useState<ApprovalRule[]>([]);

  const loadRules = useCallback(async () => {
    try {
      const res = await client.call('approval.rules.list', {});
      setRules(Array.isArray(res.rules) ? res.rules : []);
    } catch {
      setRules([]);
    }
  }, [client]);

  useEffect(() => {
    void loadRules();
  }, [loadRules]);

  if (rules.length === 0) return null;

  return (
    <div className="flex flex-col gap-gutter-xs py-gutter-sm">
      <div className="flex flex-col gap-gutter-2xs">
        <span className="font-body text-body-md text-on-surface">
          {t('settings.autoApprovalRules')}
        </span>
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('settings.autoApprovalRulesHint')}
        </span>
      </div>
      <div className="flex flex-col gap-gutter-2xs">
        {rules.map((rule) => (
          <div
            key={rule.rule_id}
            className="flex items-center justify-between gap-gutter-sm rounded-md border border-hairline bg-surface-container-low/50 px-gutter-sm py-1"
          >
            <div className="flex min-w-0 items-center gap-gutter-xs">
              <code className="truncate font-code text-code-sm text-on-surface">
                {rule.prefix_display}
              </code>
              {rule.workspace_root && (
                <span className="truncate font-code text-[11px] text-on-surface-variant">
                  {rule.workspace_root}
                </span>
              )}
            </div>
            <IconButton
              icon="delete"
              size={14}
              label={t('settings.autoApprovalRuleDelete', { prefix: rule.prefix_display })}
              onClick={() => {
                void client
                  .call('approval.rules.delete', { rule_id: rule.rule_id })
                  .then(() => loadRules())
                  .catch(() => {});
              }}
            />
          </div>
        ))}
      </div>
    </div>
  );
}
