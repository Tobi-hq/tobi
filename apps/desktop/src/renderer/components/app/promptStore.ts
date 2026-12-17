/**
 * External `PromptStore` isolating composer draft typing from root `App`
 * re-renders while letting submit/command actions read the current draft synchronously.
 */
import type { Dispatch, SetStateAction } from 'react';

export interface PromptStore {
  get: () => string;
  set: Dispatch<SetStateAction<string>>;
  subscribe: (listener: () => void) => () => void;
}

/** Create a lightweight observable store holding the active composer prompt string. */
export function createPromptStore(initial = ''): PromptStore {
  let value = initial;
  const listeners = new Set<() => void>();
  const get = () => value;
  const set: Dispatch<SetStateAction<string>> = (action) => {
    const next = typeof action === 'function' ? action(value) : action;
    if (next === value) return;
    value = next;
    for (const fn of listeners) fn();
  };
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  };
  return { get, set, subscribe };
}
