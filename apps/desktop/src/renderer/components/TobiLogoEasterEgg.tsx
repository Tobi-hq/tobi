/**
 * TobiLogoEasterEgg — playful multi-click easter egg on `NewConversationView`:
 *   - 3 clicks on the kite mark: pops "Tobi" out to the right of the icon
 *   - 3 more clicks (6 total): flips the icon into a red mechanical RESET button
 *   - Clicking RESET swaps 'o' and 'i' -> "Tibo" (press again to toggle back)
 *   - Clicking "Tibo" navigates straight to the ChatGPT subscription plugin page
 */
import { memo, useId, useState } from 'react';
import { useI18n } from '../i18n';
import { TobiLogoMark, Tooltip, cx } from './ui';

export interface TobiLogoEasterEggProps {
  onOpenTiboPlugin?: () => void;
}

function ResetButtonSvg() {
  const uid = useId().replace(/:/g, '');
  const chassisGrad = `tobi-reset-chassis-${uid}`;
  const capGrad = `tobi-reset-cap-${uid}`;
  return (
    <svg
      width={36}
      height={36}
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      className="block select-none"
    >
      <defs>
        <linearGradient id={chassisGrad} x1="0" y1="0" x2="0" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#4b515e" />
          <stop offset="100%" stopColor="#262932" />
        </linearGradient>
        <linearGradient id={capGrad} x1="20" y1="5" x2="20" y2="33" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#ff6b6b" />
          <stop offset="55%" stopColor="#e03131" />
          <stop offset="100%" stopColor="#a61e1e" />
        </linearGradient>
      </defs>
      {/* Brushed metallic square housing */}
      <rect x="2" y="2" width="36" height="36" rx="9" fill={`url(#${chassisGrad})`} />
      <rect
        x="2.5"
        y="2.5"
        width="35"
        height="35"
        rx="8.5"
        stroke="rgba(255,255,255,0.16)"
      />
      {/* Recessed plunger well */}
      <rect x="5" y="6" width="30" height="29" rx="7" fill="#181a20" />
      {/* Tactile crimson keycap */}
      <rect x="6" y="5" width="28" height="27" rx="6" fill={`url(#${capGrad})`} />
      <rect
        x="6.75"
        y="5.75"
        width="26.5"
        height="25.5"
        rx="5.25"
        stroke="rgba(255,255,255,0.34)"
        strokeWidth="1"
      />
      {/* Specular top rim */}
      <path
        d="M10 8.5H30"
        stroke="rgba(255,255,255,0.48)"
        strokeWidth="1.25"
        strokeLinecap="round"
      />
      {/* Stamped RESET legend */}
      <text
        x="20"
        y="21.2"
        textAnchor="middle"
        fill="#fff5f5"
        fontSize="7.4"
        fontWeight="800"
        letterSpacing="0.55"
        fontFamily="ui-sans-serif, system-ui, -apple-system, sans-serif"
      >
        RESET
      </text>
    </svg>
  );
}

/** Interactive logo mark hiding the Tobi -> RESET -> Tibo discovery sequence. */
export const TobiLogoEasterEgg = memo(function TobiLogoEasterEgg({
  onOpenTiboPlugin,
}: TobiLogoEasterEggProps) {
  const { t } = useI18n();
  const [clicks, setClicks] = useState(0);
  const [isTibo, setIsTibo] = useState(false);
  const [swapSeq, setSwapSeq] = useState(0);

  const showLetters = clicks >= 3;
  const showReset = clicks >= 6;

  const chars: { ch: string; slot: number }[] = [
    { ch: 'T', slot: 0 },
    { ch: isTibo ? 'i' : 'o', slot: 1 },
    { ch: 'b', slot: 2 },
    { ch: isTibo ? 'o' : 'i', slot: 3 },
  ];

  const handleTileClick = () => {
    if (!showReset) {
      setClicks((c) => Math.min(6, c + 1));
      return;
    }
    setIsTibo((prev) => !prev);
    setSwapSeq((s) => s + 1);
  };

  const wordmark = (
    <span className="inline-flex items-baseline font-headline text-headline-lg tracking-tight">
      {chars.map(({ ch, slot }) => {
        const isSwapSlot = slot === 1 || slot === 3;
        const swapClass =
          swapSeq > 0 && isSwapSlot
            ? slot === 1
              ? 'tobi-egg-swap-up'
              : 'tobi-egg-swap-down'
            : 'tobi-egg-letter-pop';
        return (
          <span
            key={swapSeq > 0 && isSwapSlot ? `${slot}-${swapSeq}` : `${slot}-intro`}
            style={swapSeq === 0 ? { animationDelay: `${slot * 55}ms` } : undefined}
            className={cx('inline-block', swapClass)}
          >
            {ch}
          </span>
        );
      })}
    </span>
  );

  return (
    <div className="inline-flex items-center justify-center">
      <button
        type="button"
        onClick={handleTileClick}
        aria-label={showReset ? t('newConv.tiboResetButton') : 'Tobi'}
        className={cx(
          'flex h-12 w-12 shrink-0 select-none items-center justify-center rounded-lg border shadow-composer transition-transform duration-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40',
          showReset
            ? 'tobi-egg-reset-flip border-red-900/40 bg-surface-container-highest cursor-pointer hover:brightness-105 active:scale-95'
            : 'border-hairline bg-surface-container-low text-on-surface cursor-default active:scale-95',
        )}
      >
        {showReset ? (
          <ResetButtonSvg />
        ) : (
          <span
            key={`mark-${clicks}`}
            className={cx(
              'inline-flex items-center justify-center',
              clicks > 0 && 'tobi-egg-nudge',
            )}
          >
            <TobiLogoMark size={28} />
          </span>
        )}
      </button>

      <div
        aria-hidden={!showLetters}
        className={cx(
          'grid transition-[grid-template-columns,margin,opacity] duration-300 ease-out motion-reduce:transition-none',
          showLetters
            ? 'ml-3 grid-cols-[1fr] opacity-100'
            : 'pointer-events-none ml-0 grid-cols-[0fr] opacity-0',
        )}
      >
        <div
          className={cx(
            'min-w-0 whitespace-nowrap',
            showLetters ? 'overflow-visible' : 'overflow-hidden',
          )}
        >
          {showLetters &&
            (isTibo ? (
              <Tooltip label={t('newConv.tiboClickHint')} side="top">
                <button
                  type="button"
                  onClick={() => onOpenTiboPlugin?.()}
                  className="inline-flex items-center rounded-md px-2 py-1 text-primary transition-colors hover:bg-primary/10 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                >
                  {wordmark}
                </button>
              </Tooltip>
            ) : (
              <span className="inline-flex select-none items-center px-1 py-1 text-on-surface">
                {wordmark}
              </span>
            ))}
        </div>
      </div>
    </div>
  );
});
