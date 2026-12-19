/**
 * SettingsSections — specialized Settings category sections (plugin theme
 * selector, extensions/plugins config panels, server runtime restart card)
 * and SearchResults re-export.
 */
import { useEffect, useMemo, useState } from 'react';
import {
  isLocalRestartableTransport,
  type TobiRpcClient,
  type TransportStatus,
} from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  PluginThemeDefinition,
  PluginUiViewDescriptor,
  SlotConflict,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  THEME_WALLPAPER_CHANGED_EVENT,
  loadThemeWallpaperPrefs,
  saveThemeWallpaperPrefs,
  type ThemeWallpaperPrefs,
} from '../../state/theme';
import { ExternalImportCard } from '../ExternalImportCard';
import { PluginSlotHost, resolveSlotEntries } from '../plugins/PluginSlotHost';
import { Button, IconButton, Select, Switch, Tag } from '../ui';
import { PluginSettingsCard } from './PluginSettingsCard';

// ---------------------------------------------------------------------------
// Re-exports
// ---------------------------------------------------------------------------

export { SearchResults, type SearchPluginHit, type SearchResultsProps, type SearchSectionHit } from './SearchResults';

// ---------------------------------------------------------------------------
// Sections
// ---------------------------------------------------------------------------

/** Color theme preset dropdown populated from installed plugin & user themes. */
export function PluginThemeSelectorSection({
  themes,
  selectedThemeId,
  onSelectTheme,
  onDeleteTheme,
}: {
  themes: PluginThemeDefinition[];
  selectedThemeId: string;
  onSelectTheme: (themeId: string) => void;
  onDeleteTheme?: (theme: PluginThemeDefinition) => Promise<void> | void;
}) {
  const { t } = useI18n();
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [wpPrefs, setWpPrefs] = useState<ThemeWallpaperPrefs>(() => loadThemeWallpaperPrefs());
  useEffect(() => {
    const sync = () => setWpPrefs(loadThemeWallpaperPrefs());
    window.addEventListener(THEME_WALLPAPER_CHANGED_EVENT, sync);
    return () => window.removeEventListener(THEME_WALLPAPER_CHANGED_EVENT, sync);
  }, []);
  if (themes.length === 0) return null;
  const removableThemes = themes.filter((th) => Boolean(th.removable));
  const selectedTheme = themes.find((th) => th.id === selectedThemeId);
  const activeWallpaper = selectedTheme?.wallpaper ?? null;
  const effectiveOpacity = wpPrefs.opacity ?? activeWallpaper?.opacity ?? 0.22;
  const effectiveBlur = wpPrefs.blur ?? activeWallpaper?.blur ?? 0;
  return (
    <section className="flex flex-col gap-gutter-xs">
      <h2 className="font-label text-label-md text-on-surface-variant">
        {t('settings.pluginThemesTitle')}
      </h2>
      <div className="divide-y divide-hairline border-t border-hairline">
        <div className="flex flex-wrap items-center justify-between gap-gutter-md py-gutter-sm">
          <div className="flex min-w-0 flex-col gap-gutter-2xs">
            <span className="font-body text-body-md text-on-surface">
              {t('settings.colorThemePreset')}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('settings.colorThemePresetDesc')}
            </span>
          </div>
          <Select<string>
            label={t('settings.colorThemePreset')}
            value={selectedThemeId}
            onChange={onSelectTheme}
            align="right"
            buttonClassName="min-w-[220px]"
            options={[
              { value: '', label: t('settings.builtinThemeOption') },
              ...themes.map((th) => ({
                value: th.id,
                label: `${th.name} (${th.appearance}) — ${
                  th.source === 'user' ? t('settings.userThemeSource') : (th.plugin_id ?? 'plugin')
                }`,
              })),
            ]}
          />
        </div>
        {activeWallpaper && (
          <div className="flex flex-col gap-3 py-gutter-sm">
            <div className="flex items-center justify-between gap-gutter-md">
              <div className="flex min-w-0 flex-col gap-gutter-2xs">
                <span className="font-body text-body-md text-on-surface">
                  {t('settings.themeWallpaperTitle')}
                </span>
                <span className="font-body text-body-sm text-on-surface-variant">
                  {t('settings.themeWallpaperDesc')}
                </span>
              </div>
              <Switch
                checked={wpPrefs.enabled}
                onChange={(checked) => {
                  const next = { ...wpPrefs, enabled: checked };
                  setWpPrefs(next);
                  saveThemeWallpaperPrefs(next);
                }}
                label={t('settings.themeWallpaperTitle')}
              />
            </div>
            {wpPrefs.enabled && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="flex flex-col gap-1">
                  <span className="font-label text-label-sm text-on-surface-variant">
                    {t('settings.themeWallpaperOpacity', {
                      pct: Math.round(effectiveOpacity * 100),
                    })}
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={Math.round(effectiveOpacity * 100)}
                    onChange={(e) => {
                      const next = { ...wpPrefs, opacity: Number(e.target.value) / 100 };
                      setWpPrefs(next);
                      saveThemeWallpaperPrefs(next);
                    }}
                    className="w-full accent-primary"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="font-label text-label-sm text-on-surface-variant">
                    {t('settings.themeWallpaperBlur', { px: effectiveBlur })}
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={24}
                    value={effectiveBlur}
                    onChange={(e) => {
                      const next = { ...wpPrefs, blur: Number(e.target.value) };
                      setWpPrefs(next);
                      saveThemeWallpaperPrefs(next);
                    }}
                    className="w-full accent-primary"
                  />
                </label>
              </div>
            )}
          </div>
        )}
        {removableThemes.length > 0 && onDeleteTheme && (
          <div className="flex flex-col gap-2 py-gutter-sm">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('settings.userThemesList')}
            </span>
            <div className="flex flex-col gap-1">
              {removableThemes.map((th) => {
                const isActive = selectedThemeId === th.id;
                const busy = deletingId === th.id;
                return (
                  <div
                    key={th.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-hairline bg-surface-container-low px-3 py-2"
                  >
                    <button
                      type="button"
                      onClick={() => onSelectTheme(th.id)}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left"
                    >
                      <span className="truncate font-body text-body-sm text-on-surface">
                        {th.name}
                      </span>
                      <Tag tone={isActive ? 'running' : 'neutral'}>{th.appearance}</Tag>
                      <span className="truncate font-code text-code-sm text-on-surface-variant">
                        {th.id}
                      </span>
                    </button>
                    <IconButton
                      icon="delete"
                      label={t('settings.deleteTheme')}
                      size={15}
                      disabled={busy}
                      onClick={() => {
                        setDeletingId(th.id);
                        void Promise.resolve(onDeleteTheme(th)).finally(() =>
                          setDeletingId((cur) => (cur === th.id ? null : cur)),
                        );
                      }}
                      className="h-8 w-8 shrink-0 text-on-surface-variant hover:text-error"
                    />
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

/** Renders schema-based plugin settings cards and declarative plugin settings panels. */
export function ExtensionsSettingsSection({
  client,
  plugins,
  slotEntries,
  slotConflicts,
  onNotice,
  onReloadPlugins,
}: {
  client: TobiRpcClient;
  plugins: InstalledPluginInfo[];
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  onNotice: (msg: string | null) => void;
  onReloadPlugins: () => Promise<void>;
}) {
  const { t } = useI18n();
  const configurable = useMemo(
    () =>
      plugins.filter(
        (p) =>
          (p.settings_schema && Object.keys(p.settings_schema).length > 0) ||
          (p.secrets_schema && Object.keys(p.secrets_schema).length > 0),
      ),
    [plugins],
  );
  const customSections = useMemo(
    () => resolveSlotEntries(slotEntries, 'settings.sections', 'list'),
    [slotEntries],
  );
  const pluginSectionRows = useMemo(
    () =>
      resolveSlotEntries(slotEntries, 'settings.section', 'list').filter(
        (e) => !e.settings_group || e.settings_group === 'plugins',
      ),
    [slotEntries],
  );

  const isEmpty =
    configurable.length === 0 && customSections.length === 0 && pluginSectionRows.length === 0;

  return (
    <div className="flex flex-col gap-gutter-lg">
      <ExternalImportCard
        client={client}
        mode="settings"
        onImported={() => {
          void onReloadPlugins();
        }}
      />

      {isEmpty && (
        <div className="rounded-xl border border-hairline bg-surface-container-low/50 p-gutter-md font-body text-body-sm text-on-surface-variant">
          {t('settings.extEmpty')}
        </div>
      )}

      {configurable.map((plugin) => (
        <PluginSettingsCard
          key={plugin.plugin_id}
          client={client}
          plugin={plugin}
          onNotice={onNotice}
          onSaved={onReloadPlugins}
        />
      ))}

      {customSections.length > 0 && (
        <section className="flex flex-col gap-gutter-xs">
          <h2 className="font-label text-label-md text-on-surface-variant">
            {t('settings.extPanelsTitle')}
          </h2>
          <PluginSlotHost
            client={client}
            entries={customSections}
            conflicts={slotConflicts}
            slot="settings.sections"
            mode="list"
            onNotify={(m) => onNotice(m)}
          />
        </section>
      )}

      {pluginSectionRows.length > 0 && (
        <section className="flex flex-col gap-gutter-xs">
          <h2 className="font-label text-label-md text-on-surface-variant">
            {t('settings.extControlsTitle')}
          </h2>
          <PluginSlotHost
            client={client}
            entries={pluginSectionRows}
            conflicts={slotConflicts}
            slot="settings.section"
            mode="list"
            onNotify={(m) => onNotice(m)}
          />
        </section>
      )}
    </div>
  );
}

/** Local app-server runtime status and restart button. */
export function ServerRuntimeSection({
  transportStatus,
  restarting,
  onRestart,
}: {
  transportStatus?: TransportStatus;
  restarting: boolean;
  onRestart?: () => void;
}) {
  const { t } = useI18n();
  const canRestart = isLocalRestartableTransport(transportStatus);
  return (
    <section className="flex flex-col gap-gutter-xs rounded-xl border border-hairline bg-surface-container-low/50 p-gutter-md">
      <div className="flex flex-wrap items-center justify-between gap-gutter-md">
        <div className="flex min-w-0 flex-col gap-gutter-2xs">
          <div className="flex items-center gap-gutter-xs">
            <h2 className="font-title text-title-sm text-on-surface">{t('server.runtimeTitle')}</h2>
            {transportStatus?.endpoint && <Tag>{transportStatus.endpoint}</Tag>}
          </div>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('server.runtimeDesc')}
          </p>
        </div>
        {onRestart && canRestart && (
          <Button
            variant="secondary"
            icon="restart_alt"
            spinIcon
            loading={restarting}
            onClick={onRestart}
          >
            {t('server.restartBackend')}
          </Button>
        )}
      </div>
    </section>
  );
}
