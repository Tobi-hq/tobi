/**
 * Transient composer-to-bubble flight store (`useSyncExternalStore`-compatible).
 *
 * Coordinates optimistic prompt keys and GPU-composited FLIP flight lifecycles
 * across view transitions (both existing threads and `NewConversationView` ->
 * `ThreadView`) without touching Node/Electron APIs.
 */
import type { TurnAttachment } from '../../../rpc/protocol';
import { prefersReducedMotion } from './motion';

export interface FlightRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export type FlightPhase = 'takeoff' | 'landing' | 'cancelling';

export interface MessageFlight {
  id: string;
  text: string;
  fromRect: FlightRect;
  targetRect: FlightRect | null;
  phase: FlightPhase;
  createdAt: number;
  onLanded?: () => void;
}

const MAX_ACTIVE_FLIGHTS = 3;
const TAKEOFF_EXPIRY_MS = 1800;
const CLAIM_MAX_AGE_MS = 1500;
const LANDING_FALLBACK_MS = 900;
const CANCEL_REMOVE_MS = 180;
const MAX_PREVIEW_CHARS = 260;

let keySeq = 0;
let flightSeq = 0;
let flights: MessageFlight[] = [];
let unclaimedFlightId: string | null = null;
const listeners = new Set<() => void>();
const expiryTimers = new Map<string, ReturnType<typeof setTimeout>>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function clearTimer(id: string): void {
  const timer = expiryTimers.get(id);
  if (timer !== undefined) {
    clearTimeout(timer);
    expiryTimers.delete(id);
  }
}

function setFlights(next: MessageFlight[]): void {
  flights = next;
  emit();
}

/** Generate a monotonically increasing client-side key for optimistic prompt rows. */
export function nextOptimisticClientKey(): string {
  keySeq += 1;
  return `opt-${keySeq}`;
}

/**
 * Format prompt text + attachments into a concise visual preview for the
 * floating ghost pill, converting inline `@[...]` tokens into readable forms.
 */
export function formatFlightPreview(text: string, attachments?: TurnAttachment[]): string {
  const cleaned = text
    .replace(/@\[Quote:\s*([^\]]+)\]/g, (_, label: string) => `“${label.trim()}”`)
    .replace(/@\[([^:\]]+):([^\]]+)\]/g, (_, _prefix: string, ref: string) => `@${ref.trim()}`)
    .replace(/@\[([^\]]+)\]/g, (_, ref: string) => `@${ref.trim()}`)
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  if (cleaned.length > 0) {
    return cleaned.length > MAX_PREVIEW_CHARS
      ? `${cleaned.slice(0, MAX_PREVIEW_CHARS - 1).trimEnd()}…`
      : cleaned;
  }

  if (attachments && attachments.length > 0) {
    const labels = attachments
      .slice(0, 3)
      .map((att) => `@${(att.label || att.ref).trim()}`)
      .filter((s) => s.length > 1);
    if (labels.length > 0) {
      const suffix = attachments.length > 3 ? ` +${attachments.length - 3}` : '';
      return `${labels.join(' ')}${suffix}`;
    }
  }

  return '';
}

/**
 * Launch a composer-to-bubble flight from `fromRect`. Returns the flight ID or
 * `null` when reduced motion is preferred or geometry/content is invalid.
 */
