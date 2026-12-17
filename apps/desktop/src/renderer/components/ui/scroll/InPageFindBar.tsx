/**
 * Floating compact in-page find bar (Ctrl/Cmd+F) paired with ScrollArea track marks.
 *
 * Uses strict 4px spacing tokens and clean keyboard navigation (Enter = next,
 * Shift+Enter = prev, Escape = close).
 */
import { memo, useEffect, useRef } from 'react';
import { Icon, IconButton, cx } from '../primitives';

export interface InPageFindBarProps {
  open: boolean;
  query: string;
  onChangeQuery: (value: string) => void;
  matchCount: number;
  activeIndex: number;
  onNext: () => void;
  onPrev: () => void;
  onClose: () => void;
  placeholder: string;
  noMatchesLabel: string;
  prevLabel: string;
  nextLabel: string;
  closeLabel: string;
  className?: string;
}

export const InPageFindBar = memo(function InPageFindBar({
  open,
  query,
  onChangeQuery,
  matchCount,
  activeIndex,
  onNext,
  onPrev,
  onClose,
  placeholder,
  noMatchesLabel,
  prevLabel,
  nextLabel,
  closeLabel,
  className,
}: InPageFindBarProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    const raf = window.requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });
    return () => window.cancelAnimationFrame(raf);
  }, [open]);

  if (!open) return null;

  const hasQuery = query.trim().length > 0;
  const countText = !hasQuery
    ? ''
    : matchCount === 0
      ? noMatchesLabel
      : `${Math.min(activeIndex + 1, matchCount)} / ${matchCount}`;

  return (
    <div
      role="search"
      className={cx(
        'tobi-find-bar tobi-popover-in absolute right-6 top-3 z-30 flex items-center gap-rel-tight rounded-xl border border-hairline bg-surface-container-lowest/95 px-inset-sm py-inset-micro shadow-popover backdrop-blur',
        className,
      )}
    >
      <Icon name="search" size={14} className="shrink-0 text-on-surface-variant" />
      <input
        ref={inputRef}
        type="text"
        value={query}
        onChange={(e) => onChangeQuery(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            onClose();
          } else if (e.key === 'Enter') {
            e.preventDefault();
            if (e.shiftKey) onPrev();
            else onNext();
          }
        }}
        className="w-44 bg-transparent font-body text-body-sm text-on-surface outline-none placeholder:text-on-surface-variant"
      />
      {countText && (
        <span className="shrink-0 font-label text-label-sm text-on-surface-variant tabular-nums">
          {countText}
        </span>
      )}
      <IconButton
        icon="keyboard_arrow_up"
        size={14}
        label={prevLabel}
        onClick={onPrev}
        disabled={matchCount === 0}
        className="h-6 w-6"
      />
      <IconButton
        icon="keyboard_arrow_down"
        size={14}
        label={nextLabel}
        onClick={onNext}
        disabled={matchCount === 0}
        className="h-6 w-6"
      />
      <IconButton
        icon="close"
        size={14}
        label={closeLabel}
        onClick={onClose}
        className="h-6 w-6"
      />
    </div>
  );
});
