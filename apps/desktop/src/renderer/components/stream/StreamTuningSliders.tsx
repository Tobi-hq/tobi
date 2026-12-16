/**
 * Effect-specific slider controls for the dev-only `StreamTuningPanel`.
 */
import { memo } from 'react';
import {
  DEFAULT_STREAM_SETTINGS,
  updateStreamMotion,
  type StreamEffect,
  type StreamMotionSettings,
} from './streamMotionConfig';

// ---------------------------------------------------------------------------
// Slider Primitive
// ---------------------------------------------------------------------------

function SliderRow({
  label,
  value,
  defaultValue,
  min,
  max,
  step = 1,
  unitSuffix = '',
  onChange,
}: {
  label: string;
  value: number;
  defaultValue: number;
  min: number;
  max: number;
  step?: number;
  unitSuffix?: string;
  onChange: (next: number) => void;
}) {
  const defaultPct = ((defaultValue - min) / Math.max(1e-6, max - min)) * 100;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span className="font-label text-on-surface-variant">{label}</span>
        <span className="font-code text-on-surface tabular-nums">
          {value}
          {unitSuffix}
        </span>
      </div>
      <div className="relative flex items-center">
        <span
          title={`Default: ${defaultValue}${unitSuffix}`}
          style={{ left: `calc(${defaultPct.toFixed(1)}% - 1px)` }}
          className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-outline"
        />
        <input
          type="range"
          min={min}
          max={max}
          step={step}
          value={value}
          onChange={(e) => onChange(Number(e.target.value))}
          className="w-full accent-primary cursor-pointer"
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the speed slider and active-effect parameter sliders for `StreamTuningPanel`. */
export const StreamTuningSliders = memo(function StreamTuningSliders({
  activeEffect,
  settings: s,
}: {
  activeEffect: StreamEffect;
  settings: StreamMotionSettings;
}) {
  return (
    <>
      <SliderRow
        label="Speed"
        value={s.speed}
        defaultValue={DEFAULT_STREAM_SETTINGS.speed}
        min={20}
        max={300}
        step={5}
        unitSuffix=" ch/s"
        onChange={(v) =>
          updateStreamMotion(
            (prev) => ({ ...prev, settings: { ...prev.settings, speed: v } }),
            true,
          )
        }
      />

      {activeEffect === 'soft-edge' && (
        <>
          <SliderRow
            label="Edge"
            value={s.softEdge.edge}
            defaultValue={DEFAULT_STREAM_SETTINGS.softEdge.edge}
            min={2}
            max={40}
            unitSuffix=" ch"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, softEdge: { ...s.softEdge, edge: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Tint"
            value={s.softEdge.tint}
            defaultValue={DEFAULT_STREAM_SETTINGS.softEdge.tint}
            min={0}
            max={100}
            unitSuffix="%"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, softEdge: { ...s.softEdge, tint: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Colours"
            value={s.softEdge.hueSpread}
            defaultValue={DEFAULT_STREAM_SETTINGS.softEdge.hueSpread}
            min={0}
            max={240}
            step={5}
            unitSuffix="°"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, softEdge: { ...s.softEdge, hueSpread: v } },
                }),
                true,
              )
            }
          />
        </>
      )}

      {activeEffect === 'decode' && (
        <>
          <SliderRow
            label="Tail"
            value={s.decode.tail}
            defaultValue={DEFAULT_STREAM_SETTINGS.decode.tail}
            min={2}
            max={30}
            unitSuffix=" ch"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, decode: { ...s.decode, tail: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Flicker"
            value={s.decode.flickerMs}
            defaultValue={DEFAULT_STREAM_SETTINGS.decode.flickerMs}
            min={20}
            max={200}
            step={5}
            unitSuffix="ms"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, decode: { ...s.decode, flickerMs: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Strength"
            value={s.decode.strength}
            defaultValue={DEFAULT_STREAM_SETTINGS.decode.strength}
            min={10}
            max={100}
            step={5}
            unitSuffix="%"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, decode: { ...s.decode, strength: v } },
                }),
                true,
              )
            }
          />
        </>
      )}

      {activeEffect === 'pixel-trail' && (
        <>
          <SliderRow
            label="Width"
            value={s.pixelTrail.width}
            defaultValue={DEFAULT_STREAM_SETTINGS.pixelTrail.width}
            min={1}
            max={12}
            unitSuffix=" ch"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, pixelTrail: { ...s.pixelTrail, width: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Pixel"
            value={s.pixelTrail.pixelPx}
            defaultValue={DEFAULT_STREAM_SETTINGS.pixelTrail.pixelPx}
            min={1}
            max={5}
            step={0.5}
            unitSuffix="px"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, pixelTrail: { ...s.pixelTrail, pixelPx: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Tone"
            value={s.pixelTrail.tone}
            defaultValue={DEFAULT_STREAM_SETTINGS.pixelTrail.tone}
            min={10}
            max={100}
            step={5}
            unitSuffix="%"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, pixelTrail: { ...s.pixelTrail, tone: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Particles"
            value={s.pixelTrail.particles}
            defaultValue={DEFAULT_STREAM_SETTINGS.pixelTrail.particles}
            min={0}
            max={8}
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, pixelTrail: { ...s.pixelTrail, particles: v } },
                }),
                true,
              )
            }
          />
        </>
      )}

      {activeEffect === 'blur-in' && (
        <>
          <SliderRow
            label="Duration"
            value={s.blurIn.durationMs}
            defaultValue={DEFAULT_STREAM_SETTINGS.blurIn.durationMs}
            min={100}
            max={1200}
            step={25}
            unitSuffix="ms"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, blurIn: { ...s.blurIn, durationMs: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Blur"
            value={s.blurIn.blurPx}
            defaultValue={DEFAULT_STREAM_SETTINGS.blurIn.blurPx}
            min={0}
            max={8}
            step={0.25}
            unitSuffix="px"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, blurIn: { ...s.blurIn, blurPx: v } },
                }),
                true,
              )
            }
          />
        </>
      )}

      {activeEffect === 'rise' && (
        <>
          <SliderRow
            label="Duration"
            value={s.rise.durationMs}
            defaultValue={DEFAULT_STREAM_SETTINGS.rise.durationMs}
            min={100}
            max={1200}
            step={25}
            unitSuffix="ms"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, rise: { ...s.rise, durationMs: v } },
                }),
                true,
              )
            }
          />
          <SliderRow
            label="Distance"
            value={s.rise.distancePx}
            defaultValue={DEFAULT_STREAM_SETTINGS.rise.distancePx}
            min={0}
            max={10}
            step={0.5}
            unitSuffix="px"
            onChange={(v) =>
              updateStreamMotion(
                (prev) => ({
                  ...prev,
                  settings: { ...prev.settings, rise: { ...s.rise, distancePx: v } },
                }),
                true,
              )
            }
          />
        </>
      )}
    </>
  );
});
