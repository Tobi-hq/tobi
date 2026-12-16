/**
 * Original 16x16 pixel-art Black-Eared Kite sprite badges for Swarm
 * Coordinator and worker subagents. Designed to render crisply both inside
 * HTML cards (`SwarmAvatar`) and directly inside SVG graphs (`PixelKiteSprite`).
 */
import { memo } from 'react';
import { cx } from '../../ui';
import { getSwarmAvatarTheme } from './swarmModel';

export type SwarmAvatarSize = 'xs' | 'sm' | 'md' | 'lg';

const SIZE_CLASSES: Record<SwarmAvatarSize, string> = {
  xs: 'h-5 w-5 rounded-md',
  sm: 'h-7 w-7 rounded-lg',
  md: 'h-8 w-8 rounded-lg',
  lg: 'h-11 w-11 rounded-xl',
};

const DOT_COLOR: Record<string, string> = {
  running: 'bg-status-running',
  waiting: 'bg-warning',
  done: 'bg-diff-add',
  failed: 'bg-diff-del',
};

function spriteVariant(handle: string): number {
  let sum = 0;
  for (let i = 0; i < handle.length; i += 1) {
    sum += handle.charCodeAt(i);
  }
  return sum % 3;
}

/**
 * Crisp 16x16 pixel-art Black-Eared Kite sprite (`shapeRendering="crispEdges"`).
 * Pass `x` and `y` when embedding directly inside a parent `<svg>` graph.
 */
export const PixelKiteSprite = memo(function PixelKiteSprite({
  handle,
  isCoordinator = false,
  muted = false,
  size = 24,
  x,
  y,
}: {
  handle: string;
  isCoordinator?: boolean;
  muted?: boolean;
  size?: number;
  x?: number;
  y?: number;
}) {
  const theme = getSwarmAvatarTheme(handle, isCoordinator);
  const variant = spriteVariant(handle);
  const dark = isCoordinator ? '#0c0a09' : '#1e293b';
  const main = isCoordinator ? '#3f2e24' : theme.accent;
  const belly = isCoordinator ? '#e7e5e4' : theme.bg;
  const ear = isCoordinator ? '#1c1917' : theme.fg;
  const beak = isCoordinator ? '#f59e0b' : '#f59e0b';

  return (
    <svg
      x={x}
      y={y}
      width={size}
      height={size}
      viewBox="0 0 16 16"
      shapeRendering="crispEdges"
      style={muted ? { filter: 'grayscale(0.9)', opacity: 0.6 } : undefined}
      aria-hidden="true"
    >
      {isCoordinator ? (
        <>
          {/* Golden 3-point crown */}
          <rect x="4" y="1" width="1" height="2" fill="#fbbf24" />
          <rect x="7" y="0" width="2" height="3" fill="#fde047" />
          <rect x="11" y="1" width="1" height="2" fill="#fbbf24" />
          <rect x="4" y="2" width="8" height="1" fill="#f59e0b" />
          {/* Head + black-eared tufts */}
          <rect x="3" y="4" width="2" height="2" fill={ear} />
          <rect x="11" y="4" width="2" height="2" fill={ear} />
          <rect x="4" y="3" width="8" height="9" fill={main} />
          <rect x="3" y="5" width="10" height="6" fill={main} />
          {/* Dark ear-stripe mask */}
          <rect x="3" y="6" width="3" height="3" fill={ear} />
          <rect x="10" y="6" width="3" height="3" fill={ear} />
          {/* Eyes */}
          <rect x="5" y="6" width="2" height="2" fill="#fef3c7" />
          <rect x="9" y="6" width="2" height="2" fill="#fef3c7" />
          <rect x="6" y="7" width="1" height="1" fill={dark} />
          <rect x="10" y="7" width="1" height="1" fill={dark} />
          {/* Hooked beak */}
          <rect x="7" y="8" width="2" height="2" fill={beak} />
          <rect x="7" y="10" width="1" height="1" fill="#d97706" />
          {/* Feathered chest + wings */}
          <rect x="5" y="11" width="6" height="3" fill={belly} />
          <rect x="2" y="9" width="2" height="4" fill={ear} />
          <rect x="12" y="9" width="2" height="4" fill={ear} />
          {/* Feet */}
          <rect x="5" y="14" width="2" height="1" fill={beak} />
          <rect x="9" y="14" width="2" height="1" fill={beak} />
        </>
      ) : (
        <>
          {/* Kite ear tufts / crest by variant */}
          {variant === 0 && (
            <>
              <rect x="3" y="2" width="2" height="2" fill={ear} />
              <rect x="11" y="2" width="2" height="2" fill={ear} />
            </>
          )}
          {variant === 1 && (
            <>
              <rect x="6" y="1" width="3" height="2" fill={ear} />
              <rect x="4" y="2" width="1" height="2" fill={ear} />
              <rect x="11" y="2" width="1" height="2" fill={ear} />
            </>
          )}
          {variant === 2 && (
            <>
              <rect x="3" y="1" width="2" height="3" fill={ear} />
              <rect x="11" y="1" width="2" height="3" fill={ear} />
              <rect x="6" y="2" width="4" height="1" fill={ear} />
            </>
          )}
          {/* Round kite head & body */}
          <rect x="4" y="3" width="8" height="9" fill={main} />
          <rect x="3" y="5" width="10" height="6" fill={main} />
          {/* Dark kite ear-patch */}
          <rect x="3" y="6" width="2" height="2" fill={ear} />
          <rect x="11" y="6" width="2" height="2" fill={ear} />
          {/* Facial disc / belly */}
          <rect x="5" y="5" width="6" height="4" fill={belly} />
          <rect x="5" y="10" width="6" height="3" fill={belly} />
          {/* Expressive eyes (visor look for variant 1) */}
          {variant === 1 ? (
            <>
              <rect x="4" y="6" width="3" height="2" fill={dark} />
              <rect x="9" y="6" width="3" height="2" fill={dark} />
              <rect x="5" y="6" width="1" height="1" fill="#ffffff" />
              <rect x="10" y="6" width="1" height="1" fill="#ffffff" />
            </>
          ) : (
            <>
              <rect x="5" y="6" width="2" height="2" fill={dark} />
              <rect x="9" y="6" width="2" height="2" fill={dark} />
              <rect x="5" y="6" width="1" height="1" fill="#ffffff" />
              <rect x="9" y="6" width="1" height="1" fill="#ffffff" />
            </>
          )}
          {/* Hooked beak */}
          <rect x="7" y="8" width="2" height="1" fill={beak} />
          <rect x="7" y="9" width="1" height="1" fill="#d97706" />
          {/* Side wing tips + feet */}
          <rect x="2" y="9" width="2" height="3" fill={ear} />
          <rect x="12" y="9" width="2" height="3" fill={ear} />
          <rect x="5" y="13" width="2" height="1" fill={beak} />
          <rect x="9" y="13" width="2" height="1" fill={beak} />
        </>
      )}
    </svg>
  );
});

