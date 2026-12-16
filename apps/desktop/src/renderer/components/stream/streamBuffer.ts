/**
 * Adaptive stream pacing & Unicode unit segmentation for live streaming text.
 *
 * Settled historical messages (`!streaming && settled`) take an O(1) fast-path:
 * they skip `segmentUnits` completely, skip `Map` allocation, and register zero
 * animation-frame subscribers.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import type { StreamEffect, StreamMotionSettings, StreamUnit } from './streamMotionConfig';
import { subscribeFrame } from './streamScheduler';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export interface TextUnit {
  text: string;
  start: number;
  end: number;
}

export interface PacedStreamResult {
  visibleText: string;
  units: TextUnit[];
  settled: boolean;
  birthTimes: Map<number, number>;
  frontRef: React.MutableRefObject<number>;
}

const CJK_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;
const CLOSING_PUNCT_RE = /^[.,;:!?，。；：！？、》」』】）)\]}'"”’…—]+/;
const PHRASE_END_RE = /[.,;:!?，。；：！？]/;

const EMPTY_UNITS: TextUnit[] = [];
const EMPTY_BIRTH_TIMES = new Map<number, number>();

// ---------------------------------------------------------------------------
// Segmentation & Effect Timing Helpers
// ---------------------------------------------------------------------------

/**
 * Segments text into whole reveal units without splitting multi-codepoint glyphs.
 * - `letter`: single Unicode codepoints.
 * - `word`: Latin words including trailing whitespace; CJK characters one-by-one
 *   with any trailing closing punctuation kept attached.
 * - `phrase`: units grouped through phrase punctuation; incomplete trailing phrases
 *   are held back while `!isComplete`.
 */
export function segmentUnits(text: string, unit: StreamUnit, isComplete: boolean): TextUnit[] {
  if (!text) return EMPTY_UNITS;
  if (unit === 'letter') {
    const out: TextUnit[] = [];
    let i = 0;
    for (const ch of text) {
      const start = i;
      i += ch.length;
      out.push({ text: ch, start, end: i });
    }
    return out;
  }

  const words: TextUnit[] = [];
  let i = 0;
  while (i < text.length) {
    const start = i;
    const cp = text.codePointAt(i)!;
    const ch = text.slice(i, i + (cp > 0xffff ? 2 : 1));
    if (CJK_CHAR_RE.test(ch)) {
      i += ch.length;
      const tailMatch = CLOSING_PUNCT_RE.exec(text.slice(i));
      if (tailMatch) i += tailMatch[0].length;
      while (i < text.length && (text[i] === ' ' || text[i] === '\t')) i += 1;
      words.push({ text: text.slice(start, i), start, end: i });
      continue;
    }

    if (text[i] === '\n') {
      while (i < text.length && text[i] === '\n') i += 1;
      words.push({ text: text.slice(start, i), start, end: i });
      continue;
    }

    if (/\s/.test(text[i])) {
      while (i < text.length && (text[i] === ' ' || text[i] === '\t')) i += 1;
      words.push({ text: text.slice(start, i), start, end: i });
      continue;
    }

    while (i < text.length && !/\s/.test(text[i])) {
      const ncp = text.codePointAt(i)!;
      const nextCh = text.slice(i, i + (ncp > 0xffff ? 2 : 1));
      if (CJK_CHAR_RE.test(nextCh) && i > start) break;
      i += nextCh.length;
    }
    while (i < text.length && (text[i] === ' ' || text[i] === '\t')) i += 1;
    words.push({ text: text.slice(start, i), start, end: i });
  }

  if (unit === 'word') return words;

  const phrases: TextUnit[] = [];
  let pStart = 0;
  let hasContent = false;
  for (let wi = 0; wi < words.length; wi += 1) {
    const w = words[wi];
    if (!hasContent) pStart = w.start;
    hasContent = true;
    const trimmed = w.text.trimEnd();
    const endedByNewline = w.text.includes('\n\n') || (w.text.endsWith('\n') && trimmed.length > 0);
    const lastCore = trimmed.replace(/[》」』】）)\]}'"”’…—]+$/, '');
    const endedByPunct = lastCore.length > 0 && PHRASE_END_RE.test(lastCore[lastCore.length - 1]);
    if (endedByPunct || endedByNewline) {
      phrases.push({ text: text.slice(pStart, w.end), start: pStart, end: w.end });
      hasContent = false;
    }
  }
  if (hasContent && isComplete) {
    phrases.push({ text: text.slice(pStart, text.length), start: pStart, end: text.length });
  }
  return phrases;
}

