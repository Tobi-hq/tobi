/**
 * PluginLogo — renders a plugin's visual emblem from a resolved HTTPS URL,
 * safe base64 data URI, or Material icon name, with automatic fallback to `extension`.
 */
import { useEffect, useState } from 'react';
import { Icon, cx } from '../ui';

export type PluginLogoSize = 'xs' | 'sm' | 'md' | 'lg';

const MATERIAL_ICON_RE = /^[a-z][a-z0-9_]*$/i;
const IMAGE_URL_RE =
  /^(?:https:\/\/\S+|data:image\/(?:png|jpeg|jpg|webp|gif|svg\+xml|x-icon);base64,[A-Za-z0-9+/=\s]+)$/i;

const SIZE_MAP: Record<PluginLogoSize, { box: string; iconPx: number; imgPad: string }> = {
  xs: { box: 'h-5 w-5 rounded', iconPx: 14, imgPad: '' },
  sm: { box: 'h-8 w-8 rounded', iconPx: 16, imgPad: 'p-1' },
  md: { box: 'h-9 w-9 rounded', iconPx: 18, imgPad: 'p-1' },
  lg: { box: 'h-12 w-12 rounded-md', iconPx: 24, imgPad: 'p-1' },
};

/** Return true if `icon` resolves to a renderable image URL or safe raster/SVG data URI. */
export function isPluginImageIcon(icon?: string | null): boolean {
  if (!icon) return false;
  return IMAGE_URL_RE.test(icon.trim());
}

/** Uniform square badge displaying a plugin's logo image, Material icon, or default glyph. */
export function PluginLogo({
  icon,
  name,
  size = 'md',
  className,
}: {
  icon?: string | null;
  name?: string;
  size?: PluginLogoSize;
  className?: string;
}) {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [icon]);

  const trimmed = icon?.trim() ?? '';
  const { box, iconPx, imgPad } = SIZE_MAP[size];
  const isImage = isPluginImageIcon(trimmed) && !imgFailed;
  const isMaterial = !isImage && trimmed.length > 0 && MATERIAL_ICON_RE.test(trimmed);

  return (
    <div
      className={cx(
        'flex shrink-0 items-center justify-center overflow-hidden',
        size !== 'xs' && 'border border-hairline bg-surface-container',
        box,
        className,
      )}
    >
      {isImage ? (
        <img
          src={trimmed}
          alt={name ?? ''}
          loading="lazy"
          decoding="async"
          onError={() => setImgFailed(true)}
          className={cx('h-full w-full object-contain', imgPad)}
        />
      ) : (
        <Icon name={isMaterial ? trimmed : 'extension'} size={iconPx} className="text-on-surface" />
      )}
    </div>
  );
}
