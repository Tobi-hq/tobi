/**
 * ThemeEditorModal — split-pane Theme Editor overlay.
 *
 * Left pane: independently scrollable settings with debounced auto-save
 * (name/appearance, multi-wallpaper manager + rotation + opacity/blur/glass,
 * semantic color pickers, typography tokens, and danger-zone delete).
 * Right pane: live high-fidelity mini Tobi preview + top-right floating
 * capsule action bar (Export, Apply to Tobi, Close).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { TobiRpcClient } from '../../../../rpc/client';
import type {
  PluginThemeDefinition,
  ThemeAppearance,
  ThemeWallpaperEntry,
  ThemeWallpaperRotationMode,
} from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { resolveThemeWallpaperUrl } from '../../../state/theme';
import { Button, Icon, IconButton, ScrollArea, Segmented, Switch, useFeedback } from '../../ui';
import { ThemeLivePreview, resolvePreviewPalette } from './ThemeLivePreview';

export interface ThemeEditorModalProps {
  client: TobiRpcClient;
  theme: PluginThemeDefinition;
  endpoint?: string;
  isActiveTheme: boolean;
  onSaved: (updated: PluginThemeDefinition) => void;
  onApply: (themeId: string) => Promise<void> | void;
  onDeleted: (themeId: string) => Promise<void> | void;
  onClose: () => void;
}

interface DraftState {
  id: string;
  name: string;
  appearance: ThemeAppearance;
  description: string;
  tokens: Record<string, string>;
  wallpapers: ThemeWallpaperEntry[];
  activeWallpaperIndex: number;
  rotationMode: ThemeWallpaperRotationMode;
  rotationMinutes: number;
  opacity: number;
  blur: number;
  glass: boolean;
}

const COLOR_TOKEN_FIELDS: Array<{ token: string; labelKey: string; fallbackLight: string; fallbackDark: string }> = [
  { token: '--primary', labelKey: 'settings.appearance.colorPrimary', fallbackLight: '#2563eb', fallbackDark: '#60a5fa' },
  { token: '--background', labelKey: 'settings.appearance.colorBackground', fallbackLight: '#ffffff', fallbackDark: '#111215' },
  { token: '--surface', labelKey: 'settings.appearance.colorSurface', fallbackLight: '#ffffff', fallbackDark: '#16181d' },
  { token: '--surface-container-low', labelKey: 'settings.appearance.colorSidebar', fallbackLight: '#f7f7f8', fallbackDark: '#1d2026' },
  { token: '--on-surface', labelKey: 'settings.appearance.colorText', fallbackLight: '#18181b', fallbackDark: '#f3f4f6' },
  { token: '--hairline', labelKey: 'settings.appearance.colorBorder', fallbackLight: '#e4e4e7', fallbackDark: '#2e323d' },
];

const CODE_FONT_PRESETS = [
  { value: '', label: 'Default' },
  { value: '"JetBrains Mono", monospace', label: 'JetBrains Mono' },
  { value: '"Geist Mono", monospace', label: 'Geist Mono' },
  { value: '"IBM Plex Mono", monospace', label: 'IBM Plex Mono' },
  { value: '"Cascadia Code", monospace', label: 'Cascadia Code' },
  { value: 'ui-monospace, SFMono-Regular, Menlo, monospace', label: 'System Mono' },
];

function toHexColor(raw: string | undefined, fallback: string): string {
  if (!raw) return fallback;
  const trimmed = raw.trim();
  if (/^#[0-9a-fA-F]{6}$/.test(trimmed)) return trimmed;
  if (/^#[0-9a-fA-F]{3}$/.test(trimmed)) {
    const [, r, g, b] = trimmed;
    return `#${r}${r}${g}${g}${b}${b}`;
  }
  return fallback;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = typeof reader.result === 'string' ? reader.result : '';
      const comma = result.indexOf(',');
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(reader.error ?? new Error('Failed to read file'));
    reader.readAsDataURL(file);
  });
}

function buildInitialDraft(theme: PluginThemeDefinition): DraftState {
  const wallpapers: ThemeWallpaperEntry[] =
    theme.wallpapers && theme.wallpapers.length > 0
      ? [...theme.wallpapers]
      : theme.wallpaper
        ? [
            {
              file: theme.wallpaper.file,
              label: theme.wallpaper.file.split('/').pop() || theme.wallpaper.file,
              kind: theme.wallpaper.kind,
              mime_type: theme.wallpaper.mime_type,
              url: theme.wallpaper.url,
            },
          ]
        : [];
  return {
    id: theme.theme_id || theme.id.replace(/^user:/, ''),
    name: theme.name,
    appearance: theme.appearance === 'light' ? 'light' : 'dark',
    description: theme.description ?? '',
    tokens: { ...(theme.tokens ?? theme.preview_tokens ?? {}) },
    wallpapers,
    activeWallpaperIndex: theme.active_wallpaper_index ?? 0,
    rotationMode: theme.rotation_mode ?? 'fixed',
    rotationMinutes: theme.rotation_minutes ?? 30,
    opacity: theme.opacity ?? theme.wallpaper?.opacity ?? 0.22,
    blur: theme.blur ?? theme.wallpaper?.blur ?? 0,
    glass: theme.glass ?? theme.wallpaper?.glass ?? false,
  };
}

export function ThemeEditorModal({
  client,
  theme,
  endpoint,
  isActiveTheme,
  onSaved,
  onApply,
  onDeleted,
  onClose,
}: ThemeEditorModalProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [draft, setDraft] = useState<DraftState>(() => buildInitialDraft(theme));
  const [saveState, setSaveState] = useState<'saved' | 'saving' | 'error'>('saved');
  const [uploadingWp, setUploadingWp] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [applying, setApplying] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [liveEndpoint, setLiveEndpoint] = useState<string | undefined>(endpoint);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const exportMenuRef = useRef<HTMLDivElement | null>(null);
  const dirtyRef = useRef(false);
  const fullThemeId = `user:${draft.id}`;

  useEffect(() => {
    if (endpoint) setLiveEndpoint(endpoint);
    let alive = true;
    void window.tobi
      ?.getStatus?.()
      .then((st) => {
        if (alive && st?.endpoint) setLiveEndpoint(st.endpoint);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [endpoint]);

  // Fetch full tokens on mount if summary had partial tokens
  useEffect(() => {
    let alive = true;
    if (!theme.tokens || Object.keys(theme.tokens).length === 0) {
      void client
        .call('theme.get', { theme_id: theme.id })
        .then((res) => {
          if (!alive) return;
          const full = res.theme ?? (res as unknown as PluginThemeDefinition);
          if (full && !dirtyRef.current) {
            setDraft(buildInitialDraft(full));
          }
        })
        .catch(() => undefined);
    }
    return () => {
      alive = false;
    };
  }, [client, theme.id, theme.tokens]);

  // Close on Escape
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const persistDraft = useCallback(
    async (next: DraftState): Promise<PluginThemeDefinition | null> => {
      const trimmedName = next.name.trim();
      if (!trimmedName) return null;
      setSaveState('saving');
      try {
        const res = await client.call('theme.save', {
          id: next.id,
          name: trimmedName,
          appearance: next.appearance,
          description: next.description,
          tokens: next.tokens,
          wallpapers: next.wallpapers.map((w) => ({ file: w.file, label: w.label })),
          active_wallpaper_index: next.activeWallpaperIndex,
          rotation_mode: next.rotationMode,
          rotation_minutes: next.rotationMinutes,
          opacity: next.opacity,
          blur: next.blur,
          glass: next.glass,
        });
        dirtyRef.current = false;
        setSaveState('saved');
        onSaved(res.theme);
        if (isActiveTheme) {
          await onApply(res.theme.id);
        }
        return res.theme;
      } catch (e) {
        setSaveState('error');
        toast(
          t('settings.appearance.saveFailed', {
            error: e instanceof Error ? e.message : String(e),
          }),
          { tone: 'error' },
        );
        return null;
      }
    },
    [client, isActiveTheme, onApply, onSaved, t, toast],
  );

  // Debounced auto-save
  useEffect(() => {
    if (!dirtyRef.current) return;
    const timer = window.setTimeout(() => {
      void persistDraft(draft);
    }, 500);
    return () => window.clearTimeout(timer);
  }, [draft, persistDraft]);

  const updateDraft = useCallback((updater: (prev: DraftState) => DraftState) => {
    dirtyRef.current = true;
    setSaveState('saving');
    setDraft(updater);
  }, []);

  const handleUploadWallpaper = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    setUploadingWp(true);
    try {
      // Ensure theme exists on disk first
      if (dirtyRef.current) {
        await persistDraft(draft);
      }
      const b64 = await readFileAsBase64(file);
      const res = await client.call('theme.wallpaper.add', {
        theme_id: fullThemeId,
        filename: file.name,
        data_base64: b64,
        label: file.name,
      });
      if (res.theme) {
        dirtyRef.current = false;
        setDraft(buildInitialDraft(res.theme));
        setSaveState('saved');
        onSaved(res.theme);
        if (isActiveTheme) {
          await onApply(res.theme.id);
        }
      }
    } catch (e) {
      toast(
        t('settings.appearance.wallpaperAddFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    } finally {
      setUploadingWp(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleRemoveWallpaper = async (idx: number) => {
    try {
      const res = await client.call('theme.wallpaper.remove', {
        theme_id: fullThemeId,
        index: idx,
      });
      dirtyRef.current = false;
      setDraft(buildInitialDraft(res.theme));
      setSaveState('saved');
      onSaved(res.theme);
      if (isActiveTheme) {
        await onApply(res.theme.id);
      }
    } catch (e) {
      toast(
        t('settings.appearance.wallpaperRemoveFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    }
  };

  // Close export popover on outside click
  useEffect(() => {
    if (!exportMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (exportMenuRef.current && !exportMenuRef.current.contains(e.target as Node)) {
        setExportMenuOpen(false);
      }
    };
    window.addEventListener('mousedown', onPointerDown);
    return () => window.removeEventListener('mousedown', onPointerDown);
  }, [exportMenuOpen]);

  const handleExport = async (includeAssets: boolean) => {
    setExportMenuOpen(false);
    setExporting(true);
    try {
      if (dirtyRef.current) {
        await persistDraft(draft);
      }
      const res = await client.call('theme.export', {
        theme_id: fullThemeId,
        include_assets: includeAssets,
      });
      const blob = new Blob([JSON.stringify(res.bundle, null, 2)], {
        type: 'application/json;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = includeAssets
        ? `${draft.id}.tobi-theme-bundle.json`
        : `${draft.id}.tobi-theme.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      const skipped = res.bundle.skipped_assets?.length ?? 0;
      if (includeAssets && skipped > 0) {
        toast(t('settings.appearance.exportedPartial', { count: skipped }), { tone: 'info' });
      } else {
        toast(
          includeAssets
            ? t('settings.appearance.exportedWithAssets')
            : t('settings.appearance.exported'),
          { tone: 'success' },
        );
      }
    } catch (e) {
      toast(
        t('settings.appearance.exportFailed', {
          error: e instanceof Error ? e.message : String(e),
        }),
        { tone: 'error' },
      );
    } finally {
      setExporting(false);
    }
  };

  const handleApplyToTobi = async () => {
    setApplying(true);
    try {
      let targetId = fullThemeId;
      if (dirtyRef.current) {
        const saved = await persistDraft(draft);
        if (saved) targetId = saved.id;
      }
      await onApply(targetId);
      toast(t('settings.themeApplied', { id: draft.name }), { tone: 'success' });
    } finally {
      setApplying(false);
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    try {
      await onDeleted(fullThemeId);
      onClose();
    } finally {
      setDeleting(false);
    }
  };

  const activeWallpaper = useMemo(() => {
    const entry = draft.wallpapers[draft.activeWallpaperIndex] ?? draft.wallpapers[0];
    if (!entry) return null;
    const url = resolveThemeWallpaperUrl(entry.url, liveEndpoint);
    if (!url) return null;
    return {
      url,
      kind: entry.kind,
      opacity: draft.opacity,
      blur: draft.blur,
      glass: draft.glass,
    };
  }, [draft.wallpapers, draft.activeWallpaperIndex, draft.opacity, draft.blur, draft.glass, liveEndpoint]);

  const previewPalette = useMemo(
    () => resolvePreviewPalette(draft.appearance, draft.tokens),
    [draft.appearance, draft.tokens],
  );

  const fontSizeNum = useMemo(() => {
    const raw = draft.tokens['--ui-font-size'] ?? '14px';
    const parsed = Number.parseInt(raw, 10);
    return Number.isFinite(parsed) ? Math.max(12, Math.min(18, parsed)) : 14;
  }, [draft.tokens]);

  const fontScaleNum = useMemo(() => {
    const raw = draft.tokens['--ui-font-scale'] ?? '1';
    const parsed = Number.parseFloat(raw);
    return Number.isFinite(parsed) ? Math.max(0.85, Math.min(1.25, parsed)) : 1;
  }, [draft.tokens]);

  const modal = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-xs sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-label={t('settings.appearance.editorTitle')}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="grid h-[min(88vh,820px)] w-[min(95vw,1240px)] grid-cols-1 overflow-hidden rounded-2xl border border-hairline bg-surface shadow-2xl lg:grid-cols-[410px_1fr]">
        {/* Left Pane: Scrollable Controls */}
        <div className="flex min-h-0 flex-col border-b border-hairline bg-surface-container-low/70 lg:border-r lg:border-b-0">
          <div className="flex items-center justify-between border-b border-hairline px-4 py-3">
            <div className="flex items-center gap-2">
              <Icon name="palette" size={18} className="text-primary" />
              <h2 className="font-title text-title-sm text-on-surface">
                {t('settings.appearance.editorTitle')}
              </h2>
            </div>
            <span className="font-label text-label-sm text-on-surface-variant">
              {saveState === 'saving'
                ? t('settings.appearance.saving')
                : saveState === 'error'
                  ? t('settings.appearance.saveError')
                  : t('settings.appearance.autoSaved')}
            </span>
          </div>

          <ScrollArea
            axis="y"
            className="min-h-0 flex-1"
            viewportClassName="flex flex-col gap-6 p-4"
          >
            {/* 1. Name & Base Appearance */}
            <section className="flex flex-col gap-3">
              <h3 className="font-label text-label-md text-on-surface-variant">
                {t('settings.appearance.sectionBasics')}
              </h3>
              <label className="flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('settings.appearance.themeName')}
                </span>
                <input
                  type="text"
                  value={draft.name}
                  onChange={(e) =>
                    updateDraft((prev) => ({ ...prev, name: e.target.value }))
                  }
                  placeholder={t('settings.appearance.themeNamePlaceholder')}
                  className="h-9 rounded-lg border border-hairline bg-surface px-3 font-body text-body-sm text-on-surface outline-none focus:border-primary"
                />
              </label>
              <div className="flex items-center justify-between gap-2">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('settings.appearance.baseAppearance')}
                </span>
                <Segmented<ThemeAppearance>
                  label={t('settings.appearance.baseAppearance')}
                  value={draft.appearance}
                  onChange={(next) => updateDraft((prev) => ({ ...prev, appearance: next }))}
                  options={[
                    { value: 'light', label: t('settings.appearance.light') },
                    { value: 'dark', label: t('settings.appearance.dark') },
                  ]}
                />
              </div>
            </section>

            {/* 2. Wallpapers & Rotation */}
            <section className="flex flex-col gap-3 border-t border-hairline pt-4">
              <div className="flex items-center justify-between gap-2">
                <h3 className="font-label text-label-md text-on-surface-variant">
                  {t('settings.appearance.sectionWallpapers')}
                </h3>
                <Button
                  variant="secondary"
                  size="sm"
                  icon="add_photo_alternate"
                  loading={uploadingWp}
                  onClick={() => fileInputRef.current?.click()}
                >
                  {t('settings.appearance.addWallpaper')}
                </Button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/avif,video/mp4,video/webm"
                  className="hidden"
                  onChange={(e) => void handleUploadWallpaper(e.target.files)}
                />
              </div>

              {draft.wallpapers.length > 0 ? (
                <div className="grid grid-cols-3 gap-2">
                  {draft.wallpapers.map((wp, idx) => {
                    const thumbUrl = resolveThemeWallpaperUrl(wp.url, liveEndpoint);
                    const selected = idx === draft.activeWallpaperIndex;
                    return (
                      <div
                        key={`${wp.file}-${idx}`}
                        className={`group relative aspect-[16/10] overflow-hidden rounded-lg border transition ${
                          selected
                            ? 'border-primary ring-2 ring-primary/40'
                            : 'border-hairline hover:border-outline'
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() =>
                            updateDraft((prev) => ({ ...prev, activeWallpaperIndex: idx }))
                          }
                          className="h-full w-full"
                          title={wp.label || wp.file}
                        >
                          {wp.kind === 'video' ? (
                            <video
                              src={thumbUrl}
                              muted
                              loop
                              autoPlay
                              playsInline
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <img
                              src={thumbUrl}
                              alt={wp.label || ''}
                              draggable={false}
                              className="h-full w-full object-cover"
                            />
                          )}
                        </button>
                        {wp.kind === 'video' && (
                          <span className="pointer-events-none absolute bottom-1 left-1 rounded bg-black/60 px-1 font-label text-[10px] text-white">
                            MP4
                          </span>
                        )}
                        <button
                          type="button"
                          aria-label={t('settings.appearance.removeWallpaper')}
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleRemoveWallpaper(idx);
                          }}
                          className="absolute top-1 right-1 flex h-6 w-6 items-center justify-center rounded-full bg-black/65 text-white opacity-0 transition group-hover:opacity-100 hover:bg-error"
                        >
                          <Icon name="close" size={13} />
                        </button>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="font-body text-body-sm text-on-surface-variant">
                  {t('settings.appearance.noWallpapersHint')}
                </p>
              )}

              {draft.wallpapers.length > 1 && (
                <div className="flex flex-col gap-2 rounded-lg border border-hairline bg-surface p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('settings.appearance.rotationMode')}
                    </span>
                    <Segmented<ThemeWallpaperRotationMode>
                      label={t('settings.appearance.rotationMode')}
                      value={draft.rotationMode}
                      onChange={(next) => updateDraft((prev) => ({ ...prev, rotationMode: next }))}
                      options={[
                        { value: 'fixed', label: t('settings.appearance.rotationFixed') },
                        { value: 'sequential', label: t('settings.appearance.rotationSequential') },
                        { value: 'random', label: t('settings.appearance.rotationRandom') },
                      ]}
                    />
                  </div>
                  {draft.rotationMode !== 'fixed' && (
                    <label className="flex items-center justify-between gap-2">
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {t('settings.appearance.rotationMinutes')}
                      </span>
                      <input
                        type="number"
                        min={1}
                        max={1440}
                        value={draft.rotationMinutes}
                        onChange={(e) =>
                          updateDraft((prev) => ({
                            ...prev,
                            rotationMinutes: Math.max(1, Math.min(1440, Number(e.target.value) || 30)),
                          }))
                        }
                        className="h-8 w-20 rounded-lg border border-hairline bg-surface-container-low px-2 text-right font-code text-code-sm text-on-surface outline-none focus:border-primary"
                      />
                    </label>
                  )}
                </div>
              )}

              {draft.wallpapers.length > 0 && (
                <div className="flex flex-col gap-3">
                  <label className="flex flex-col gap-1">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('settings.themeWallpaperOpacity', { pct: Math.round(draft.opacity * 100) })}
                    </span>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={Math.round(draft.opacity * 100)}
                      onChange={(e) =>
                        updateDraft((prev) => ({
                          ...prev,
                          opacity: Number(e.target.value) / 100,
                        }))
                      }
                      className="w-full accent-primary"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('settings.themeWallpaperBlur', { px: draft.blur })}
                    </span>
                    <input
                      type="range"
                      min={0}
                      max={24}
                      value={draft.blur}
                      onChange={(e) =>
                        updateDraft((prev) => ({ ...prev, blur: Number(e.target.value) }))
                      }
                      className="w-full accent-primary"
                    />
                  </label>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('settings.appearance.glassEffect')}
                    </span>
                    <Switch
                      checked={draft.glass}
                      onChange={(checked) => updateDraft((prev) => ({ ...prev, glass: checked }))}
                      label={t('settings.appearance.glassEffect')}
                    />
                  </div>
                </div>
              )}
            </section>

            {/* 3. Semantic Colors */}
            <section className="flex flex-col gap-3 border-t border-hairline pt-4">
              <h3 className="font-label text-label-md text-on-surface-variant">
                {t('settings.appearance.sectionColors')}
              </h3>
              <div className="grid grid-cols-2 gap-2">
                {COLOR_TOKEN_FIELDS.map((field) => {
                  const fallback =
                    draft.appearance === 'light' ? field.fallbackLight : field.fallbackDark;
                  const currentVal = draft.tokens[field.token] ?? previewPalette[field.token] ?? fallback;
                  const hexVal = toHexColor(currentVal, fallback);
                  return (
                    <label
                      key={field.token}
                      className="flex items-center justify-between gap-2 rounded-lg border border-hairline bg-surface px-3 py-2"
                    >
                      <span className="truncate font-body text-body-sm text-on-surface">
                        {t(field.labelKey as Parameters<typeof t>[0])}
                      </span>
                      <div className="flex items-center gap-1">
                        <input
                          type="color"
                          value={hexVal}
                          onChange={(e) =>
                            updateDraft((prev) => ({
                              ...prev,
                              tokens: { ...prev.tokens, [field.token]: e.target.value },
                            }))
                          }
                          className="h-6 w-6 cursor-pointer rounded border-0 bg-transparent p-0"
                        />
                      </div>
                    </label>
                  );
                })}
              </div>
            </section>

            {/* 4. Typography */}
            <section className="flex flex-col gap-3 border-t border-hairline pt-4">
              <h3 className="font-label text-label-md text-on-surface-variant">
                {t('settings.appearance.sectionFonts')}
              </h3>
              <label className="flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('settings.appearance.codeFont')}
                </span>
                <select
                  value={draft.tokens['--ui-code-font'] ?? ''}
                  onChange={(e) =>
                    updateDraft((prev) => {
                      const nextTokens = { ...prev.tokens };
                      if (e.target.value) nextTokens['--ui-code-font'] = e.target.value;
                      else delete nextTokens['--ui-code-font'];
                      return { ...prev, tokens: nextTokens };
                    })
                  }
                  className="h-9 rounded-lg border border-hairline bg-surface px-3 font-body text-body-sm text-on-surface outline-none focus:border-primary"
                >
                  {CODE_FONT_PRESETS.map((opt) => (
                    <option key={opt.label} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('settings.appearance.fontSize', { px: fontSizeNum })}
                </span>
                <input
                  type="range"
                  min={12}
                  max={18}
                  value={fontSizeNum}
                  onChange={(e) =>
                    updateDraft((prev) => ({
                      ...prev,
                      tokens: { ...prev.tokens, '--ui-font-size': `${e.target.value}px` },
                    }))
                  }
                  className="w-full accent-primary"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {t('settings.appearance.fontScale', { pct: Math.round(fontScaleNum * 100) })}
                </span>
                <input
                  type="range"
                  min={85}
                  max={125}
                  step={5}
                  value={Math.round(fontScaleNum * 100)}
                  onChange={(e) =>
                    updateDraft((prev) => ({
                      ...prev,
                      tokens: {
                        ...prev.tokens,
                        '--ui-font-scale': String(Number(e.target.value) / 100),
                      },
                    }))
                  }
                  className="w-full accent-primary"
                />
              </label>
            </section>

            {/* 5. Danger Zone */}
            <section className="flex flex-col gap-2 border-t border-hairline pt-4">
              {!confirmDelete ? (
                <Button
                  variant="ghost"
                  size="sm"
                  icon="delete"
                  onClick={() => setConfirmDelete(true)}
                  className="justify-start text-error hover:bg-error/10"
                >
                  {t('settings.appearance.deleteThisTheme')}
                </Button>
              ) : (
                <div className="flex items-center justify-between gap-2 rounded-lg border border-error/40 bg-error/10 p-3">
                  <span className="font-body text-body-sm text-error">
                    {t('settings.appearance.deleteConfirm')}
                  </span>
                  <div className="flex items-center gap-2">
                    <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>
                      {t('common.cancel')}
                    </Button>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={deleting}
                      onClick={() => void handleDelete()}
                      className="bg-error text-white hover:bg-error/90"
                    >
                      {t('settings.appearance.confirmDeleteBtn')}
                    </Button>
                  </div>
                </div>
              )}
            </section>
          </ScrollArea>
        </div>

        {/* Right Pane: Live Preview + Floating Capsule Bar */}
        <div className="relative flex min-h-0 flex-col bg-surface-container-lowest p-4 sm:p-6">
          {/* Top-right floating capsule action bar */}
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="h-2 w-2 rounded-full bg-primary" />
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('settings.appearance.livePreview')}
              </span>
            </div>
            <div className="flex items-center gap-1 rounded-full border border-hairline bg-surface px-2 py-1 shadow-sm">
              <div ref={exportMenuRef} className="relative">
                <Button
                  variant="ghost"
                  size="sm"
                  icon="download"
                  loading={exporting}
                  onClick={() => {
                    if (draft.wallpapers.length === 0) {
                      void handleExport(false);
                    } else {
                      setExportMenuOpen((v) => !v);
                    }
                  }}
                  className="rounded-full"
                >
                  {t('settings.appearance.exportScheme')}
                </Button>
                {exportMenuOpen && (
                  <div className="absolute top-full right-0 z-30 mt-2 flex w-64 flex-col gap-1 rounded-xl border border-hairline bg-surface p-2 shadow-xl">
                    <button
                      type="button"
                      onClick={() => void handleExport(true)}
                      className="flex flex-col gap-1 rounded-lg px-3 py-2 text-left transition hover:bg-surface-container"
                    >
                      <span className="font-body text-body-sm font-medium text-on-surface">
                        {t('settings.appearance.exportWithAssets')}
                      </span>
                      <span className="font-body text-body-sm text-on-surface-variant">
                        {t('settings.appearance.exportWithAssetsDesc')}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExport(false)}
                      className="flex flex-col gap-1 rounded-lg px-3 py-2 text-left transition hover:bg-surface-container"
                    >
                      <span className="font-body text-body-sm font-medium text-on-surface">
                        {t('settings.appearance.exportTokensOnly')}
                      </span>
                      <span className="font-body text-body-sm text-on-surface-variant">
                        {t('settings.appearance.exportTokensOnlyDesc')}
                      </span>
                    </button>
                  </div>
                )}
              </div>
              <Button
                variant="primary"
                size="sm"
                icon="check"
                loading={applying}
                onClick={() => void handleApplyToTobi()}
                className="rounded-full"
              >
                {t('settings.appearance.applyToTobi')}
              </Button>
              <IconButton
                icon="close"
                label={t('common.close')}
                size={16}
                onClick={onClose}
                className="h-8 w-8 rounded-full"
              />
            </div>
          </div>

          <div className="min-h-0 flex-1">
            <ThemeLivePreview
              name={draft.name}
              appearance={draft.appearance}
              tokens={draft.tokens}
              wallpaper={activeWallpaper}
            />
          </div>
        </div>
      </div>
    </div>
  );

  return typeof document !== 'undefined' ? createPortal(modal, document.body) : modal;
}
