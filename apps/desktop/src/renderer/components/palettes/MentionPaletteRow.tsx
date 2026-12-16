/**
 * MentionPaletteRow — single selectable option row rendered inside `MentionPalette`.
 */
import { Icon, cx } from '../ui';
import type { PaletteAction } from './mentionTypes';

/** Single keyboard/mouse selectable row inside `MentionPalette`. */
export function MentionPaletteRow({
  action,
  selected,
  buttonRef,
  onHover,
}: {
  action: PaletteAction;
  selected: boolean;
  buttonRef: (el: HTMLButtonElement | null) => void;
  onHover: () => void;
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      role="option"
      aria-selected={selected}
      onMouseEnter={onHover}
      onMouseDown={(e) => e.preventDefault()}
      onClick={action.run}
      className={cx(
        'flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left transition-colors',
        selected
          ? 'bg-surface-container text-on-surface'
          : 'text-on-surface hover:bg-surface-container/60',
      )}
    >
      <span className="flex min-w-0 flex-1 items-center gap-2">
        <Icon name={action.icon} size={15} className="shrink-0 text-on-surface-variant" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-label text-label-md text-on-surface">
            {action.title}
          </span>
          {action.subtitle && (
            <span className="block truncate font-body text-body-sm text-on-surface-variant">
              {action.subtitle}
            </span>
          )}
        </span>
      </span>
      <span className="flex shrink-0 items-center gap-1">
        {action.badge && (
          <span className="rounded-sm bg-surface-container-high px-1 py-0 font-label text-[11px] leading-4 text-on-surface-variant">
            {action.badge}
          </span>
        )}
        {action.chevron && (
          <Icon name="chevron_right" size={14} className="text-on-surface-variant" />
        )}
      </span>
    </button>
  );
}