/** Rounded avatar card wrapping `PixelKiteSprite` with an optional live status dot. */
export const SwarmAvatar = memo(function SwarmAvatar({
  handle,
  isCoordinator = false,
  size = 'md',
  muted = false,
  statusDot = null,
}: {
  handle: string;
  isCoordinator?: boolean;
  size?: SwarmAvatarSize;
  muted?: boolean;
  statusDot?: 'running' | 'waiting' | 'done' | 'failed' | null;
}) {
  const theme = getSwarmAvatarTheme(handle, isCoordinator);
  const pxSize = size === 'lg' ? 30 : size === 'md' ? 22 : size === 'sm' ? 18 : 14;

  return (
    <div
      className={cx(
        'relative inline-flex shrink-0 items-center justify-center border shadow-xs select-none',
        SIZE_CLASSES[size],
        muted && 'grayscale opacity-55',
      )}
      style={{
        backgroundColor: theme.bg,
        borderColor: theme.border,
        color: theme.fg,
      }}
      aria-hidden="true"
    >
      <PixelKiteSprite
        handle={handle}
        isCoordinator={isCoordinator}
        muted={muted}
        size={pxSize}
      />

      {statusDot && DOT_COLOR[statusDot] && (
        <span
          className={cx(
            'absolute bottom-0 right-0 h-2.5 w-2.5 rounded-full ring-2 ring-surface-container-lowest',
            DOT_COLOR[statusDot],
          )}
        />
      )}
    </div>
  );
});
