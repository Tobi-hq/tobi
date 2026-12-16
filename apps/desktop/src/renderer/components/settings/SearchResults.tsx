/**
 * SearchResults — renders matching settings, section shortcuts, projects, and
 * plugin configuration cards for the Settings search query.
 */
import { useMemo } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { InstalledPluginInfo } from '../../../rpc/protocol';
import { SETTING_ZH, useI18n, type MsgKey } from '../../i18n';
import { Button, Icon, Segmented } from '../ui';
import { PluginSettingsCard } from './PluginSettingsCard';
import type { ProjectSettingsItem } from './projectSettingsHelpers';
import { SettingRow } from './SettingsControls';
import type { SettingDef, SettingValue, SettingsCategory, SettingsScope } from './model';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SearchSectionHit {
  id: string;
  category: SettingsCategory;
  icon: string;
  title: string;
  description: string;
}

export interface SearchPluginHit {
  plugin: InstalledPluginInfo;
  matchingSettingKeys: string[];
  matchingSecretKeys: string[];
}

export interface SearchResultsProps {
  query: string;
  results: SettingDef[];
  sectionHits: SearchSectionHit[];
  projectHits: (ProjectSettingsItem & { subtitle?: string })[];
  pluginHits: SearchPluginHit[];
  client: TobiRpcClient;
  modelPickerRefreshToken?: number;
  values: Record<string, SettingValue>;
  onChange: (def: SettingDef, next: SettingValue) => void;
  onClear: () => void;
  scope: SettingsScope;
  onScope: (s: SettingsScope) => void;
  onNotice: (msg: string | null) => void;
  resolveOptions: (def: SettingDef) => string[];
  onOpenCategory: (cat: SettingsCategory) => void;
  onOpenProject: (projectKey: string) => void;
  restartingServer?: boolean;
  onRestartServer?: () => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders categorized search hits across settings, sections, projects, and plugins. */
export function SearchResults({
  query,
  results,
  sectionHits,
  projectHits,
  pluginHits,
  client,
  modelPickerRefreshToken = 0,
  values,
  onChange,
  onClear,
  scope,
  onScope,
  onNotice,
  resolveOptions,
  onOpenCategory,
  onOpenProject,
  restartingServer,
  onRestartServer,
}: SearchResultsProps) {
  const { locale, t } = useI18n();
  const byCategory = useMemo(() => {
    const map = new Map<SettingsCategory, SettingDef[]>();
    for (const r of results) {
      const list = map.get(r.category);
      if (list) list.push(r);
      else map.set(r.category, [r]);
    }
    return Array.from(map.entries());
  }, [results]);

  const totalHits = results.length + sectionHits.length + projectHits.length + pluginHits.length;

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-gutter-md">
        <div className="flex flex-col gap-gutter-2xs">
          <h1 className="font-headline text-headline-md text-on-surface">
            {t('settings.searchFor', { query })}
          </h1>
          <div className="flex items-center gap-gutter-xs">
            <span className="font-body text-body-sm text-on-surface-variant tabular-nums">
              {t('settings.matchingEntries', {
                count: totalHits,
                noun: totalHits === 1 ? t('settings.entryOne') : t('settings.entryMany'),
              })}
            </span>
            <span className="text-on-surface-variant">·</span>
            <button
              type="button"
              onClick={onClear}
              className="font-label text-label-sm text-on-surface underline-offset-2 hover:underline"
            >
              {t('settings.clearSearch')}
            </button>
          </div>
        </div>
        <Segmented<SettingsScope>
          label="Configuration scope"
          value={scope}
          onChange={onScope}
          options={[
            { value: 'user', label: t('settings.userScope') },
            { value: 'project', label: t('settings.projectScope') },
          ]}
        />
      </div>

      {totalHits === 0 && (
        <div className="flex flex-col items-center gap-gutter-sm py-gutter-xl">
          <Icon name="search_off" size={24} className="text-on-surface-variant" />
          <span className="font-body text-body-md text-on-surface-variant">
            {t('settings.noMatch', { query })}
          </span>
        </div>
      )}

      {sectionHits.length > 0 && (
        <div className="flex flex-col gap-gutter-xs">
          {sectionHits.map((hit) => (
            <div
              key={hit.id}
              className="flex flex-wrap items-center justify-between gap-gutter-sm rounded-xl border border-hairline bg-surface-container-low/50 px-gutter-md py-gutter-sm"
            >
              <button
                type="button"
                onClick={() => onOpenCategory(hit.category)}
                className="flex min-w-0 flex-1 items-center gap-gutter-sm text-left hover:opacity-85"
              >
                <Icon name={hit.icon} size={18} className="shrink-0 text-on-surface-variant" />
                <div className="flex min-w-0 flex-col">
                  <span className="font-label text-label-md text-on-surface">
                    {t(`settings.cat.${hit.category}` as MsgKey)} › {hit.title}
                  </span>
                  <span className="truncate font-body text-body-sm text-on-surface-variant">
                    {hit.description}
                  </span>
                </div>
              </button>
              <div className="flex shrink-0 items-center gap-gutter-xs">
                {hit.id === 'server-runtime' && onRestartServer && (
                  <Button
                    variant="secondary"
                    size="sm"
                    icon="restart_alt"
                    disabled={restartingServer}
                    onClick={onRestartServer}
                  >
                    {restartingServer ? t('server.restarting') : t('server.restartBackend')}
                  </Button>
                )}
                <Button variant="ghost" size="sm" onClick={() => onOpenCategory(hit.category)}>
                  {t(`settings.cat.${hit.category}` as MsgKey)}
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {projectHits.length > 0 && (
        <section className="flex flex-col gap-gutter-xs">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('projectSettings.railTitle')}
          </span>
          <div className="divide-y divide-hairline rounded-xl border border-hairline">
            {projectHits.map((proj) => (
              <button
                key={proj.key}
                type="button"
                onClick={() => onOpenProject(proj.key)}
                className="flex w-full items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm text-left hover:bg-surface-container"
              >
                <span className="flex min-w-0 items-center gap-gutter-sm">
                  <Icon name="folder" size={16} className="shrink-0 text-on-surface-variant" />
                  <span className="truncate font-label text-label-md text-on-surface">
                    {proj.name}
                    {proj.subtitle ? ` · ${proj.subtitle}` : ''}
                  </span>
                </span>
                <span className="shrink-0 font-code text-code-sm text-on-surface-variant">
                  {proj.folders[0]?.path}
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

      {byCategory.map(([cat, defs]) => {
        const secTitle =
          locale === 'zh'
            ? (SETTING_ZH[defs[0].key]?.section ?? defs[0].section)
            : defs[0].section;
        return (
          <section key={cat} className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t(`settings.cat.${cat}` as MsgKey)} › {secTitle}
            </span>
            <div className="divide-y divide-hairline border-t border-hairline">
              {defs.map((def) => (
                <SettingRow
                  key={def.key}
                  def={def}
                  client={client}
                  modelPickerRefreshToken={modelPickerRefreshToken}
                  value={values[def.key]}
                  optionsOverride={
                    def.control.type === 'select' ? resolveOptions(def) : undefined
                  }
                  onChange={(v) => onChange(def, v)}
                />
              ))}
            </div>
          </section>
        );
      })}

      {pluginHits.map(({ plugin }) => (
        <PluginSettingsCard
          key={plugin.plugin_id}
          client={client}
          plugin={plugin}
          onNotice={onNotice}
        />
      ))}
    </>
  );
}
