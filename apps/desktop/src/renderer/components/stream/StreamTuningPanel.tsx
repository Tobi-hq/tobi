/**
 * Dev-only floating Stream FX tuning overlay (§7).
 *
 * Allows live adjustment of streaming text effects, reveal units, and timing
 * parameters, delegating effect-specific sliders to `StreamTuningSliders`.
 */
import { useState } from 'react';
import { Icon, cx } from '../ui';
import { StreamTuningSliders } from './StreamTuningSliders';
import {
  resetStreamMotion,
  triggerStreamReplay,
  updateStreamMotion,
  useStreamMotionStore,
  type StreamEffect,
  type StreamUnit,
} from './streamMotionConfig';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const EFFECT_LABELS: Array<{ id: StreamEffect | 'auto'; label: string }> = [
  { id: 'auto', label: 'Auto' },
  { id: 'blur-in', label: 'Blur in' },
  { id: 'soft-edge', label: 'Soft edge' },
  { id: 'decode', label: 'Decode' },
  { id: 'pixel-trail', label: 'Pixel trail' },
  { id: 'rise', label: 'Rise' },
];

const UNIT_OPTIONS: Array<{ id: StreamUnit; label: string }> = [
  { id: 'letter', label: 'Letter' },
  { id: 'word', label: 'Word' },
  { id: 'phrase', label: 'Phrase' },
];

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Dev-only streaming tuning panel (stripped in production builds). */
export function StreamTuningPanel() {
  const [open, setOpen] = useState(false);
  const store = useStreamMotionStore();
  const s = store.settings;
  const activeEffect: StreamEffect = store.devOverrideEffect ?? 'blur-in';

  const currentUnit: StreamUnit =
    activeEffect === 'soft-edge'
      ? s.softEdge.unit
      : activeEffect === 'decode'
        ? s.decode.unit
        : activeEffect === 'pixel-trail'
          ? s.pixelTrail.unit
          : activeEffect === 'rise'
            ? s.rise.unit
            : s.blurIn.unit;

  const setUnitForEffect = (nextUnit: StreamUnit) => {
    updateStreamMotion((prev) => {
      const next = { ...prev, settings: { ...prev.settings } };
      if (activeEffect === 'soft-edge') next.settings.softEdge = { ...s.softEdge, unit: nextUnit };
      else if (activeEffect === 'decode') next.settings.decode = { ...s.decode, unit: nextUnit };
      else if (activeEffect === 'pixel-trail') next.settings.pixelTrail = { ...s.pixelTrail, unit: nextUnit };
      else if (activeEffect === 'rise') next.settings.rise = { ...s.rise, unit: nextUnit };
      else next.settings.blurIn = { ...s.blurIn, unit: nextUnit };
      return next;
    }, true);
  };

  if (!open) {
    return (
      <div className="fixed bottom-4 right-4 z-40 app-no-drag">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="inline-flex items-center gap-1 rounded-full border border-hairline bg-surface-container-lowest/95 px-2 py-1 font-label text-label-sm text-on-surface-variant shadow-popover backdrop-blur hover:bg-surface-container hover:text-on-surface"
        >
          <Icon name="tune" size={13} />
          <span>Stream FX</span>
        </button>
      </div>
    );
  }

  return (
    <div className="fixed bottom-4 right-4 z-40 w-80 rounded-xl border border-hairline bg-surface-container-lowest/95 p-2 shadow-popover backdrop-blur app-no-drag">
      <div className="flex items-center justify-between gap-2 pb-2 border-b border-hairline">
        <span className="font-label text-label-md text-on-surface">Stream FX (Dev)</span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={triggerStreamReplay}
            className="rounded px-2 py-0 font-label text-label-sm text-on-surface hover:bg-surface-container"
          >
            Replay
          </button>
          <button
            type="button"
            onClick={resetStreamMotion}
            className="rounded px-2 py-0 font-label text-label-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
          >
            Reset
          </button>
          <button
            type="button"
            onClick={() => setOpen(false)}
            aria-label="Close"
            className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="close" size={14} />
          </button>
        </div>
      </div>

      <div className="mt-2 flex flex-col gap-2">
        <div className="flex flex-wrap gap-1">
          {EFFECT_LABELS.map((opt) => {
            const selected =
              opt.id === 'auto'
                ? store.devOverrideEffect === null
                : store.devOverrideEffect === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() =>
                  updateStreamMotion(
                    (prev) => ({
                      ...prev,
                      devOverrideEffect: opt.id === 'auto' ? null : opt.id,
                    }),
                    true,
                  )
                }
                className={cx(
                  'rounded-md px-2 py-1 font-label text-[11px] transition-colors',
                  selected
                    ? 'bg-primary text-on-primary'
                    : 'border border-hairline bg-surface-container-low text-on-surface-variant hover:text-on-surface',
                )}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <div className="flex items-center justify-between gap-2">
          <span className="font-label text-[11px] text-on-surface-variant">Unit</span>
          <div className="inline-flex rounded-lg border border-hairline bg-surface-container-low p-1">
            {UNIT_OPTIONS.map((u) => (
              <button
                key={u.id}
                type="button"
                onClick={() => setUnitForEffect(u.id)}
                className={cx(
                  'rounded-md px-2 py-0 font-label text-[11px] transition-colors',
                  currentUnit === u.id
                    ? 'bg-surface-container-lowest text-on-surface shadow-sm'
                    : 'text-on-surface-variant hover:text-on-surface',
                )}
              >
                {u.label}
              </button>
            ))}
          </div>
        </div>

        <StreamTuningSliders activeEffect={activeEffect} settings={s} />
      </div>
    </div>
  );
}
