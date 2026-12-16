/**
 * CommandPaletteScopeMenu — scope pill dropdown for switching between
 * `commands`, `files`, `threads`, `projects`, and `settings` in `CommandPalette`.
 */
import type { CSSProperties } from 'react';
import { useI18n } from '../../i18n';
import { Icon, cx, useDismiss } from '../ui';
import { SCOPE_META, type PaletteScope } from './slashCommands';

/** Scope selector dropdown pill inside the `CommandPalette` search bar. */
export function CommandPaletteScopeMenu({
  scope,
  open,
  onToggle,
  onClose,
  onSelectScope,
}: {
  scope: PaletteScope;
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  onSelectScope: (next: PaletteScope) => void;
}) {
  const { t } = useI18n();
  const scopeMenuRef = useDismiss(open, onClose);
  const activeScopeMeta = SCOPE_META.find((s) => s.id === scope) ?? SCOPE_META[0];

  return (
    <div ref={scopeMenuRef} className="relative shrink-0">
      <button
        type="button"
        aria-label={t('palette.scopeSelector')}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={onToggle}
        className="inline-flex h-8 items-center gap-2 rounded-full bg-surface-container px-3 font-label text-label-md font-medium text-on-surface transition-colors hover:bg-surface-container-high"
      >
        <span>{t(activeScopeMeta.labelKey)}</span>
        <Icon name="keyboard_arrow_down" size={16} className="text-on-surface-variant" />
      </button>

      {open && (
        <div
          role="listbox"
          aria-label={t('palette.scopeSelector')}
          style={{ '--tobi-origin': 'top left', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute left-0 top-10 z-[70] flex w-40 flex-col gap-1 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
        >
          {SCOPE_META.map((s) => {
            const selected = s.id === scope;
            return (
              <button
                key={s.id}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={() => onSelectScope(s.id)}
                className={cx(
                  'relative flex w-full items-center justify-between rounded-md px-2 py-2 text-left font-label text-label-md transition-colors',
                  selected
                    ? 'bg-primary/10 font-medium text-on-surface'
                    : 'text-on-surface hover:bg-surface-container',
                )}
              >
                <span className="flex items-center gap-rel-related">
                  <span
                    aria-hidden="true"
                    className={cx(
                      'h-3.5 w-1 shrink-0 rounded-full',
                      selected ? 'bg-primary' : 'bg-transparent',
                    )}
                  />
                  <span>{t(s.labelKey)}</span>
                </span>
                {selected && <Icon name="check" size={15} className="shrink-0 text-on-surface" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
