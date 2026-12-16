/**
 * useLiveTps — live streaming + authoritative backend output throughput (tok/s).
 *
 * While a turn is actively streaming assistant deltas, estimates live tokens/s
 * with a zero-allocation CJK-aware loop and EMA smoothing (throttled ~250ms).
 * Once telemetry lands, switches cleanly to the backend's exact `output_tps` & `ttft_ms`.
 */
import { useEffect, useRef, useState } from 'react';
import type { Telemetry } from '../../../rpc/protocol';
import type { StreamRow } from '../../state/stream';

export interface LiveTpsInfo {
  tps: number | null;
  live: boolean;
  ttftMs: number | null;
  outputTokens: number | null;
}

/** Structural interface matching `StreamStore` without creating a hard import cycle. */
export interface LiveTpsStreamSource {
  getSnapshot: () => { rows: StreamRow[] };
  subscribe: (listener: () => void) => () => void;
}

function isCjkCode(code: number): boolean {
  return (
    (code >= 0x3040 && code <= 0x30ff) ||
    (code >= 0x3400 && code <= 0x4dbf) ||
    (code >= 0x4e00 && code <= 0x9fff) ||
    (code >= 0xf900 && code <= 0xfaff) ||
    (code >= 0xac00 && code <= 0xd7af)
  );
}

function estimateTokens(text: string): number {
  const len = text.length;
  if (len === 0) return 0;
  let cjkCount = 0;
  for (let i = 0; i < len; i++) {
    if (isCjkCode(text.charCodeAt(i))) cjkCount++;
  }
  const otherCount = len - cjkCount;
  return cjkCount * 0.65 + otherCount * 0.25;
}

/** Format tokens-per-second for compact badge display. */
export function formatTps(tps: number): string {
  if (!Number.isFinite(tps) || tps <= 0) return '0';
  if (tps >= 100) return String(Math.round(tps));
  return tps.toFixed(1);
}

