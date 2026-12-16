/**
 * TomlFieldControls — reusable chip-list editor (`PatternListEditor`) and
 * numeric field row (`TomlNumberField`) for TOML-backed Settings cards.
 */
import { useState } from 'react';
import { Button, IconButton } from '../ui';

// ---------------------------------------------------------------------------
// Primary Exports
// ---------------------------------------------------------------------------

/** Reusable add/remove chip list editor for TOML string array fields. */
export function PatternListEditor({
  label,
  hint,
  items,
  placeholder,
  addLabel,
  emptyLabel,
  onChange,
}: {
  label: string;
  hint?: string;
  items: string[];
  placeholder: string;
  addLabel: string;
  emptyLabel: string;
  onChange: (next: string[]) => void;
}) {
  const [draft, setDraft] = useState('');

  const handleAdd = () => {
    const clean = draft.trim();
    if (!clean) return;
    if (!items.includes(clean)) {
      onChange([...items, clean]);
    }
    setDraft('');
  };

  return (
    <div className="flex flex-col gap-rel-related py-inset-xs">
      <div className="flex flex-col gap-rel-tight">
        <span className="font-label text-label-md text-on-surface">{label}</span>
        {hint && <span className="font-body text-body-sm text-on-surface-variant">{hint}</span>}
      </div>

      {items.length === 0 ? (
        <span className="font-body text-body-sm text-on-surface-variant/80">{emptyLabel}</span>
      ) : (
        <div className="flex flex-wrap gap-rel-related">
          {items.map((item) => (
            <span
              key={item}
              className="inline-flex items-center gap-rel-tight rounded-md border border-hairline bg-surface-container-low px-inset-xs py-0 leading-5 font-code text-code-sm text-on-surface"
            >
              <span className="max-w-[240px] truncate">{item}</span>
              <IconButton
                icon="close"
                size={12}
                label={`Remove ${item}`}
                className="h-4 w-4"
                onClick={() => onChange(items.filter((x) => x !== item))}
              />
            </span>
          ))}
        </div>
      )}

      <div className="flex items-center gap-gutter-xs">
        <input
          type="text"
          aria-label={label}
          value={draft}
          placeholder={placeholder}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              handleAdd();
            }
          }}
          className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
        />
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={!draft.trim()}
          onClick={handleAdd}
        >
          {addLabel}
        </Button>
      </div>
    </div>
  );
}

/** Compact labeled numeric input row for TOML scalar settings. */
export function TomlNumberField({
  label,
  hint,
  value,
  placeholder,
  min,
  max,
  step = 1,
  onCommit,
}: {
  label: string;
  hint?: string;
  value: number | undefined;
  placeholder: string;
  min?: number;
  max?: number;
  step?: number;
  onCommit: (next: number) => void;
}) {
  return (
    <label className="flex items-center justify-between gap-rel-group py-inset-xs">
      <div className="flex min-w-0 flex-col gap-rel-tight">
        <span className="font-body text-body-md text-on-surface">{label}</span>
        {hint && <span className="font-body text-body-sm text-on-surface-variant">{hint}</span>}
      </div>
      <input
        type="number"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={value === undefined ? '' : String(value)}
        placeholder={placeholder}
        onChange={(e) => {
          const raw = e.target.value.trim();
          if (!raw) return;
          const n = Number(raw);
          if (Number.isFinite(n)) onCommit(n);
        }}
        className="w-28 shrink-0 rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 text-right font-code text-code-sm text-on-surface tabular-nums focus:border-primary focus:outline-none"
      />
    </label>
  );
}
