/**
 * ThemeWallpaperLayer — bottom-most inert background layer rendering validated
 * local image or muted looping video wallpapers declared by pure-data themes.
 */
import { memo, useEffect, useState } from 'react';
import {
  THEME_WALLPAPER_CHANGED_EVENT,
  loadThemeSnapshot,
  loadThemeWallpaperPrefs,
  resolveThemeWallpaperUrl,
  type ThemeSnapshot,
  type ThemeWallpaperPrefs,
} from '../../state/theme';

export const ThemeWallpaperLayer = memo(function ThemeWallpaperLayer({
  endpoint: endpointProp,
}: {
  endpoint?: string;
}) {
  const [snapshot, setSnapshot] = useState<ThemeSnapshot | null>(() => loadThemeSnapshot());
  const [prefs, setPrefs] = useState<ThemeWallpaperPrefs>(() => loadThemeWallpaperPrefs());
  const [endpoint, setEndpoint] = useState<string | undefined>(endpointProp);
  const [rotatedIdx, setRotatedIdx] = useState<number>(
    () => loadThemeSnapshot()?.activeWallpaperIndex ?? 0,
  );

  useEffect(() => {
    const sync = () => {
      const nextSnap = loadThemeSnapshot();
      setSnapshot(nextSnap);
      setRotatedIdx(nextSnap?.activeWallpaperIndex ?? 0);
      setPrefs(loadThemeWallpaperPrefs());
    };
    window.addEventListener(THEME_WALLPAPER_CHANGED_EVENT, sync);
    return () => window.removeEventListener(THEME_WALLPAPER_CHANGED_EVENT, sync);
  }, []);

  const wallpaper = snapshot?.wallpaper ?? null;
  const wallpapers = snapshot?.wallpapers ?? [];
  const rotationMode = snapshot?.rotationMode ?? 'fixed';
  const rotationMinutes = snapshot?.rotationMinutes ?? 30;

  useEffect(() => {
    if (wallpapers.length <= 1 || rotationMode === 'fixed') return;
    const ms = Math.max(1, rotationMinutes) * 60_000;
    const timer = window.setInterval(() => {
      setRotatedIdx((prev) => {
        if (wallpapers.length <= 1) return 0;
        if (rotationMode === 'random') {
          let next = Math.floor(Math.random() * wallpapers.length);
          if (next === prev) next = (prev + 1) % wallpapers.length;
          return next;
        }
        return (prev + 1) % wallpapers.length;
      });
    }, ms);
    return () => window.clearInterval(timer);
  }, [wallpapers.length, rotationMode, rotationMinutes]);

  const activeEntry =
    wallpapers.length > 0 ? (wallpapers[rotatedIdx % wallpapers.length] ?? wallpapers[0]) : null;
  const activeUrl = activeEntry?.url ?? wallpaper?.url ?? '';
  const activeKind = activeEntry?.kind ?? wallpaper?.kind ?? 'image';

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
  }, [endpointProp, activeUrl]);

  const active = Boolean((wallpaper || activeEntry) && prefs.enabled);
  const src = active && activeUrl ? resolveThemeWallpaperUrl(activeUrl, endpoint) : '';
  const opacity = wallpaper ? (prefs.opacity ?? wallpaper.opacity) : 0.22;
  const blur = wallpaper ? (prefs.blur ?? wallpaper.blur) : 0;

  useEffect(() => {
    if (typeof document === 'undefined') return;
    if (active) {
      document.documentElement.dataset.tobiWallpaper = '1';
      document.documentElement.style.setProperty('--tobi-wallpaper-opacity', String(opacity));
    } else {
      delete document.documentElement.dataset.tobiWallpaper;
      document.documentElement.style.removeProperty('--tobi-wallpaper-opacity');
    }
    if (active && wallpaper?.glass) {
      document.documentElement.dataset.tobiWallpaperGlass = '1';
    } else {
      delete document.documentElement.dataset.tobiWallpaperGlass;
    }
    return () => {
      delete document.documentElement.dataset.tobiWallpaper;
      delete document.documentElement.dataset.tobiWallpaperGlass;
      document.documentElement.style.removeProperty('--tobi-wallpaper-opacity');
    };
  }, [active, opacity, wallpaper?.glass]);

  if (!active || !src) return null;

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
      {activeKind === 'video' ? (
        <video
          key={src}
          src={src}
          autoPlay
          loop
          muted
          playsInline
          preload="auto"
          onLoadedData={(e) => {
            void e.currentTarget.play().catch(() => undefined);
          }}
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
