/**
 * ThemeManager — manages built-in themes + pure-data plugin themes (`theme.*`),
 * live token overrides, CSS sanitization, and synchronous first-paint snapshots.
 *
 * Pure renderer logic: persists only a validated token snapshot in localStorage
 * for zero-FOUC startup and syncs authoritative selection via `config.set`.
 */
import type { TobiRpcClient } from '../../rpc/client';
import type { PluginThemeDefinition, ThemeAppearance, ThemeWallpaper } from '../../rpc/protocol';

export interface ThemeSnapshot {
  themeId: string | null;
  appearance: ThemeAppearance;
  tokens: Record<string, string>;
  wallpaper?: ThemeWallpaper | null;
}

export interface ThemeWallpaperPrefs {
  enabled: boolean;
  opacity: number | null;
  blur: number | null;
}

export const THEME_SNAPSHOT_KEY = 'tobi.desktop.themeSnapshot';
export const THEME_WALLPAPER_PREFS_KEY = 'tobi.desktop.themeWallpaperPrefs.v1';
export const THEME_WALLPAPER_CHANGED_EVENT = 'tobi:theme-wallpaper-changed';

export const ALLOWED_THEME_TOKENS = new Set<string>([
  '--primary',
  '--on-primary',
  '--primary-container',
  '--on-primary-container',
  '--secondary',
  '--on-secondary',
  '--secondary-container',
  '--on-secondary-container',
  '--tertiary',
  '--on-tertiary',
  '--tertiary-container',
  '--on-tertiary-container',
  '--error',
  '--on-error',
  '--error-container',
  '--on-error-container',
  '--background',
  '--on-background',
  '--surface',
  '--surface-dim',
  '--surface-bright',
  '--surface-container-lowest',
  '--surface-container-low',
  '--surface-container',
  '--surface-container-high',
  '--surface-container-highest',
  '--on-surface',
  '--surface-variant',
  '--on-surface-variant',
  '--outline',
  '--outline-variant',
  '--inverse-surface',
  '--inverse-on-surface',
  '--inverse-primary',
  '--diff-add',
  '--diff-add-bg',
  '--diff-add-hl',
  '--diff-del',
  '--diff-del-bg',
  '--diff-del-hl',
  '--status-running',
  '--hairline',
  '--ui-font-size',
  '--ui-font-scale',
  '--ui-font-family',
  '--ui-code-font',
  '--radius-sm',
  '--radius-md',
  '--radius-lg',
]);

const UNSAFE_CSS_VALUE_RE = /url\s*\(|expression\s*\(|javascript:|vbscript:|data:|@import|[;{}]|\/\*/i;

const FONT_OVERRIDE_TOKENS = new Set([
  '--ui-font-size',
  '--ui-font-scale',
  '--ui-font-family',
  '--ui-code-font',
]);

/** Return true if a CSS variable value is bounded and free of injection vectors. */
export function isSafeCssValue(val: unknown): val is string {
  if (typeof val !== 'string') return false;
  const trimmed = val.trim();
  if (!trimmed || trimmed.length > 256) return false;
  return !UNSAFE_CSS_VALUE_RE.test(trimmed);
}

/** Filter a token map down to allowlisted CSS custom properties with safe values. */
export function sanitizeThemeTokens(
  tokens: Record<string, unknown> | null | undefined,
): Record<string, string> {
  if (!tokens || typeof tokens !== 'object') return {};
  const clean: Record<string, string> = {};
  for (const [k, v] of Object.entries(tokens)) {
    if (ALLOWED_THEME_TOKENS.has(k) && isSafeCssValue(v)) {
      clean[k] = v.trim();
    }
  }
  return clean;
}

/** Apply sanitized theme tokens onto `document.documentElement`. */
export function applyThemeTokens(
  tokens: Record<string, unknown> | null | undefined,
  options?: { preserveFontSettings?: boolean },
): Record<string, string> {
  if (typeof document === 'undefined') return {};
  const root = document.documentElement;
  const clean = sanitizeThemeTokens(tokens);
  for (const name of ALLOWED_THEME_TOKENS) {
    if (options?.preserveFontSettings && FONT_OVERRIDE_TOKENS.has(name) && !(name in clean)) {
      continue;
    }
    if (name in clean) {
      root.style.setProperty(name, clean[name]);
    } else if (!FONT_OVERRIDE_TOKENS.has(name)) {
      root.style.removeProperty(name);
    }
  }
  return clean;
}

let wallpaperPrefsCache: ThemeWallpaperPrefs | null = null;
let snapshotWallpaperCache: ThemeWallpaper | null = null;

function emitWallpaperChanged(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(THEME_WALLPAPER_CHANGED_EVENT));
  }
}

/** Load persisted user wallpaper visibility/opacity/blur preferences. */
export function loadThemeWallpaperPrefs(): ThemeWallpaperPrefs {
  try {
    const raw = window.localStorage.getItem(THEME_WALLPAPER_PREFS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ThemeWallpaperPrefs>;
      if (parsed && typeof parsed === 'object') {
        const prefs: ThemeWallpaperPrefs = {
          enabled: parsed.enabled !== false,
          opacity:
            typeof parsed.opacity === 'number' && Number.isFinite(parsed.opacity)
              ? Math.max(0, Math.min(1, parsed.opacity))
              : null,
          blur:
            typeof parsed.blur === 'number' && Number.isFinite(parsed.blur)
              ? Math.max(0, Math.min(40, Math.round(parsed.blur)))
              : null,
        };
        wallpaperPrefsCache = prefs;
        return { ...prefs };
      }
    }
  } catch {
    /* ignore storage errors */
  }
  return wallpaperPrefsCache
    ? { ...wallpaperPrefsCache }
    : { enabled: true, opacity: null, blur: null };
}