/** Format time-to-first-token milliseconds into `ms` or `s`. */
export function formatTtft(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '0ms';
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${Math.round(ms)}ms`;
}

function findActiveDeltaInfo(rows: StreamRow[]): { itemId: string | null; text: string } {
  for (let i = rows.length - 1; i >= 0; i--) {
    const r = rows[i];
    if (r.type === 'assistant' && r.item.status === 'delta') {
      const reasoning = r.item.reasoning ?? '';
      const text = r.item.text ?? '';
      return {
        itemId: r.item.item_id,
        text: reasoning ? `${reasoning}${text}` : text,
      };
    }
  }
  return { itemId: null, text: '' };
}

function resolveTpsOutput(
  running: boolean,
  liveSample: { tps: number; tokens: number } | null,
  telemetry: Telemetry | null | undefined,
  fallbackTps: number | null,
): LiveTpsInfo {
  if (running && liveSample !== null) {
    return {
      tps: liveSample.tps,
      live: true,
      ttftMs: null,
      outputTokens: liveSample.tokens,
    };
  }

  const backendTps =
    typeof telemetry?.output_tps === 'number' &&
    Number.isFinite(telemetry.output_tps) &&
    telemetry.output_tps > 0
      ? telemetry.output_tps
      : null;

  if (backendTps !== null) {
    return {
      tps: backendTps,
      live: false,
      ttftMs:
        typeof telemetry?.ttft_ms === 'number' && Number.isFinite(telemetry.ttft_ms)
          ? telemetry.ttft_ms
          : null,
      outputTokens:
        typeof telemetry?.output_tokens === 'number' && Number.isFinite(telemetry.output_tokens)
          ? telemetry.output_tokens
          : null,
    };
  }

  if (fallbackTps !== null) {
    return {
      tps: Math.round(fallbackTps * 10) / 10,
      live: false,
      ttftMs: null,
      outputTokens:
        typeof telemetry?.output_tokens === 'number' && Number.isFinite(telemetry.output_tokens)
          ? telemetry.output_tokens
          : null,
    };
  }

  return {
    tps: null,
    live: false,
    ttftMs: null,
    outputTokens: null,
  };
}

interface TpsTracker {
  threadId: string;
  itemId: string | null;
  startAt: number;
  baseTokens: number;
  lastSampleAt: number;
  smoothedTps: number | null;
  lastLiveTps: number | null;
}

function createTracker(threadId: string): TpsTracker {
  return {
    threadId,
    itemId: null,
    startAt: 0,
    baseTokens: 0,
    lastSampleAt: 0,
    smoothedTps: null,
    lastLiveTps: null,
  };
}

function sampleTracker(
  tr: TpsTracker,
  activeItemId: string | null,
  activeContent: string,
  setLiveSample: (next: { tps: number; tokens: number } | null) => void,
): void {
  if (!activeItemId || !activeContent) return;
  const now = performance.now();
  const estTokens = estimateTokens(activeContent);

  if (tr.itemId !== activeItemId) {
    tr.itemId = activeItemId;
    tr.startAt = now;
    tr.baseTokens = estTokens;
    tr.lastSampleAt = now;
    tr.smoothedTps = null;
    return;
  }

  const elapsedS = (now - tr.startAt) / 1000;
  const deltaTokens = Math.max(0, estTokens - tr.baseTokens);
  if (elapsedS < 0.25 || deltaTokens < 2) return;
  if (now - tr.lastSampleAt < 250) return;

  const instantTps = deltaTokens / elapsedS;
  const smoothed =
    tr.smoothedTps === null ? instantTps : tr.smoothedTps * 0.45 + instantTps * 0.55;
  tr.smoothedTps = smoothed;
  tr.lastSampleAt = now;
  tr.lastLiveTps = smoothed;
  setLiveSample({ tps: Math.round(smoothed * 10) / 10, tokens: Math.round(estTokens) });
}

/** Track live streaming and settled output throughput from a `rows` array. */
export function useLiveTps(
  rows: StreamRow[],
  running: boolean,
  telemetry: Telemetry | null | undefined,
  threadId: string,
): LiveTpsInfo {
  const [liveSample, setLiveSample] = useState<{ tps: number; tokens: number } | null>(null);
  const trackerRef = useRef<TpsTracker>(createTracker(threadId));

  useEffect(() => {
    trackerRef.current = createTracker(threadId);
    setLiveSample(null);
  }, [threadId]);

  const active = running ? findActiveDeltaInfo(rows) : { itemId: null, text: '' };

  useEffect(() => {
    const tr = trackerRef.current;
    if (tr.threadId !== threadId) return;

    if (!running) {
      if (tr.itemId !== null) {
        tr.itemId = null;
        tr.startAt = 0;
        tr.baseTokens = 0;
        tr.lastSampleAt = 0;
        tr.smoothedTps = null;
      }
      setLiveSample(null);
      return;
    }

    sampleTracker(tr, active.itemId, active.text, setLiveSample);
  }, [active.itemId, active.text, running, threadId]);

  return resolveTpsOutput(running, liveSample, telemetry, trackerRef.current.lastLiveTps);
}

/** Subscribe to a `StreamStore` directly for live TPS updates without parent re-renders. */
export function useLiveTpsFromSource(
  streamStore: LiveTpsStreamSource | null | undefined,
  running: boolean,
  telemetry: Telemetry | null | undefined,
  threadId: string,
): LiveTpsInfo {
  const [liveSample, setLiveSample] = useState<{ tps: number; tokens: number } | null>(null);
  const trackerRef = useRef<TpsTracker>(createTracker(threadId));

  useEffect(() => {
    trackerRef.current = createTracker(threadId);
    setLiveSample(null);
  }, [threadId]);

  useEffect(() => {
    const tr = trackerRef.current;
    if (!running) {
      if (tr.itemId !== null) {
        tr.itemId = null;
        tr.startAt = 0;
        tr.baseTokens = 0;
        tr.lastSampleAt = 0;
        tr.smoothedTps = null;
      }
      setLiveSample(null);
      return undefined;
    }
    if (!streamStore) return undefined;

    const evaluate = () => {
      if (trackerRef.current.threadId !== threadId) return;
      const snap = streamStore.getSnapshot();
      const active = findActiveDeltaInfo(snap.rows);
      sampleTracker(trackerRef.current, active.itemId, active.text, setLiveSample);
    };

    evaluate();
    return streamStore.subscribe(evaluate);
  }, [running, streamStore, threadId]);

  return resolveTpsOutput(running, liveSample, telemetry, trackerRef.current.lastLiveTps);
}
