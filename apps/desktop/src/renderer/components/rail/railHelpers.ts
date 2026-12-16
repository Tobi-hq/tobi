/**
 * Pure grouping, path-normalization, and relative-time helpers for LeftRail.
 */
import type { ProjectSummary, ThreadSummary } from '../../../rpc/protocol';

export interface ProjectGroup {
  root: string;
  projectId?: string;
  folderCount?: number;
  name: string;
  subtitle?: string;
  threads: ThreadSummary[];
}

/** Normalize a workspace filesystem path for case-insensitive Windows drive matching. */
export function normKey(p: string): string {
  const cleaned = (p || '').replace(/[\\/]+$/, '');
  return /^[A-Za-z]:/.test(cleaned) ? cleaned.toLowerCase() : cleaned;
}

/** Extract a short parent-directory breadcrumb hint for disambiguating same-named folders. */
export function parentHint(p: string): string {
  const cleaned = (p || '').replace(/[\\/]+$/, '');
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  if (parts.length <= 1) return '';
  return parts.slice(Math.max(0, parts.length - 3), parts.length - 1).join('/');
}

/** Group threads under managed projects and workspace roots, sorted pinned-first. */
export function groupByProject(
  threads: ThreadSummary[],
  workspaces: string[],
  managedProjects: ProjectSummary[],
  pinnedProjectSet: Set<string>,
  pinnedThreadSet: Set<string>,
): ProjectGroup[] {
  const map = new Map<string, ProjectGroup>();
  const projectById = new Map<string, ProjectGroup>();
  const folderToProject = new Map<string, ProjectGroup>();

  for (const mp of managedProjects) {
    const primary = mp.primary_root || mp.folders[0]?.path || '';
    if (!primary) continue;
    const g: ProjectGroup = {
      root: primary,
      projectId: mp.project_id,
      folderCount: mp.folders.length,
      name: mp.name || folderName(primary),
      threads: [],
    };
    const key = `proj:${mp.project_id}`;
    map.set(key, g);
    projectById.set(mp.project_id, g);
    for (const f of mp.folders) {
      const fk = normKey(f.path);
      if (fk) folderToProject.set(fk, g);
    }
  }

  for (const ws of workspaces) {
    const trimmed = ws.trim();
    if (!trimmed) continue;
    const key = normKey(trimmed);
    if (folderToProject.has(key)) continue;
    if (!map.has(key)) {
      map.set(key, { root: trimmed, name: folderName(trimmed), threads: [] });
    }
  }
  for (const t of threads) {
    let group: ProjectGroup | undefined =
      (t.project_id ? projectById.get(t.project_id) : undefined) ??
      folderToProject.get(normKey(t.workspace_root));
    if (!group) {
      const key = normKey(t.workspace_root);
      group = map.get(key);
      if (!group) {
        group = { root: t.workspace_root, name: folderName(t.workspace_root), threads: [] };
        map.set(key, group);
      }
    }
    group.threads.push(t);
  }
  const list = Array.from(map.values());
  const nameCounts = new Map<string, number>();
  for (const g of list) {
    const k = g.name.toLowerCase();
    nameCounts.set(k, (nameCounts.get(k) ?? 0) + 1);
  }
  for (const g of list) {
    if ((nameCounts.get(g.name.toLowerCase()) ?? 0) > 1) {
      g.subtitle = parentHint(g.root) || g.root;
    }
    g.threads.sort((a, b) => {
      const ap = pinnedThreadSet.has(a.thread_id) ? 0 : 1;
      const bp = pinnedThreadSet.has(b.thread_id) ? 0 : 1;
      return ap - bp;
    });
  }
  list.sort((a, b) => {
    const ap = pinnedProjectSet.has(normKey(a.root)) ? 0 : 1;
    const bp = pinnedProjectSet.has(normKey(b.root)) ? 0 : 1;
    return ap - bp;
  });
  return list;
}

/** Return the leaf directory name of a workspace path. */
export function folderName(p: string): string {
  const cleaned = (p || '').replace(/[\\/]+$/, '');
  if (!cleaned) return p || 'workspace';
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? cleaned;
}

/** Format an ISO or epoch timestamp as a compact relative duration (`now`, `5m`, `2h`, `3d`). */
export function relativeTime(ts: string | number): string {
  const ms = typeof ts === 'number' ? (ts < 1e12 ? ts * 1000 : ts) : Date.parse(String(ts));
  if (!Number.isFinite(ms)) return '';
  const diff = Date.now() - ms;
  if (diff < 0) return 'now';
  const m = Math.floor(diff / 60_000);
  if (m < 1) return 'now';
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h`;
  const d = Math.floor(h / 24);
  if (d < 7) return `${d}d`;
  return `${Math.floor(d / 7)}w`;
}