/** Persist user wallpaper preferences and notify live listeners. */
export function saveThemeWallpaperPrefs(prefs: ThemeWallpaperPrefs): void {
  const clean: ThemeWallpaperPrefs = {
    enabled: Boolean(prefs.enabled),
    opacity:
      typeof prefs.opacity === 'number' && Number.isFinite(prefs.opacity)
        ? Math.max(0, Math.min(1, prefs.opacity))
        : null,
    blur:
      typeof prefs.blur === 'number' && Number.isFinite(prefs.blur)
        ? Math.max(0, Math.min(40, Math.round(prefs.blur)))
        : null,
  };
  wallpaperPrefsCache = clean;
  try {
    window.localStorage.setItem(THEME_WALLPAPER_PREFS_KEY, JSON.stringify(clean));
  } catch {
    /* ignore storage errors */
  }
  emitWallpaperChanged();
}

function sanitizeWallpaper(raw: unknown): ThemeWallpaper | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const url = typeof r.url === 'string' ? r.url.trim() : '';
  if (!url.startsWith('/theme-wallpaper/')) return null;
  const kind = r.kind === 'video' ? 'video' : 'image';
  const mime = typeof r.mime_type === 'string' && r.mime_type.trim() ? r.mime_type.trim() : 'image/png';
  const opacity =
    typeof r.opacity === 'number' && Number.isFinite(r.opacity)
      ? Math.max(0, Math.min(1, r.opacity))
      : 0.22;
  const blur =
    typeof r.blur === 'number' && Number.isFinite(r.blur)
      ? Math.max(0, Math.min(40, Math.round(r.blur)))
      : 0;
  return {
    file: typeof r.file === 'string' ? r.file : '',
    kind,
    mime_type: mime,
    opacity,
    blur,
    glass: Boolean(r.glass),
    url,
  };
}

/** Persist a sanitized theme snapshot in `localStorage` for zero-FOUC boot. */
export function saveThemeSnapshot(snapshot: ThemeSnapshot | null): void {
  snapshotWallpaperCache = snapshot ? sanitizeWallpaper(snapshot.wallpaper) : null;
  try {
    if (!snapshot) {
      window.localStorage.removeItem(THEME_SNAPSHOT_KEY);
      emitWallpaperChanged();
      return;
    }
    const clean = sanitizeThemeTokens(snapshot.tokens);
    window.localStorage.setItem(
      THEME_SNAPSHOT_KEY,
      JSON.stringify({
        themeId: snapshot.themeId,
        appearance: snapshot.appearance,
        tokens: clean,
        wallpaper: snapshotWallpaperCache,
      }),
    );
  } catch {
    /* ignore storage errors */
  }
  emitWallpaperChanged();
}

/** Read and sanitize the cached first-paint theme snapshot from `localStorage`. */
export function loadThemeSnapshot(): ThemeSnapshot | null {
  try {
    const raw = window.localStorage.getItem(THEME_SNAPSHOT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ThemeSnapshot>;
    if (!parsed || typeof parsed !== 'object') return null;
    return {
      themeId: typeof parsed.themeId === 'string' ? parsed.themeId : null,
      appearance: parsed.appearance === 'dark' ? 'dark' : 'light',
      tokens: sanitizeThemeTokens(parsed.tokens),
      wallpaper: sanitizeWallpaper(parsed.wallpaper) ?? snapshotWallpaperCache,
    };
  } catch {
    return null;
  }
}

/** Fetch and apply either a built-in base appearance or a plugin theme by ID. */
export async function applyPluginThemeById(
  client: TobiRpcClient,
  themeId: string | null,
  onBaseThemeChange?: (mode: 'system' | 'light' | 'dark') => void,
): Promise<{ applied: PluginThemeDefinition | null; overrides: Record<string, string> }> {
  if (!themeId || themeId === 'system' || themeId === 'light' || themeId === 'dark') {
    const res = await client
      .call('theme.list', {})
      .catch(() => ({ themes: [], overrides: {} as Record<string, string> }));
    const overrides = sanitizeThemeTokens(res.overrides);
    applyThemeTokens(overrides, { preserveFontSettings: true });
    if (themeId === 'dark' || themeId === 'light') {
      onBaseThemeChange?.(themeId);
      saveThemeSnapshot({ themeId: null, appearance: themeId, tokens: overrides });
    } else {
      onBaseThemeChange?.('system');
      const isDark =
        typeof window !== 'undefined' &&
        window.matchMedia?.('(prefers-color-scheme: dark)').matches;
      saveThemeSnapshot({
        themeId: null,
        appearance: isDark ? 'dark' : 'light',
        tokens: overrides,
      });
    }
    return { applied: null, overrides };
  }

  const res = await client.call('theme.get', { theme_id: themeId });
  const theme = res.theme ?? (res as unknown as PluginThemeDefinition);
  const merged = {
    ...(theme.tokens ?? {}),
    ...(res.overrides ?? {}),
  };
  const clean = applyThemeTokens(merged, { preserveFontSettings: true });
  const appearance: ThemeAppearance = theme.appearance === 'light' ? 'light' : 'dark';
  onBaseThemeChange?.(appearance);
  saveThemeSnapshot({
    themeId: theme.id || themeId,
    appearance,
    tokens: clean,
    wallpaper: sanitizeWallpaper(theme.wallpaper),
  });
  return { applied: theme, overrides: sanitizeThemeTokens(res.overrides) };
}
