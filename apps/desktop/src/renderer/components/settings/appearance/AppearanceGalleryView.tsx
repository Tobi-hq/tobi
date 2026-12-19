/**
 * AppearanceGalleryView — dedicated Appearance settings page with a responsive
 * 2–3 column theme gallery card grid, filter toolbar, scheme import/create,
 * and split-pane ThemeEditorModal launch.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../../rpc/client';
import type {
  PluginThemeDefinition,
  ThemeAppearance,
} from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { applyPluginThemeById, resolveThemeWallpaperUrl } from '../../../state/theme';
import { Button, Icon, IconButton, ScrollArea, Segmented, Tag, useFeedback } from '../../ui';
import { pushSetting, type SettingsScope } from '../model';
import { ThemeEditorModal } from './ThemeEditorModal';
import { ThemeLivePreview } from './ThemeLivePreview';

export interface AppearanceGalleryViewProps {
  client: TobiRpcClient;
  scope: SettingsScope;
  themes: PluginThemeDefinition[];
  selectedThemeId: string;
  baseThemeMode: string;
  endpoint?: string;
  onRefreshThemes?: () => Promise<void>;
  onSelectThemeId: (themeId: string) => void;
  onThemeChange: (next: 'system' | 'light' | 'dark') => void;
  onThemeApplied?: () => void;
  onNotice: (msg: string | null) => void;
}

type GalleryFilter = 'all' | 'light' | 'dark';

interface GalleryItem {
  id: string;
  name: string;
  appearance: ThemeAppearance;
  kind: 'builtin' | 'plugin' | 'user';
  removable: boolean;
  theme?: PluginThemeDefinition;
  previewTokens: Record<string, string>;
}

const BUILTIN_LIGHT_ID = '__builtin_light__';
const BUILTIN_DARK_ID = '__builtin_dark__';

export function AppearanceGalleryView({
  client,
  scope,
  themes,
  selectedThemeId,
  baseThemeMode,
  endpoint: endpointProp,
  onRefreshThemes,
  onSelectThemeId,
  onThemeChange,
  onThemeApplied,
  onNotice,
}: AppearanceGalleryViewProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [filter, setFilter] = useState<GalleryFilter>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [endpoint, setEndpoint] = useState<string | undefined>(endpointProp);
  const [editingTheme, setEditingTheme] = useState<PluginThemeDefinition | null>(null);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const importInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (endpointProp) {
      setEndpoint(endpointProp);
      return;
    }
    let alive = true;
    void window.tobi
      ?.getStatus?.()
      .then((st) => {
        if (alive && st?.endpoint) setEndpoint(st.endpoint);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [endpointProp]);

  const normalizedBase = baseThemeMode.toLowerCase();

  const items: GalleryItem[] = useMemo(() => {
    const builtins: GalleryItem[] = [
      {
        id: BUILTIN_LIGHT_ID,
        name: t('settings.appearance.builtinLight'),
        appearance: 'light',
        kind: 'builtin',
        removable: false,
        previewTokens: {},
      },
      {
        id: BUILTIN_DARK_ID,
        name: t('settings.appearance.builtinDark'),
        appearance: 'dark',
        kind: 'builtin',
        removable: false,
        previewTokens: {},
      },
    ];
    const custom: GalleryItem[] = themes.map((th) => ({
      id: th.id,
      name: th.name,
      appearance: th.appearance === 'light' ? 'light' : 'dark',
      kind: th.source === 'user' ? 'user' : 'plugin',
      removable: Boolean(th.removable),
      theme: th,
      previewTokens: th.preview_tokens ?? th.tokens ?? {},
    }));
    const all = [...builtins, ...custom];
    const q = searchQuery.trim().toLowerCase();
    return all.filter((item) => {
      if (filter !== 'all' && item.appearance !== filter) return false;
      if (!q) return true;
      const haystack = `${item.name} ${item.id} ${item.theme?.description ?? ''}`.toLowerCase();
      return haystack.includes(q);
    });
  }, [themes, filter, searchQuery, t]);

  const isItemActive = (item: GalleryItem): boolean => {
    if (selectedThemeId) return selectedThemeId === item.id;
    if (item.id === BUILTIN_LIGHT_ID) return normalizedBase === 'light';
    if (item.id === BUILTIN_DARK_ID) return normalizedBase === 'dark';
    return false;
  };

  const applyThemeById = async (themeId: string) => {
    if (themeId === BUILTIN_LIGHT_ID || themeId === BUILTIN_DARK_ID) {
      const mode: 'light' | 'dark' = themeId === BUILTIN_LIGHT_ID ? 'light' : 'dark';
      onSelectThemeId('');
      try {
        await applyPluginThemeById(client, mode, onThemeChange);
        onThemeApplied?.();
        await pushSetting(client, 'ui.theme_id', '', scope);
        await pushSetting(client, 'ui.theme', mode === 'light' ? 'Light' : 'Dark', scope);
        toast(t('settings.themeRestored'), { tone: 'success' });
      } catch (e) {
        onNotice(
          t('settings.themeFailed', {
            error: e instanceof Error ? e.message : String(e),
          }),
        );
      }
      return;
    }

    onSelectThemeId(themeId);
    try {
      await applyPluginThemeById(client, themeId, onThemeChange);
      onThemeApplied?.();
      await pushSetting(client, 'ui.theme_id', themeId, scope);
      toast(t('settings.themeApplied', { id: themeId }), { tone: 'success' });
    } catch (e) {
      onNotice(
        t('settings.themeFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
      );
    }
  };

  const handleCreateNewTheme = async () => {
    setCreating(true);
    try {
      const appearance: ThemeAppearance = filter === 'light' ? 'light' : 'dark';
      const suffix = Math.random().toString(36).slice(2, 6);
      const res = await client.call('theme.save', {
        id: `custom-${suffix}`,
        name: t('settings.appearance.newThemeDefaultName'),
        appearance,
        tokens:
          appearance === 'light'
            ? { '--primary': '#2563eb', '--background': '#ffffff', '--surface': '#ffffff' }
            : { '--primary': '#60a5fa', '--background': '#111215', '--surface': '#16181d' },
      });
      await onRefreshThemes?.();
      setEditingTheme(res.theme);
    } catch (e) {
      toast(
        t('settings.appearance.createFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    } finally {
      setCreating(false);
    }
  };

  const handleDuplicateAndEdit = async (item: GalleryItem) => {
    setCreating(true);
    try {
      let sourceTokens: Record<string, string> = {};
      if (item.theme) {
        try {
          const full = await client.call('theme.get', { theme_id: item.id });
          sourceTokens = { ...(full.theme?.tokens ?? {}) };
        } catch {
          sourceTokens = { ...item.previewTokens };
        }
      }
      const suffix = Math.random().toString(36).slice(2, 6);
      const res = await client.call('theme.save', {
        id: `${item.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 24) || 'theme'}-${suffix}`,
        name: `${item.name} (${t('settings.appearance.copySuffix')})`,
        appearance: item.appearance,
        tokens: sourceTokens,
      });
      await onRefreshThemes?.();
      setEditingTheme(res.theme);
    } catch (e) {
      toast(
        t('settings.appearance.createFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    } finally {
      setCreating(false);
    }
  };

  const handleImportFile = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    setImporting(true);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as Record<string, unknown>;
      const res = await client.call('theme.import', { bundle: parsed });
      await onRefreshThemes?.();
      toast(t('settings.appearance.imported', { name: res.theme.name }), { tone: 'success' });
      setEditingTheme(res.theme);
    } catch (e) {
      toast(
        t('settings.appearance.importFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    } finally {
      setImporting(false);
      if (importInputRef.current) importInputRef.current.value = '';
    }
  };

  const handleDeleteTheme = async (themeId: string, name?: string) => {
    setDeletingId(themeId);
    try {
      const res = await client.call('theme.delete', { theme_id: themeId });
      await onRefreshThemes?.();
      if (selectedThemeId === themeId || res.was_active) {
        const fallbackMode = res.fallback_appearance === 'light' ? 'light' : 'dark';
        onSelectThemeId('');
        await applyPluginThemeById(client, fallbackMode, onThemeChange);
        onThemeApplied?.();
        await pushSetting(client, 'ui.theme_id', '', scope);
      }
      toast(t('settings.themeDeleted', { name: name || themeId }), { tone: 'success' });
    } catch (e) {
      onNotice(
        t('settings.themeDeleteFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
      );
    } finally {
      setDeletingId((cur) => (cur === themeId ? null : cur));
    }
  };

  return (
    <div className="flex flex-col gap-4">
      {/* Top lightweight toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Segmented<GalleryFilter>
          label={t('settings.cat.appearance')}
          value={filter}
          onChange={setFilter}
          options={[
            { value: 'all', label: t('settings.appearance.filterAll') },
            { value: 'light', label: t('settings.appearance.light') },
            { value: 'dark', label: t('settings.appearance.dark') },
          ]}
        />
        <div className="flex min-w-0 flex-1 items-center justify-end gap-2">
          <div className="relative flex w-full max-w-[240px] items-center">
            <Icon
              name="search"
              size={15}
              className="pointer-events-none absolute left-3 text-on-surface-variant"
            />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder={t('settings.appearance.searchPlaceholder')}
              aria-label={t('settings.appearance.searchPlaceholder')}
              className="h-8 w-full rounded-lg border border-hairline bg-surface pr-8 pl-8 font-body text-body-sm text-on-surface outline-none transition placeholder:text-on-surface-variant focus:border-primary"
            />
            {searchQuery && (
              <button
                type="button"
                aria-label={t('settings.clearSearch')}
                onClick={() => setSearchQuery('')}
                className="absolute right-1 flex h-6 w-6 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
              >
                <Icon name="close" size={14} />
              </button>
            )}
          </div>
          <Button
            variant="secondary"
            size="sm"
            icon="upload"
            loading={importing}
            onClick={() => importInputRef.current?.click()}
          >
            {t('settings.appearance.importScheme')}
          </Button>
          <input
            ref={importInputRef}
            type="file"
            accept=".json,application/json"
            className="hidden"
            onChange={(e) => void handleImportFile(e.target.files)}
          />
          <Button
            variant="primary"
            size="sm"
            icon="add"
            loading={creating}
            onClick={() => void handleCreateNewTheme()}
          >
            {t('settings.appearance.newTheme')}
          </Button>
        </div>
      </div>

      {/* Bounded, scrollable responsive 2–3 column visual card grid */}
      <ScrollArea
        axis="y"
        className="max-h-[480px] rounded-2xl border border-hairline bg-surface-container-low/40"
        viewportClassName="max-h-[480px] p-4"
      >
        {items.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 py-12 text-center">
            <Icon name="search_off" size={24} className="text-on-surface-variant opacity-60" />
            <p className="font-body text-body-sm text-on-surface-variant">
              {t('settings.appearance.noSearchMatch', { query: searchQuery.trim() })}
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {items.map((item) => {
              const active = isItemActive(item);
              const wp = item.theme?.wallpaper ?? null;
              const activeWpEntry =
                item.theme?.wallpapers && item.theme.wallpapers.length > 0
                  ? (item.theme.wallpapers[item.theme.active_wallpaper_index ?? 0] ??
                    item.theme.wallpapers[0])
                  : null;
              const coverRelUrl = activeWpEntry?.url ?? wp?.url ?? '';
              const coverKind = activeWpEntry?.kind ?? wp?.kind ?? 'image';
              const previewWp = coverRelUrl
                ? {
                    url: resolveThemeWallpaperUrl(coverRelUrl, endpoint),
                    kind: coverKind,
                    opacity: wp?.opacity ?? item.theme?.opacity ?? 0.22,
                    blur: wp?.blur ?? item.theme?.blur ?? 0,
                    glass: wp?.glass ?? item.theme?.glass ?? false,
                  }
                : null;
              return (
                <div
                  key={item.id}
                  className={`group flex flex-col overflow-hidden rounded-xl border bg-surface transition ${
                    active
                      ? 'border-primary ring-2 ring-primary/35'
                      : 'border-hairline hover:border-outline'
                  }`}
                >
                  {/* Cover thumbnail — click to apply */}
                  <button
                    type="button"
                    onClick={() => void applyThemeById(item.id)}
                    className="relative aspect-[16/10] w-full overflow-hidden text-left focus:outline-none"
                    aria-pressed={active}
                    title={t('settings.appearance.clickToApply')}
                  >
                    <ThemeLivePreview
                      name={item.name}
                      appearance={item.appearance}
                      tokens={item.previewTokens}
                      wallpaper={previewWp}
                      compact
                    />
                    {active && (
                      <span className="absolute top-2 right-2 z-20 inline-flex items-center gap-1 rounded-full bg-primary px-2 py-1 font-label text-[11px] font-medium text-on-primary shadow-sm">
                        <Icon name="check" size={12} />
                        {t('settings.appearance.activeBadge')}
                      </span>
                    )}
                  </button>

                  {/* Card footer */}
                  <div className="flex items-center justify-between gap-2 border-t border-hairline px-3 py-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="truncate font-body text-body-sm font-medium text-on-surface">
                        {item.name}
                      </span>
                      <Tag tone={active ? 'running' : 'neutral'}>
                        {item.appearance === 'light'
                          ? t('settings.appearance.light')
                          : t('settings.appearance.dark')}
                      </Tag>
                    </div>

                    <div className="flex shrink-0 items-center gap-1">
                      {item.kind === 'user' && item.theme ? (
                        <>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setEditingTheme(item.theme!)}
                          >
                            {t('settings.appearance.edit')}
                          </Button>
                          <IconButton
                            icon="delete"
                            label={t('settings.deleteTheme')}
                            size={15}
                            disabled={deletingId === item.id}
                            onClick={() => void handleDeleteTheme(item.id, item.name)}
                            className="h-8 w-8 text-on-surface-variant hover:text-error"
                          />
                        </>
                      ) : (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => void handleDuplicateAndEdit(item)}
                        >
                          {t('settings.appearance.duplicateEdit')}
                        </Button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </ScrollArea>

      {/* Split-pane Theme Editor Overlay */}
      {editingTheme && (
        <ThemeEditorModal
          client={client}
          theme={editingTheme}
          endpoint={endpoint}
          isActiveTheme={selectedThemeId === editingTheme.id}
          onSaved={() => {
            void onRefreshThemes?.();
          }}
          onApply={async (tid) => {
            await applyThemeById(tid);
          }}
          onDeleted={async (tid) => {
            await handleDeleteTheme(tid, editingTheme.name);
          }}
          onClose={() => setEditingTheme(null)}
        />
      )}
    </div>
  );
}
