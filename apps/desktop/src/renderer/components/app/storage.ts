/**
 * Local-only renderer UI persistence helpers (`localStorage` keys, workspace
 * key normalization, and setting enum mappers).
 */
import type { Effort } from '../../../rpc/protocol';
import type { SecurityTier } from '../Composer';
import { folderName } from '../LeftRail';

export type Theme = 'system' | 'light' | 'dark';

export const CLIENT_ID = 'desktop-main-window';
export const REASONING_EFFORT_KEY = 'tobi.desktop.reasoningEffort.v1';
export const RECENT_WORKSPACES_KEY = 'tobi.desktop.recentWorkspaces';
export const HIDDEN_WORKSPACES_KEY = 'tobi.desktop.hiddenWorkspaces';
export const PINNED_THREADS_KEY = 'tobi.desktop.pinnedThreads';
export const PINNED_PROJECTS_KEY = 'tobi.desktop.pinnedProjects';
export const PINNED_PLUGIN_VIEWS_KEY = 'tobi.desktop.pinnedPluginViews.v1';
export const UNREAD_THREADS_KEY = 'tobi.desktop.unreadThreads';
export const ARCHIVED_THREADS_KEY = 'tobi.desktop.archivedThreads';
export const DELETED_THREADS_KEY = 'tobi.desktop.deletedThreads';
export const WORKSPACE_SANDBOX_KEY = 'tobi.desktop.workspaceSandbox.v1';
export const WORKSPACE_SANDBOX_TARGET_KEY = 'tobi.desktop.workspaceSandboxTarget.v1';
export const ONBOARDED_KEY = 'tobi.desktop.onboarded';

const MAX_RECENT_WORKSPACES = 12;

/** Normalize a workspace path key (case-folding Windows drive prefixes). */
export function normalizeWorkspaceKey(p: string): string {
  const trimmed = p.replace(/[\\/]+$/, '');
  return /^[A-Za-z]:/.test(trimmed) ? trimmed.toLowerCase() : trimmed;
}

/** Read a validated non-empty string array from `localStorage`. */
export function loadStringList(storageKey: string): string[] {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((x): x is string => typeof x === 'string' && x.trim().length > 0);
  } catch {
    return [];
  }
}

/** Write a string array to `localStorage`, ignoring storage quota errors. */
export function persistStringList(storageKey: string, items: string[]): void {
  try {
    window.localStorage.setItem(storageKey, JSON.stringify(items));
  } catch {
    /* ignore storage errors */
  }
}

/** Read a string-to-string map from `localStorage`. */
export function loadStringRecord(storageKey: string): Record<string, string> {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof k === 'string' && typeof v === 'string' && k.trim() && v.trim()) {
        out[k] = v;
      }
    }
    return out;
  } catch {
    return {};
  }
}

/** Write a string-to-string map to `localStorage`, ignoring quota errors. */
export function persistStringRecord(storageKey: string, map: Record<string, string>): void {
  try {
    window.localStorage.setItem(storageKey, JSON.stringify(map));
  } catch {
    /* ignore storage errors */
  }
}

/** Load bounded recent workspace paths from `localStorage`. */
export function loadRecentWorkspaces(): string[] {
  return loadStringList(RECENT_WORKSPACES_KEY).slice(0, MAX_RECENT_WORKSPACES);
}

/** Load hidden workspace keys from `localStorage`. */
export function loadHiddenWorkspaces(): string[] {
  return loadStringList(HIDDEN_WORKSPACES_KEY);
}

/** Persist hidden workspace keys to `localStorage`. */
export function persistHiddenWorkspaces(keys: string[]): void {
  persistStringList(HIDDEN_WORKSPACES_KEY, keys);
}

/**
 * Load explicitly pinned left-rail plugin view keys (`"<plugin_id>:<view_id>"`).
 * Returns `null` when the user has not customized pins yet (defaulting to auto-pinning
 * the first 2 views).
 */
export function loadPinnedPluginViews(): string[] | null {
  try {
    const raw = window.localStorage.getItem(PINNED_PLUGIN_VIEWS_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return null;
    return parsed.filter((x): x is string => typeof x === 'string' && x.trim().length > 0);
  } catch {
    return null;
  }
}

/** Persist pinned left-rail plugin view keys to `localStorage`. */
export function persistPinnedPluginViews(keys: string[]): void {
  persistStringList(PINNED_PLUGIN_VIEWS_KEY, keys);
}

/** Derive a short initial thread title from a prompt line or folder name. */
export function deriveThreadTitle(workspaceRoot: string, initialPrompt?: string): string {
  const cleaned = (initialPrompt ?? '').trim().split(/\r?\n/)[0]?.trim() ?? '';
  if (!cleaned) return folderName(workspaceRoot);
  return cleaned.length > 48 ? `${cleaned.slice(0, 47)}…` : cleaned;
}

/** Persist recent workspaces (capped to `MAX_RECENT_WORKSPACES`). */
export function persistRecentWorkspaces(paths: string[]): void {
  try {
    window.localStorage.setItem(
      RECENT_WORKSPACES_KEY,
      JSON.stringify(paths.slice(0, MAX_RECENT_WORKSPACES)),
    );
  } catch {
    /* ignore storage errors */
  }
}

/** Prepend a workspace path if not already present and persist the list. */
export function addRecentWorkspace(prev: string[], workspaceRoot: string): string[] {
  const trimmed = workspaceRoot.trim();
  if (!trimmed) return prev;
  const key = normalizeWorkspaceKey(trimmed);
  if (prev.some((p) => normalizeWorkspaceKey(p) === key)) {
    return prev;
  }
  const next = [trimmed, ...prev].slice(0, MAX_RECENT_WORKSPACES);
  persistRecentWorkspaces(next);
  return next;
}

/** Merge workspace roots discovered from server threads into recent workspaces. */
export function mergeRecentWorkspaces(prev: string[], fromThreads: string[]): string[] {
  const seen = new Set(prev.map(normalizeWorkspaceKey));
  const merged = [...prev];
  for (const w of fromThreads) {
    const trimmed = w.trim();
    if (!trimmed) continue;
    const key = normalizeWorkspaceKey(trimmed);
    if (!seen.has(key)) {
      seen.add(key);
      merged.push(trimmed);
    }
  }
  const sliced = merged.slice(0, MAX_RECENT_WORKSPACES);
  persistRecentWorkspaces(sliced);
  return sliced;
}

/** Map the user-facing security setting label to `SecurityTier`. */
export function tierFromSetting(v: unknown): SecurityTier {
  if (v === 'Read-only & Ask') return 'readonly';
  if (v === 'Full Access') return 'full';
  return 'sandbox';
}

/** Map the user-facing theme setting label to `Theme`. */
export function themeFromSetting(v: unknown): Theme {
  if (v === 'Dark') return 'dark';
  if (v === 'Light') return 'light';
  return 'system';
}

/** Load the saved default reasoning effort override from `localStorage`. */
export function loadReasoningEffort(): Effort | 'default' {
  try {
    const raw = window.localStorage.getItem(REASONING_EFFORT_KEY);
    if (raw === 'low' || raw === 'medium' || raw === 'high' || raw === 'max') return raw;
    return 'default';
  } catch {
    return 'default';
  }
}

/** Persist or clear the default reasoning effort override in `localStorage`. */
export function persistReasoningEffort(v: Effort | 'default'): void {
  try {
    if (v === 'default') window.localStorage.removeItem(REASONING_EFFORT_KEY);
    else window.localStorage.setItem(REASONING_EFFORT_KEY, v);
  } catch {
    /* ignore storage errors */
  }
}
