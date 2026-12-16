/**
 * ProviderAvatar — shared provider avatar renderer and appearance/name persistence
 * helpers (`localStorage` + `config.toml` `provider_profiles_json`).
 */
import { memo } from 'react';
import { BrandLogoIcon, Icon, cx, resolveProviderBrandLogo } from './ui';

export type ProviderAvatarSpec =
  | { kind: 'image'; dataUrl: string }
  | { kind: 'icon'; icon: string; bg?: string }
  | { kind: 'letter'; letter?: string; bg: string };

export interface ProviderProfileOverride {
  displayName?: string;
  avatar?: ProviderAvatarSpec | null;
}

export type ProviderProfilesMap = Record<string, ProviderProfileOverride>;

export const PROVIDER_PROFILE_STORAGE_KEY = 'tobi.desktop.providerProfiles.v1';

export const DEFAULT_PROVIDER_ICONS: Record<string, string> = {
  anthropic: 'psychology',
  openai: 'blur_on',
  deepseek: 'waves',
  gemini: 'sparkle',
  openrouter: 'hub',
  'local-vllm': 'memory',
  ollama: 'memory',
  vllm: 'dns',
};

export const AVATAR_BG_COLORS: readonly string[] = [
  '#4ea568',
  '#3b82f6',
  '#6366f1',
  '#8b5cf6',
  '#ec4899',
  '#f59e0b',
  '#14b8a6',
  '#334155',
];

export const BUILTIN_AVATAR_ICONS: readonly string[] = [
  'psychology',
  'blur_on',
  'waves',
  'sparkle',
  'auto_awesome',
  'hub',
  'memory',
  'dns',
  'bolt',
  'rocket_launch',
  'terminal',
  'cloud',
  'smart_toy',
  'explore',
  'token',
  'code',
  'public',
];

/** Load provider profile overrides from localStorage. */
export function loadLocalProviderProfiles(): ProviderProfilesMap {
  try {
    const raw = window.localStorage.getItem(PROVIDER_PROFILE_STORAGE_KEY);
    if (!raw) return {};
    return parseProviderProfilesJson(raw);
  } catch {
    return {};
  }
}

/** Persist provider profile overrides to localStorage. */
export function persistLocalProviderProfiles(map: ProviderProfilesMap): void {
  try {
    window.localStorage.setItem(PROVIDER_PROFILE_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage errors */
  }
}

/** Parse and sanitize serialized `provider_profiles_json` config values. */
export function parseProviderProfilesJson(raw: unknown): ProviderProfilesMap {
  let obj: unknown = raw;
  if (typeof raw === 'string') {
    if (!raw.trim()) return {};
    try {
      obj = JSON.parse(raw);
    } catch {
      return {};
    }
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return {};
  const out: ProviderProfilesMap = {};
  for (const [key, val] of Object.entries(obj as Record<string, unknown>)) {
    if (!key || !val || typeof val !== 'object' || Array.isArray(val)) continue;
    const rec = val as Record<string, unknown>;
    const displayName =
      typeof rec.displayName === 'string' && rec.displayName.trim()
        ? rec.displayName.trim()
        : undefined;
    let avatar: ProviderAvatarSpec | null | undefined;
    if (rec.avatar && typeof rec.avatar === 'object' && !Array.isArray(rec.avatar)) {
      const av = rec.avatar as Record<string, unknown>;
      if (av.kind === 'image' && typeof av.dataUrl === 'string' && av.dataUrl.startsWith('data:image/')) {
        avatar = { kind: 'image', dataUrl: av.dataUrl };
      } else if (av.kind === 'icon' && typeof av.icon === 'string' && av.icon.trim()) {
        avatar = {
          kind: 'icon',
          icon: av.icon.trim(),
          bg: typeof av.bg === 'string' && av.bg.trim() ? av.bg.trim() : undefined,
        };
      } else if (av.kind === 'letter' && typeof av.bg === 'string' && av.bg.trim()) {
        avatar = {
          kind: 'letter',
          bg: av.bg.trim(),
          letter:
            typeof av.letter === 'string' && av.letter.trim()
              ? av.letter.trim().slice(0, 1).toUpperCase()
              : undefined,
        };
      }
    } else if (rec.avatar === null) {
      avatar = null;
    }
    if (displayName || avatar) {
      out[key] = {
        ...(displayName ? { displayName } : {}),
        ...(avatar ? { avatar } : {}),
      };
    }
  }
  return out;
}

/** Resolve the display name for a provider, preferring user overrides. */
export function resolveProviderDisplayName(
  providerName: string,
  fallbackLabel: string | undefined,
  profiles?: ProviderProfilesMap,
): string {
  const custom = profiles?.[providerName]?.displayName?.trim();
  if (custom) return custom;
  return fallbackLabel?.trim() || providerName;
}

/** Resolve the custom avatar spec for a provider, if configured. */
export function resolveProviderAvatar(
  providerName: string,
  profiles?: ProviderProfilesMap,
): ProviderAvatarSpec | null {
  return profiles?.[providerName]?.avatar ?? null;
}

/** Crop and downscale a user-uploaded image file into a square data URL avatar. */
export function imageFileToAvatarDataUrl(file: File, maxSize = 128): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('read_failed'));
    reader.onload = () => {
      const src = typeof reader.result === 'string' ? reader.result : '';
      if (!src) {
        reject(new Error('empty_image'));
        return;
      }
      const img = new Image();
      img.onerror = () => reject(new Error('decode_failed'));
      img.onload = () => {
        const w = img.naturalWidth || img.width;
        const h = img.naturalHeight || img.height;
        if (!w || !h) {
          reject(new Error('empty_dimensions'));
          return;
        }
        const side = Math.min(w, h);
        const sx = Math.floor((w - side) / 2);
        const sy = Math.floor((h - side) / 2);
        const target = Math.min(maxSize, side);
        const canvas = document.createElement('canvas');
        canvas.width = target;
        canvas.height = target;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          resolve(src);
          return;
        }
        ctx.drawImage(img, sx, sy, side, side, 0, 0, target, target);
        try {
          const webp = canvas.toDataURL('image/webp', 0.85);
          if (webp.startsWith('data:image/webp')) {
            resolve(webp);
            return;
          }
        } catch {
          /* fallback to png */
        }
        resolve(canvas.toDataURL('image/png'));
      };
      img.src = src;
    };
    reader.readAsDataURL(file);
  });
}