function effectTailChars(effect: StreamEffect, settings: StreamMotionSettings): number {
  switch (effect) {
    case 'soft-edge':
      return Math.ceil(2.4 * settings.softEdge.edge);
    case 'decode':
      return settings.decode.tail;
    case 'pixel-trail':
      return settings.pixelTrail.width + Math.ceil(settings.pixelTrail.width / 2);
    case 'blur-in':
    case 'rise':
      return 0;
  }
}

function effectDurationMs(effect: StreamEffect, settings: StreamMotionSettings): number {
  switch (effect) {
    case 'blur-in':
      return settings.blurIn.durationMs;
    case 'rise':
      return settings.rise.durationMs;
    case 'pixel-trail':
      return settings.pixelTrail.particles > 0 ? 240 : 0;
    case 'soft-edge':
    case 'decode':
      return 0;
  }
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/**
 * Buffers incoming `fullText` chunks and reveals whole units at an adaptive
 * smoothed rate (~0.4s behind bursts, draining within ~0.3s at end).
 * Static messages mounted with `streaming === false` take an O(1) settled
 * fast-path with zero segmentation, timers, or frame subscriptions.
 */
export function usePacedStream(
  fullText: string,
  streaming: boolean,
  effect: StreamEffect,
  unit: StreamUnit,
  settings: StreamMotionSettings,
  replayNonce = 0,
  reducedMotion = false,
  extraTailChars = 0,
): PacedStreamResult {
  const initialSettled = !streaming;
  const [settled, setSettled] = useState<boolean>(initialSettled);

  const needsSegmentation = streaming || !settled || replayNonce !== 0;
  const allUnits = useMemo(
    () => (needsSegmentation ? segmentUnits(fullText, unit, !streaming) : EMPTY_UNITS),
    [needsSegmentation, fullText, unit, streaming],
  );

  const [revealedCount, setRevealedCount] = useState<number>(() =>
    initialSettled ? allUnits.length : 0,
  );

  const fullTextRef = useRef(fullText);
  fullTextRef.current = fullText;
  const streamingRef = useRef(streaming);
  streamingRef.current = streaming;
  const allUnitsRef = useRef(allUnits);
  allUnitsRef.current = allUnits;
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const effectRef = useRef(effect);
  effectRef.current = effect;
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const extraTailRef = useRef(extraTailChars);
  extraTailRef.current = extraTailChars;

  const cursorRef = useRef<number>(initialSettled ? fullText.length : 0);
  const rateRef = useRef<number>(0);
  const frontRef = useRef<number>(initialSettled ? fullText.length : 0);
  const revealedCountRef = useRef<number>(initialSettled ? allUnits.length : 0);
  const birthTimesRef = useRef<Map<number, number> | null>(null);
  const drainRateRef = useRef<number>(0);
  const isReplayingRef = useRef<boolean>(false);
  const wasEverStreamingRef = useRef<boolean>(streaming);
  const lastReplayNonceRef = useRef<number>(replayNonce);

  if (streaming) {
    wasEverStreamingRef.current = true;
    isReplayingRef.current = false;
  }

  useEffect(() => {
    if (replayNonce === lastReplayNonceRef.current) return;
    lastReplayNonceRef.current = replayNonce;
    wasEverStreamingRef.current = true;
    isReplayingRef.current = true;
    cursorRef.current = 0;
    rateRef.current = 0;
    frontRef.current = 0;
    drainRateRef.current = 0;
    revealedCountRef.current = 0;
    birthTimesRef.current?.clear();
    setRevealedCount(0);
    setSettled(false);
  }, [replayNonce]);

  useEffect(() => {
    if (settled) {
      if (revealedCountRef.current !== allUnits.length) {
        revealedCountRef.current = allUnits.length;
        setRevealedCount(allUnits.length);
      }
      return;
    }
    let targetCount = 0;
    for (let k = 0; k < allUnits.length; k += 1) {
      if (allUnits[k].end <= cursorRef.current) targetCount += 1;
      else break;
    }
    revealedCountRef.current = targetCount;
    setRevealedCount(targetCount);
  }, [allUnits, settled]);

  useEffect(() => {
    if (settled && (streaming || (wasEverStreamingRef.current && cursorRef.current < fullText.length))) {
      setSettled(false);
    }
  }, [fullText, streaming, settled]);

  useEffect(() => {
    if (settled) return undefined;
    if (!birthTimesRef.current) birthTimesRef.current = new Map();

    return subscribeFrame((nowMs, dtSec) => {
      const units = allUnitsRef.current;
      const text = fullTextRef.current;
      const isLive = streamingRef.current;
      const cfg = settingsRef.current;
      const eff = effectRef.current;
      const reduced = reducedRef.current;
      const birthTimes = birthTimesRef.current!;

      const availableLen = units.length > 0 ? units[units.length - 1].end : text.length;
      const backlog = Math.max(0, availableLen - cursorRef.current);

      if (isLive) {
        drainRateRef.current = 0;
        isReplayingRef.current = false;
        if (backlog > 0) {
          const target = Math.max(0.4 * cfg.speed, backlog / 0.4);
          rateRef.current += (target - rateRef.current) * Math.min(1, dtSec * 5);
          cursorRef.current = Math.min(availableLen, cursorRef.current + rateRef.current * dtSec);
        }
      } else if (isReplayingRef.current && backlog > 0) {
        rateRef.current = cfg.speed;
        cursorRef.current = Math.min(availableLen, cursorRef.current + cfg.speed * dtSec);
        if (cursorRef.current >= availableLen - 1e-6) {
          isReplayingRef.current = false;
        }
      } else if (backlog > 0) {
        if (drainRateRef.current === 0) {
          drainRateRef.current = Math.max(rateRef.current, backlog / 0.28, 0.4 * cfg.speed);
        }
        rateRef.current = drainRateRef.current;
        cursorRef.current = Math.min(availableLen, cursorRef.current + rateRef.current * dtSec);
      }

      let nextCount = revealedCountRef.current;
      while (nextCount < units.length && units[nextCount].end <= cursorRef.current + 1e-6) {
        const u = units[nextCount];
        if (!birthTimes.has(u.start)) {
          birthTimes.set(u.start, nowMs);
        }
        nextCount += 1;
      }

      const visibleEnd = nextCount > 0 ? units[nextCount - 1].end : 0;
      const tailNeeded = reduced ? 0 : Math.max(effectTailChars(eff, cfg), extraTailRef.current);
      const maxFront = text.length + tailNeeded;

      if (visibleEnd > frontRef.current) {
        frontRef.current = visibleEnd;
      } else if (!isLive && backlog <= 1e-3 && frontRef.current < maxFront) {
        const tailRate = Math.max(cfg.speed * 0.65, rateRef.current, tailNeeded / 0.25);
        frontRef.current = Math.min(maxFront, frontRef.current + tailRate * dtSec);
      }

      if (nextCount !== revealedCountRef.current) {
        revealedCountRef.current = nextCount;
        setRevealedCount(nextCount);
      }

      if (!isLive && nextCount >= units.length && frontRef.current >= maxFront) {
        const dur = reduced ? (nextCount > 0 ? 150 : 0) : effectDurationMs(eff, cfg);
        const lastBirth =
          nextCount > 0 ? (birthTimes.get(units[nextCount - 1].start) ?? 0) : 0;
        if (dur === 0 || nowMs - lastBirth >= dur + 16) {
          setSettled(true);
        }
      }
    });
  }, [settled]);

  const visibleUnits = useMemo(
    () => (settled ? allUnits : allUnits.slice(0, revealedCount)),
    [allUnits, revealedCount, settled],
  );

  const visibleText = useMemo(() => {
    if (settled) return fullText;
    if (revealedCount <= 0) return '';
    const end = allUnits[Math.min(revealedCount, allUnits.length) - 1]?.end ?? 0;
    return fullText.slice(0, end);
  }, [allUnits, fullText, revealedCount, settled]);

  const birthTimes = birthTimesRef.current ?? EMPTY_BIRTH_TIMES;

  return useMemo(
    () => ({
      visibleText,
      units: visibleUnits,
      settled,
      birthTimes,
      frontRef,
    }),
    [visibleText, visibleUnits, settled, birthTimes],
  );
}
