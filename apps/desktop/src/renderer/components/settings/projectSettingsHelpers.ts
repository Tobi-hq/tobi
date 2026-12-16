/**
 * projectSettingsHelpers — shared types and pure path/percentage helpers for
 * ProjectSettingsPanel and its subcards.
 */
import type { ProjectFolder } from '../../../rpc/protocol';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface ProjectSettingsItem {
  key: string;
  projectId: string | null;
  name: string;
  folders: ProjectFolder[];
  legacyRoot?: string;
}

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/** Normalize a folder path for case-insensitive Windows drive comparisons. */
export function normFolderKey(path: string): string {
  const cleaned = (path || '').trim().replace(/[\\/]+$/, '');
  return /^[A-Za-z]:/.test(cleaned) ? cleaned.toLowerCase() : cleaned;
}

/** Extract the final segment of a folder path for display. */
export function folderBasename(path: string): string {
  const cleaned = (path || '').trim().replace(/[\\/]+$/, '');
  if (!cleaned) return path;
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? cleaned;
}

/** Compute a clamped percentage rounded to one decimal place. */
export function calcBudgetPercent(used: number, budget: number): number {
  return Math.min(100, Math.round((used / Math.max(1, budget)) * 1000) / 10);
}
