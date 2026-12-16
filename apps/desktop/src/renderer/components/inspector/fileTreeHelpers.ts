/**
 * Tree construction and visible-row flattening helpers for `FilesExplorerPane`.
 */
import type { FsEntry } from '../../../rpc/protocol';

export interface TreeNode {
  name: string;
  path: string;
  kind: 'dir' | 'file';
  sizeBytes?: number;
  children: TreeNode[];
}

export interface FlatTreeRow {
  node: TreeNode;
  depth: number;
  isExpanded: boolean;
}

const SKIP_TREE_DIRS = new Set([
  'node_modules',
  '__pycache__',
  '.pytest_cache',
  '.venv',
  'venv',
  'target',
  'dist',
  'build',
]);

/** Build a sorted hierarchical file tree from flat `fs.list` entries. */
export function buildFileTree(entries: FsEntry[], query: string): TreeNode[] {
  const q = query.trim().toLowerCase();
  const rootChildren: TreeNode[] = [];
  const dirMap = new Map<string, TreeNode>();

  const ensureDir = (dirPath: string): TreeNode[] => {
    if (!dirPath) return rootChildren;
    const existing = dirMap.get(dirPath);
    if (existing) return existing.children;
    const parts = dirPath.split('/').filter(Boolean);
    let currentPath = '';
    let parentChildren = rootChildren;
    for (const part of parts) {
      currentPath = currentPath ? `${currentPath}/${part}` : part;
      let node = dirMap.get(currentPath);
      if (!node) {
        node = { name: part, path: currentPath, kind: 'dir', children: [] };
        dirMap.set(currentPath, node);
        parentChildren.push(node);
      }
      parentChildren = node.children;
    }
    return parentChildren;
  };

  for (const e of entries) {
    const clean = e.rel_path.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!clean) continue;
    const segments = clean.split('/');
    if (segments.some((seg) => SKIP_TREE_DIRS.has(seg))) continue;
    if (e.kind === 'dir') {
      if (!q) ensureDir(clean);
      continue;
    }
    if (q && !clean.toLowerCase().includes(q)) continue;
    const lastSlash = clean.lastIndexOf('/');
    const dirPath = lastSlash >= 0 ? clean.slice(0, lastSlash) : '';
    const fileName = lastSlash >= 0 ? clean.slice(lastSlash + 1) : clean;
    const parentChildren = ensureDir(dirPath);
    if (!parentChildren.some((c) => c.kind === 'file' && c.path === clean)) {
      parentChildren.push({
        name: fileName,
        path: clean,
        kind: 'file',
        sizeBytes: e.size_bytes,
        children: [],
      });
    }
  }

  const sortTree = (nodes: TreeNode[]): TreeNode[] => {
    nodes.sort((a, b) => {
      if (a.kind !== b.kind) return a.kind === 'dir' ? -1 : 1;
      return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
    });
    for (const n of nodes) {
      if (n.kind === 'dir') sortTree(n.children);
    }
    return nodes;
  };

  return sortTree(rootChildren);
}

/** Flatten expanded directory tree nodes into a virtualizable row array. */
export function flattenVisibleTree(
  nodes: TreeNode[],
  expandedDirs: Record<string, boolean>,
  filtering: boolean,
): FlatTreeRow[] {
  const flat: FlatTreeRow[] = [];
  const visit = (list: TreeNode[], depth: number) => {
    for (let i = 0; i < list.length; i++) {
      const node = list[i];
      if (node.kind === 'dir') {
        const isExpanded = filtering || Boolean(expandedDirs[node.path]);
        flat.push({ node, depth, isExpanded });
        if (isExpanded && node.children.length > 0) {
          visit(node.children, depth + 1);
        }
      } else {
        flat.push({ node, depth, isExpanded: false });
      }
    }
  };
  visit(nodes, 0);
  return flat;
}
