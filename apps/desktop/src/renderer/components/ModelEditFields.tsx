/**
 * ModelEditFields — reusable toggle chip and token-limit preset field controls
 * shared by `ModelEditModal` sub-cards.
 */
import { memo } from 'react';
import { Icon, cx } from './ui';

/** Pressable capability/modality pill toggle button. */
export const ToggleChip = memo(function ToggleChip({
  icon,
  label,
  active,
  onClick,
}: {
  icon: string;
  label: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cx(
        'inline-flex items-center gap-1 rounded-md border px-2 py-1 font-label text-label-md transition-colors duration-state-change ease-state-change',
        active
          ? 'border-primary bg-primary text-on-primary'
          : 'border-hairline bg-surface-container-lowest text-on-surface hover:bg-surface-container',
      )}
    >
      <Icon name={icon} size={15} className={active ? 'text-on-primary' : 'text-on-surface-variant'} />
      <span>{label}</span>
    </button>
  );
});

/** Token limit input paired with quick preset pills (e.g. 128K, 200K, 1M). */
export const TokenLimitField = memo(function TokenLimitField({
  label,
  value,
  placeholder,
  presets,
  onChange,
}: {
  label: string;
  value: number | null;
  placeholder: string;
  presets: readonly { label: string; value: number }[];
  onChange: (next: number | null) => void;
}) {
  return (
    <div className="flex flex-col gap-1">
      <span className="font-label text-label-md text-on-surface">{label}</span>
      <div className="flex flex-wrap gap-1">
        {presets.map((p) => {
          const active = value === p.value;
          return (
            <button
              key={p.label}
              type="button"
              onClick={() => onChange(active ? null : p.value)}
              className={cx(
                'rounded-full border px-2 py-0 font-code text-[12px] transition-colors',
                active
                  ? 'border-primary bg-primary text-on-primary'
                  : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
              )}
            >
              {p.label}
            </button>
          );
        })}
      </div>
      <input
        type="number"
        min={0}
        value={value ?? ''}
        placeholder={placeholder}
        onChange={(e) => {
          const raw = e.target.value.trim();
          if (!raw) {
            onChange(null);
            return;
          }
          const n = Number(raw);
          onChange(Number.isFinite(n) && n >= 0 ? Math.round(n) : null);
        }}
        className="w-full rounded-md border border-hairline bg-surface-container-lowest px-3 py-1 font-code text-code-sm text-on-surface placeholder:text-on-surface-variant/70 focus:border-primary focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
      />
    </div>
  );
});

