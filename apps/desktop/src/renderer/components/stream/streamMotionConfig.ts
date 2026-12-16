/**
 * External store for per-surface streaming text animation configuration and
 * dev-mode replay triggers.
 */
import { useSyncExternalStore } from 'react';

// ---------------------------------------------------------------------------
// Types & Defaults
// ---------------------------------------------------------------------------

export type StreamEffect = 'soft-edge' | 'decode' | 'pixel-trail' | 'blur-in' | 'rise';
export type StreamUnit = 'letter' | 'word' | 'phrase';
export type StreamSurface = 'prose' | 'code' | 'reasoning' | 'tool';

export interface StreamMotionSettings {
  speed: number;
  softEdge: { edge: number; tint: number; hueSpread: number; unit: StreamUnit };
  decode: { tail: number; flickerMs: number; strength: number; unit: StreamUnit };
  pixelTrail: { width: number; pixelPx: number; tone: number; particles: number; unit: StreamUnit };
  blurIn: { durationMs: number; blurPx: number; unit: StreamUnit };
  rise: { durationMs: number; distancePx: number; unit: StreamUnit };
}

export interface StreamMotionStoreState {
  settings: StreamMotionSettings;
  /** Development-only global effect override when tuning in DevTools/panel. */
  devOverrideEffect: StreamEffect | null;
  replayNonce: number;
}

export const DEFAULT_STREAM_SETTINGS: StreamMotionSettings = {
  speed: 110,
  softEdge: { edge: 18, tint: 85, hueSpread: 140, unit: 'letter' },
  decode: { tail: 7, flickerMs: 55, strength: 55, unit: 'letter' },
  pixelTrail: { width: 8, pixelPx: 3, tone: 45, particles: 2, unit: 'letter' },
  blurIn: { durationMs: 400, blurPx: 1.5, unit: 'word' },
  rise: { durationMs: 500, distancePx: 2, unit: 'phrase' },
};

export const SURFACE_DEFAULT_EFFECT: Record<StreamSurface, StreamEffect> = {
  prose: 'blur-in',
  code: 'decode',
  reasoning: 'soft-edge',
  tool: 'pixel-trail',
};

// ---------------------------------------------------------------------------
// Store State & Subscriptions
// ---------------------------------------------------------------------------

function cloneSettings(s: StreamMotionSettings): StreamMotionSettings {
  return {
    speed: s.speed,
    softEdge: { ...s.softEdge },
    decode: { ...s.decode },
    pixelTrail: { ...s.pixelTrail },
    blurIn: { ...s.blurIn },
    rise: { ...s.rise },
  };
}

let state: StreamMotionStoreState = {
  settings: cloneSettings(DEFAULT_STREAM_SETTINGS),
  devOverrideEffect: null,
  replayNonce: 0,
};

const listeners = new Set<() => void>();

function emit(): void {
  for (const l of listeners) l();
}

/** Subscribes to stream motion config changes. */
export function subscribeStreamMotion(cb: () => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

/** Returns the current stream motion store snapshot. */
export function getStreamMotionSnapshot(): StreamMotionStoreState {
  return state;
}

/** React hook subscribing to `streamMotionConfig` store updates. */
export function useStreamMotionStore(): StreamMotionStoreState {
  return useSyncExternalStore(
    subscribeStreamMotion,
    getStreamMotionSnapshot,
    getStreamMotionSnapshot,
  );
}

/** Mutates stream motion config via an immutable updater and notifies subscribers. */
export function updateStreamMotion(
  updater: (prev: StreamMotionStoreState) => StreamMotionStoreState,
  replay = false,
): void {
  const next = updater(state);
  state = replay ? { ...next, replayNonce: next.replayNonce + 1 } : next;
  emit();
}

/** Increments `replayNonce` to replay animations on the active replay target. */
export function triggerStreamReplay(): void {
  state = { ...state, replayNonce: state.replayNonce + 1 };
  emit();
}

/** Restores default stream motion settings and triggers a replay. */
export function resetStreamMotion(): void {
  state = {
    settings: cloneSettings(DEFAULT_STREAM_SETTINGS),
    devOverrideEffect: state.devOverrideEffect,
    replayNonce: state.replayNonce + 1,
  };
  emit();
}

/** Returns the configured segmentation unit for a given stream effect. */
export function getEffectUnit(settings: StreamMotionSettings, effect: StreamEffect): StreamUnit {
  switch (effect) {
    case 'soft-edge':
      return settings.softEdge.unit;
    case 'decode':
      return settings.decode.unit;
    case 'pixel-trail':
      return settings.pixelTrail.unit;
    case 'blur-in':
      return settings.blurIn.unit;
    case 'rise':
      return settings.rise.unit;
  }
}

/** Resolves effective effect, reveal unit, and settings for a stream surface. */
export function resolveSurfaceConfig(
  surface: StreamSurface,
  store: StreamMotionStoreState,
): { effect: StreamEffect; unit: StreamUnit; settings: StreamMotionSettings } {
  const effect =
    import.meta.env.DEV && store.devOverrideEffect
      ? store.devOverrideEffect
      : SURFACE_DEFAULT_EFFECT[surface];
  let unit = getEffectUnit(store.settings, effect);
  if ((surface === 'code' || surface === 'tool') && unit === 'phrase') {
    unit = 'letter';
  }
  return { effect, unit, settings: store.settings };
}