/** Render a provider avatar (custom image, colored letter, Kubai icon, or brand SVG). */
export const ProviderAvatar = memo(function ProviderAvatar({
  name,
  displayName,
  fallbackIcon,
  avatar,
  size = 18,
  active = false,
  className,
}: {
  name: string;
  displayName?: string;
  fallbackIcon?: string;
  avatar?: ProviderAvatarSpec | null;
  size?: number;
  active?: boolean;
  className?: string;
}) {
  const initial = ((displayName || name).trim().slice(0, 1) || '?').toUpperCase();

  if (avatar?.kind === 'image') {
    return (
      <img
        src={avatar.dataUrl}
        alt={displayName || name}
        style={{ width: size, height: size }}
        className={cx(
          'shrink-0 rounded-full border border-hairline bg-surface-container object-cover',
          className,
        )}
      />
    );
  }

  if (avatar?.kind === 'letter') {
    const ch = (avatar.letter || initial).slice(0, 1).toUpperCase();
    const fontSize = Math.max(10, Math.round(size * 0.48));
    return (
      <span
        style={{ width: size, height: size, backgroundColor: avatar.bg, fontSize }}
        className={cx(
          'inline-flex shrink-0 items-center justify-center rounded-full font-label font-semibold leading-none text-white select-none',
          className,
        )}
      >
        {ch}
      </span>
    );
  }

  if (avatar?.kind === 'icon') {
    const iconSize = Math.max(12, Math.round(size * 0.62));
    return (
      <span
        style={{
          width: size,
          height: size,
          ...(avatar.bg ? { backgroundColor: avatar.bg } : {}),
        }}
        className={cx(
          'inline-flex shrink-0 items-center justify-center rounded-full',
          avatar.bg
            ? 'text-white'
            : 'border border-hairline bg-surface-container text-on-surface',
          className,
        )}
      >
        <Icon name={avatar.icon} size={iconSize} />
      </span>
    );
  }

  const brandLogo = resolveProviderBrandLogo(name);
  if (brandLogo) {
    if (size >= 40) {
      const logoSize = Math.max(20, Math.round(size * 0.56));
      return (
        <span
          style={{ width: size, height: size }}
          className={cx(
            'inline-flex shrink-0 items-center justify-center rounded-full border border-hairline bg-surface-container text-on-surface select-none',
            className,
          )}
        >
          <BrandLogoIcon src={brandLogo} size={logoSize} />
        </span>
      );
    }
    return (
      <BrandLogoIcon
        src={brandLogo}
        size={size}
        className={cx(
          'shrink-0',
          active ? 'text-on-surface' : 'text-on-surface-variant',
          className,
        )}
      />
    );
  }

  if (size >= 40) {
    const fontSize = Math.round(size * 0.42);
    return (
      <span
        style={{ width: size, height: size, backgroundColor: '#56a66e', fontSize }}
        className={cx(
          'inline-flex shrink-0 items-center justify-center rounded-full font-label font-semibold leading-none text-white select-none',
          className,
        )}
      >
        {initial}
      </span>
    );
  }

  return (
    <Icon
      name={fallbackIcon || DEFAULT_PROVIDER_ICONS[name] || 'dns'}
      size={size}
      className={cx(
        'shrink-0',
        active ? 'text-on-surface' : 'text-on-surface-variant',
        className,
      )}
    />
  );
});
