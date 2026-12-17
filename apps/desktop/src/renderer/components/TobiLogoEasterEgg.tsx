/**
 * TobiLogoEasterEgg — playful multi-click easter egg on `NewConversationView`:
 *   - 3 clicks on the kite mark: pops "Tobi" out to the right of the icon
 *   - 3 more clicks (6 total): flips the icon into a red mechanical RESET button
 *   - Clicking RESET swaps 'o' and 'i' -> "Tibo" (press again to toggle back)
 *   - Clicking "Tibo" navigates straight to the ChatGPT subscription plugin page
 */
import { memo, useState } from 'react';
import { useI18n } from '../i18n';
import { TobiLogoMark, Tooltip, cx } from './ui';

export interface TobiLogoEasterEggProps {
  onOpenTiboPlugin?: () => void;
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
      {showReset ? (
        <div className="tobi-egg-reset-flip tobi-reset-bezel inline-flex shrink-0 items-center rounded-xl border border-hairline p-1">
          <button
            type="button"
            onClick={handleTileClick}
            aria-label={t('newConv.tiboResetButton')}
            className="tobi-reset-cap inline-flex h-10 shrink-0 cursor-pointer select-none items-center justify-center gap-2 rounded-lg border border-red-900/40 px-4 text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500/50"
          >
            <span
              aria-hidden="true"
              className={cx(
                'h-2 w-2 rounded-full transition-colors duration-200',
                isTibo
                  ? 'bg-emerald-300 shadow-[0_0_6px_rgba(110,231,183,0.9)]'
                  : 'bg-red-100/85 shadow-[0_0_4px_rgba(255,255,255,0.6)]',
              )}
            />
            <span className="font-code text-label-md font-bold tracking-widest">RESET</span>
          </button>
        </div>
      ) : (
        <button
          type="button"
          onClick={handleTileClick}
          aria-label="Tobi"
          className="flex h-12 w-12 shrink-0 select-none items-center justify-center rounded-lg border border-hairline bg-surface-container-low text-on-surface shadow-composer transition-transform duration-100 cursor-default active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
        >
          <span
            key={`mark-${clicks}`}
            className={cx(
              'inline-flex items-center justify-center',
              clicks > 0 && 'tobi-egg-nudge',
            )}
          >
            <TobiLogoMark size={28} />
          </span>
        </button>
      )}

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
