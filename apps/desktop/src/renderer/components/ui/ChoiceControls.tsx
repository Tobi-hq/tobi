/**
 * ChoiceControls — accessible boolean and single-choice form controls
 * (`Switch`, `Checkbox`, and `RadioGroup`) used across settings and modals.
 */
import { useId, useRef, type KeyboardEvent, type ReactNode } from 'react';
import { Icon, cx } from './primitives';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Single selectable option rendered inside `RadioGroup`. */
export interface RadioOption<T extends string> {
  value: T;
  label: ReactNode;
  description?: ReactNode;
  icon?: string;
  disabled?: boolean;
  disabledReason?: string;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function findEnabledOption<T extends string>(
  options: RadioOption<T>[],
  fromIdx: number,
  dir: 1 | -1,
): RadioOption<T> | undefined {
  const n = options.length;
  for (let step = 1; step <= n; step += 1) {
    const candidate = options[(fromIdx + dir * step + n) % n];
    if (candidate && !candidate.disabled) return candidate;
  }
  return undefined;
}

// ---------------------------------------------------------------------------
// Components
// ---------------------------------------------------------------------------

/** Accessible toggle switch for immediate-effect boolean settings. */
export function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cx(
        'group relative w-9 h-5 rounded-full p-1 flex items-center shrink-0',
        'transition-colors duration-move ease-move',
        'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
        checked ? 'bg-primary' : 'bg-surface-container-highest',
        disabled && 'opacity-50 pointer-events-none',
      )}
    >
      <span
        className={cx(
          'w-3 h-3 rounded-full shadow-sm transition-transform duration-move ease-move',
          checked ? 'translate-x-4 bg-on-primary' : 'translate-x-0 bg-surface-container-lowest',
        )}
      />
    </button>
  );
}

/** Accessible form/dialog boolean checkbox with optional description and disabled reason. */
export function Checkbox({
  checked,
  onChange,
  label,
  description,
  disabled,
  disabledReason,
  id,
  className,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  disabledReason?: string;
  id?: string;
  className?: string;
}) {
  const autoId = useId();
  const inputId = id || autoId;

  return (
    <label
      htmlFor={inputId}
      className={cx(
        'group flex items-start gap-gutter-xs select-none',
        disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer',
        className,
      )}
    >
      <span className="relative inline-flex h-5 w-4 shrink-0 items-center justify-center">
        <input
          id={inputId}
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
          className="peer sr-only"
        />
        <span
          aria-hidden="true"
          className={cx(
            'flex h-4 w-4 items-center justify-center rounded-[4px] border transition-colors duration-state-change ease-state-change',
            'peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-primary',
            checked
              ? 'border-primary bg-primary text-on-primary'
              : 'border-hairline bg-surface-container-low group-hover:border-on-surface-variant/60',
          )}
        >
          {checked && <Icon name="check" size={12} />}
        </span>
      </span>
      <span className="flex min-w-0 flex-col gap-rel-tight">
        <span className="font-body text-body-sm text-on-surface leading-snug">{label}</span>
        {description && (
          <span className="font-body text-body-sm text-on-surface-variant leading-snug">
            {description}
          </span>
        )}
        {disabled && disabledReason && (
          <span className="font-body text-body-sm text-on-surface-variant leading-snug">
            {disabledReason}
          </span>
        )}
      </span>
    </label>
  );
}

/** Vertical or card-layout single-choice radio group with full roving keyboard navigation. */
export function RadioGroup<T extends string>({
  options,
  value,
  onChange,
  label,
  orientation = 'vertical',
  variant = 'list',
  className,
}: {
  options: RadioOption<T>[];
  value: T;
  onChange: (next: T) => void;
  label: string;
  orientation?: 'vertical' | 'horizontal';
  variant?: 'list' | 'card';
  className?: string;
}) {
  const btnRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  const selectAndFocus = (opt: RadioOption<T> | undefined) => {
    if (!opt) return;
    onChange(opt.value);
    btnRefs.current[opt.value]?.focus();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight') {
      e.preventDefault();
      selectAndFocus(findEnabledOption(options, idx, 1));
    } else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') {
      e.preventDefault();
      selectAndFocus(findEnabledOption(options, idx, -1));
    } else if (e.key === 'Home') {
      e.preventDefault();
      selectAndFocus(options.find((o) => !o.disabled));
    } else if (e.key === 'End') {
      e.preventDefault();
      selectAndFocus([...options].reverse().find((o) => !o.disabled));
    }
  };

  const firstEnabledIdx = options.findIndex((o) => !o.disabled);
  const activeIdx = options.findIndex((o) => o.value === value && !o.disabled);
  const containerClass =
    variant === 'card' && orientation === 'horizontal'
      ? 'grid grid-cols-1 gap-gutter-sm sm:grid-cols-3'
      : 'flex flex-col gap-gutter-xs';

  return (
    <div
      role="radiogroup"
      aria-label={label}
      aria-orientation={orientation}
      className={cx(containerClass, className)}
    >
      {options.map((opt, idx) => {
        const selected = opt.value === value;
        const focusable = activeIdx >= 0 ? idx === activeIdx : idx === firstEnabledIdx;
        return (
          <button
            key={opt.value}
            ref={(el) => {
              btnRefs.current[opt.value] = el;
            }}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-disabled={opt.disabled || undefined}
            disabled={opt.disabled}
            tabIndex={focusable ? 0 : -1}
            onKeyDown={(e) => handleKeyDown(e, idx)}
            onClick={() => {
              if (!opt.disabled) onChange(opt.value);
            }}
            className={cx(
              'group flex w-full items-start gap-gutter-sm text-left transition-colors duration-state-change ease-state-change',
              'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
              variant === 'card'
                ? 'rounded-lg border px-gutter-sm py-gutter-xs'
                : 'rounded-md border px-gutter-sm py-gutter-xs',
              selected
                ? 'border-primary/70 bg-surface-container text-on-surface'
                : 'border-hairline bg-surface-container-low/50 text-on-surface hover:bg-surface-container',
              opt.disabled && 'cursor-not-allowed opacity-60 hover:bg-surface-container-low/50',
            )}
          >
            <span className="flex h-5 shrink-0 items-center" aria-hidden="true">
              <span
                className={cx(
                  'flex h-4 w-4 items-center justify-center rounded-full border transition-colors duration-state-change ease-state-change',
                  selected
                    ? 'border-primary bg-primary'
                    : 'border-hairline bg-surface-container-lowest group-hover:border-on-surface-variant/60',
                )}
              >
                {selected && <span className="h-1.5 w-1.5 rounded-full bg-on-primary" />}
              </span>
            </span>
            <span className="flex min-w-0 flex-1 flex-col gap-rel-tight">
              <span className="flex items-center gap-gutter-2xs">
                {opt.icon && (
                  <Icon name={opt.icon} size={14} className="shrink-0 text-on-surface-variant" />
                )}
                <span className="font-label text-label-md text-on-surface">{opt.label}</span>
              </span>
              {opt.description && (
                <span className="font-body text-body-sm text-on-surface-variant leading-snug">
                  {opt.description}
                </span>
              )}
              {opt.disabled && opt.disabledReason && (
                <span className="font-body text-body-sm text-on-surface-variant leading-snug">
                  {opt.disabledReason}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}
