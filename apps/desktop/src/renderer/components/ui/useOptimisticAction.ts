/**
 * useOptimisticAction — coordinates optimistic mutations with immediate local
 * apply, status feedback (`saving` -> `saved`), rollback, and retry support.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

export type OptimisticPhase = 'idle' | 'saving' | 'saved' | 'error';

export interface OptimisticRunOptions {
  apply: () => void;
  commit: () => Promise<void>;
  rollback: () => void;
  formatError?: (err: unknown) => string;
}

/**
 * Coordinates an optimistic UI change: applies immediately, quietly shows
 * `saving` -> `saved` (fading after 1.6s), and on failure rolls back,
 * shakes for 360ms, keeps a concise reason, and exposes `retry()`.
 */
export function useOptimisticAction() {
  const [status, setStatus] = useState<OptimisticPhase>('idle');
  const [error, setError] = useState<string | null>(null);
  const [shaking, setShaking] = useState(false);

  const savedTimerRef = useRef<number | null>(null);
  const shakeTimerRef = useRef<number | null>(null);
  const lastOptsRef = useRef<OptimisticRunOptions | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (savedTimerRef.current !== null) window.clearTimeout(savedTimerRef.current);
      if (shakeTimerRef.current !== null) window.clearTimeout(shakeTimerRef.current);
    };
  }, []);

  const clearTimers = useCallback(() => {
    if (savedTimerRef.current !== null) {
      window.clearTimeout(savedTimerRef.current);
      savedTimerRef.current = null;
    }
    if (shakeTimerRef.current !== null) {
      window.clearTimeout(shakeTimerRef.current);
      shakeTimerRef.current = null;
    }
  }, []);

  const run = useCallback(
    async (opts: OptimisticRunOptions): Promise<boolean> => {
      lastOptsRef.current = opts;
      clearTimers();
      setError(null);
      setShaking(false);
      opts.apply();
      setStatus('saving');

      try {
        await opts.commit();
        if (!mountedRef.current) return true;
        setStatus('saved');
        savedTimerRef.current = window.setTimeout(() => {
          savedTimerRef.current = null;
          if (mountedRef.current) setStatus('idle');
        }, 1600);
        return true;
      } catch (err) {
        opts.rollback();
        if (!mountedRef.current) return false;
        const msg = opts.formatError
          ? opts.formatError(err)
          : err instanceof Error
            ? err.message
            : String(err);
        setError(msg || null);
        setStatus('error');
        setShaking(true);
        shakeTimerRef.current = window.setTimeout(() => {
          shakeTimerRef.current = null;
          if (mountedRef.current) setShaking(false);
        }, 380);
        return false;
      }
    },
    [clearTimers],
  );

  const retry = useCallback(async () => {
    const last = lastOptsRef.current;
    if (!last) return false;
    return run(last);
  }, [run]);

  const clearError = useCallback(() => {
    clearTimers();
    setError(null);
    setShaking(false);
    setStatus('idle');
  }, [clearTimers]);

  return { status, error, shaking, run, retry, clearError };
}
