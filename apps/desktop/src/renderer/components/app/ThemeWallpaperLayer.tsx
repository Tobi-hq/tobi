/**
 * ThemeWallpaperLayer — bottom-most inert background layer rendering validated
 * local image or muted looping video wallpapers declared by pure-data themes.
 */
import { memo, useEffect, useState } from 'react';
import type { ThemeWallpaper } from '../../../rpc/protocol';
import {
  THEME_WALLPAPER_CHANGED_EVENT,
  loadThemeSnapshot,
  loadThemeWallpaperPrefs,
  type ThemeWallpaperPrefs,
} from '../../state/theme';

function resolveWallpaperHttpUrl(relUrl: string, endpoint?: string): string {
  if (!relUrl.startsWith('/theme-wallpaper/')) return '';
  if (!endpoint) return relUrl;
  const httpBase = endpoint.replace(/^ws:/i, 'http:').replace(/^wss:/i, 'https:');
  try {
    const origin = new URL(httpBase).origin;
    return `${origin}${relUrl}`;
  } catch {
    return relUrl;
  }
}

export const ThemeWallpaperLayer = memo(function ThemeWallpaperLayer() {
  const [wallpaper, setWallpaper] = useState<ThemeWallpaper | null>(
    () => loadThemeSnapshot()?.wallpaper ?? null,
  );
  const [prefs, setPrefs] = useState<ThemeWallpaperPrefs>(() => loadThemeWallpaperPrefs());
  const [endpoint, setEndpoint] = useState<string | undefined>(undefined);

  useEffect(() => {
    const sync = () => {
      setWallpaper(loadThemeSnapshot()?.wallpaper ?? null);
      setPrefs(loadThemeWallpaperPrefs());
    };
    window.addEventListener(THEME_WALLPAPER_CHANGED_EVENT, sync);
    return () => window.removeEventListener(THEME_WALLPAPER_CHANGED_EVENT, sync);
  }, []);

  useEffect(() => {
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
  }, [wallpaper?.url]);

  const active = Boolean(wallpaper && prefs.enabled);
  const src = active && wallpaper ? resolveWallpaperHttpUrl(wallpaper.url, endpoint) : '';
  const opacity = wallpaper ? (prefs.opacity ?? wallpaper.opacity) : 0;
  const blur = wallpaper ? (prefs.blur ?? wallpaper.blur) : 0;

  useEffect(() => {
    if (typeof document === 'undefined') return;
    if (active && wallpaper?.glass) {
      document.documentElement.dataset.tobiWallpaperGlass = '1';
    } else {
      delete document.documentElement.dataset.tobiWallpaperGlass;
    }
    return () => {
      delete document.documentElement.dataset.tobiWallpaperGlass;
    };
  }, [active, wallpaper?.glass]);

  if (!active || !wallpaper || !src) return null;

  const mediaStyle = {
    opacity,
    filter: blur > 0 ? `blur(${blur}px)` : undefined,
    transform: blur > 0 ? 'scale(1.04)' : undefined,
  };

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 overflow-hidden select-none"
    >
      {wallpaper.kind === 'video' ? (
        <video
          key={src}
          src={src}
          autoPlay
          loop
          muted
          playsInline
          style={mediaStyle}
          className="h-full w-full object-cover"
        />
      ) : (
        <img
          key={src}
          src={src}
          alt=""
          draggable={false}
          style={mediaStyle}
          className="h-full w-full object-cover"
        />
      )}
    </div>
  );
});