export function launchMessageFlight(opts: {
  text: string;
  attachments?: TurnAttachment[];
  fromRect: DOMRect | FlightRect | null;
}): string | null {
  if (typeof window === 'undefined' || prefersReducedMotion() || !opts.fromRect) {
    return null;
  }
  const { left, top, width, height } = opts.fromRect;
  if (width <= 0 && height <= 0) {
    return null;
  }
  const preview = formatFlightPreview(opts.text, opts.attachments);
  if (!preview) {
    return null;
  }

  flightSeq += 1;
  const id = `flight-${flightSeq}`;
  const flight: MessageFlight = {
    id,
    text: preview,
    fromRect: { left, top, width, height },
    targetRect: null,
    phase: 'takeoff',
    createdAt: Date.now(),
  };

  let next = [...flights, flight];
  while (next.length > MAX_ACTIVE_FLIGHTS) {
    const evicted = next.shift();
    if (evicted) {
      clearTimer(evicted.id);
      if (unclaimedFlightId === evicted.id) {
        unclaimedFlightId = null;
      }
      evicted.onLanded?.();
    }
  }

  unclaimedFlightId = id;
  setFlights(next);

  expiryTimers.set(
    id,
    setTimeout(() => {
      cancelMessageFlight(id);
    }, TAKEOFF_EXPIRY_MS),
  );

  return id;
}

/** Claim the most recent pending flight (if still fresh) for the outgoing turn. */
export function claimPendingFlight(): string | null {
  const id = unclaimedFlightId;
  unclaimedFlightId = null;
  if (!id) return null;
  const found = flights.find((f) => f.id === id);
  if (!found || found.phase === 'cancelling') return null;
  if (Date.now() - found.createdAt > CLAIM_MAX_AGE_MS) {
    cancelMessageFlight(id);
    return null;
  }
  return id;
}

/** Cancel the currently unclaimed flight if navigation/folder pick was aborted. */
export function cancelPendingFlight(): void {
  const id = unclaimedFlightId;
  unclaimedFlightId = null;
  if (id) cancelMessageFlight(id);
}

/** Return true if a flight exists and has not started cancelling. */
export function isFlightActive(flightId?: string | null): boolean {
  if (!flightId) return false;
  const found = flights.find((f) => f.id === flightId);
  return Boolean(found && found.phase !== 'cancelling');
}

/** Transition a takeoff flight to its settled `PromptBubble` `targetRect`. */
export function landMessageFlight(
  flightId: string,
  targetRect: FlightRect,
  onLanded: () => void,
): boolean {
  const idx = flights.findIndex((f) => f.id === flightId);
  if (idx < 0 || flights[idx].phase === 'cancelling') {
    onLanded();
    return false;
  }

  clearTimer(flightId);
  const next = flights.slice();
  next[idx] = {
    ...next[idx],
    targetRect,
    phase: 'landing',
    onLanded,
  };
  setFlights(next);

  expiryTimers.set(
    flightId,
    setTimeout(() => {
      const current = flights.find((f) => f.id === flightId);
      current?.onLanded?.();
      completeMessageFlight(flightId);
    }, LANDING_FALLBACK_MS),
  );

  return true;
}

/** Immediately remove a completed flight and clear its timers. */
export function completeMessageFlight(flightId: string): void {
  clearTimer(flightId);
  if (unclaimedFlightId === flightId) {
    unclaimedFlightId = null;
  }
  if (!flights.some((f) => f.id === flightId)) return;
  setFlights(flights.filter((f) => f.id !== flightId));
}

/** Transition an in-flight message to `'cancelling'` so it fades out gracefully. */
export function cancelMessageFlight(flightId?: string | null): void {
  if (!flightId) return;
  if (unclaimedFlightId === flightId) {
    unclaimedFlightId = null;
  }
  const idx = flights.findIndex((f) => f.id === flightId);
  if (idx < 0) return;

  const existing = flights[idx];
  if (existing.phase === 'cancelling') return;

  clearTimer(flightId);
  existing.onLanded?.();
  const next = flights.slice();
  next[idx] = { ...existing, phase: 'cancelling', onLanded: undefined };
  setFlights(next);

  expiryTimers.set(
    flightId,
    setTimeout(() => {
      completeMessageFlight(flightId);
    }, CANCEL_REMOVE_MS),
  );
}

/** Subscribe to active flight snapshot updates (`useSyncExternalStore`). */
export function subscribeFlights(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Current immutable snapshot of active message flights. */
export function getFlightsSnapshot(): readonly MessageFlight[] {
  return flights;
}
