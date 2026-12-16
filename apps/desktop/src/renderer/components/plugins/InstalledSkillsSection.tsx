/**
 * InstalledSkillsSection — Discovered `SKILL.md` skills accordion inside
 * `PluginsView` with scope tags, paths, and safe removal for `~/.tobi/skills/`.
 */
import type { InstalledSkillRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, IconButton, Tag } from '../ui';
import { Accordion } from './PluginDetailPanel';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface InstalledSkillsSectionProps {
  skills: InstalledSkillRecord[];
  expanded: boolean;
  onToggle: () => void;
  onRequestRemove: (skill: InstalledSkillRecord) => void;
}

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

function resolveScopeLabel(
  scope: string,
  t: ReturnType<typeof useI18n>['t'],
): string {
  if (scope === 'global') return t('plugins.skillScopeGlobal');
  if (scope === 'project') return t('plugins.skillScopeProject');
  return scope;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the discovered `SKILL.md` skills accordion below MCP Servers. */
export function InstalledSkillsSection({
  skills,
  expanded,
  onToggle,
  onRequestRemove,
}: InstalledSkillsSectionProps) {
  const { t } = useI18n();

  return (
    <Accordion
      title={t('plugins.skillsSection')}
      count={skills.length}
      expanded={expanded}
      onToggle={onToggle}
    >
      {skills.length === 0 ? (
        <div className="px-gutter-md py-gutter-sm">
          <span className="font-body text-body-sm text-on-surface-variant">
            {t('plugins.noSkills')}
          </span>
        </div>
      ) : (
        skills.map((sk, idx) => (
          <div
            key={`${sk.ref}-${sk.path || idx}`}
            className="flex items-center justify-between gap-gutter-md px-gutter-md py-gutter-sm"
          >
            <div className="flex min-w-0 items-center gap-gutter-sm">
              <Icon name="auto_stories" size={16} className="shrink-0 text-on-surface-variant" />
              <div className="flex min-w-0 flex-col gap-1">
                <div className="flex min-w-0 items-center gap-1">
                  <span className="truncate font-title text-title-sm text-on-surface">
                    {sk.name}
                  </span>
                  <Tag tone="neutral">{resolveScopeLabel(sk.scope, t)}</Tag>
                </div>
                {sk.description && (
                  <span className="line-clamp-2 font-body text-body-sm text-on-surface-variant">
                    {sk.description}
                  </span>
                )}
                {sk.path && (
                  <span className="truncate font-code text-code-sm text-on-surface-variant">
                    {sk.path}
                  </span>
                )}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {sk.removable ? (
                <IconButton
                  icon="delete_outline"
                  label={t('plugins.skillRemove')}
                  onClick={() => onRequestRemove(sk)}
                  size={16}
                />
              ) : (
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('plugins.skillReadOnlyHint')}
                </span>
              )}
            </div>
          </div>
        ))
      )}
    </Accordion>
  );
}
