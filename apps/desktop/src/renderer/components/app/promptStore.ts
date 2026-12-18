/**
 * External `PromptStore` isolating composer draft typing from root `App`
 * re-renders while keeping per-thread drafts isolated across thread switches
 * and preserved across secondary view switches (plugins, automations, settings).
 */
import type { Dispatch, SetStateAction } from 'react';

export interface PromptStore {
  get: () => string;
  set: Dispatch<SetStateAction<string>>;
  subscribe: (listener: () => void) => () => void;
  setScope: (scopeKey: string) => void;
  getScope: () => string;
  clearScope: (scopeKey: string) => void;
}

const DEFAULT_SCOPE = '__new__';

/** Create a lightweight observable store holding per-thread composer drafts. */
export function createPromptStore(initial = '', initialScope = DEFAULT_SCOPE): PromptStore {
  let activeScope = initialScope || DEFAULT_SCOPE;
  const drafts = new Map<string, string>();
  if (initial) drafts.set(activeScope, initial);
  const listeners = new Set<() => void>();

  const emit = () => {
    for (const fn of listeners) fn();
  };

  const get = () => drafts.get(activeScope) ?? '';

  const set: Dispatch<SetStateAction<string>> = (action) => {
    const prev = drafts.get(activeScope) ?? '';
    const next = typeof action === 'function' ? action(prev) : action;
    if (next === prev) return;
    if (next) {
      drafts.set(activeScope, next);
    } else {
      drafts.delete(activeScope);
    }
    emit();
  };

  const setScope = (scopeKey: string) => {
    const normalized = scopeKey || DEFAULT_SCOPE;
    if (normalized === activeScope) return;
    const prevVal = drafts.get(activeScope) ?? '';
    activeScope = normalized;
    const nextVal = drafts.get(activeScope) ?? '';
    if (nextVal !== prevVal) emit();
  };

  const getScope = () => activeScope;

  const clearScope = (scopeKey: string) => {
    const normalized = scopeKey || DEFAULT_SCOPE;
    const had = drafts.has(normalized);
    drafts.delete(normalized);
    if (had && normalized === activeScope) emit();
  };

  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  };

  return { get, set, subscribe, setScope, getScope, clearScope };
}
