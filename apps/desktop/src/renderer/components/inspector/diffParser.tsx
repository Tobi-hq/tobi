/**
 * Unified diff parser, hunk grouper, and path/byte formatters.
 *
 * Uses a single-pass `indexOf('\n')` line scanner, integer char-code prefix
 * dispatch instead of regex sweeps, and an LRU cache. Inline word-diffing is
 * deferred to visible rows rendered by `DiffRows`.
 */
export { DiffLineRow, ExpandableDiffBody } from './DiffRows';

export interface DiffSegment {
  text: string;
  changed: boolean;
}

export interface DiffRow {
  kind: 'add' | 'del' | 'ctx' | 'hunk';
  text: string;
  oldNo?: number;
  newNo?: number;
  oldStart?: number;
  oldCount?: number;
  newStart?: number;
  newCount?: number;
  heading?: string;
  segments?: DiffSegment[];
}

export interface ParsedFile {
  path: string;
  additions: number;
  deletions: number;
  rows: DiffRow[];
}

export interface DiffHunk {
  key: string;
  oldStart: number;
  newStart: number;
  oldEnd: number;
  newEnd: number;
  heading?: string;
  rows: DiffRow[];
}

const DIFF_CACHE_MAX = 24;
const DIFF_CACHE_MAX_LEN = 2_000_000;
const parsedDiffCache = new Map<string, ParsedFile[]>();

const GIT_META_PREFIXES = [
  'index ',
  'new file mode ',
  'deleted file mode ',
  'old mode ',
  'new mode ',
  'similarity index ',
  'dissimilarity index ',
  'rename from ',
  'rename to ',
  'copy from ',
  'copy to ',
  'Binary files ',
  'GIT binary patch',
  '\\ No newline at end of file',
];

/** Return the trailing path component of a file path. */
export function baseName(p: string): string {
  const clean = p.endsWith('/') || p.endsWith('\\') ? p.slice(0, -1) : p;
  const slash = Math.max(clean.lastIndexOf('/'), clean.lastIndexOf('\\'));
  return slash >= 0 ? clean.slice(slash + 1) || p : clean || p;
}

/** Format a byte count as a human-readable B / KB / MB string. */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** Group flat `DiffRow[]` entries into structured `DiffHunk[]` spans. */
export function groupDiffHunks(rows: DiffRow[]): DiffHunk[] {
  const hunks: DiffHunk[] = [];
  let current: DiffHunk | null = null;

  const ensureImplicit = () => {
    if (current) return current;
    current = {
      key: `hunk-${hunks.length}`,
      oldStart: 1,
      newStart: 1,
      oldEnd: 0,
      newEnd: 0,
      rows: [],
    };
    hunks.push(current);
    return current;
  };

  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    if (r.kind === 'hunk') {
      const oldStart = r.oldStart ?? 1;
      const newStart = r.newStart ?? 1;
      current = {
        key: `hunk-${hunks.length}-${oldStart}-${newStart}`,
        oldStart,
        newStart,
        oldEnd: oldStart - 1,
        newEnd: newStart - 1,
        heading: r.heading,
        rows: [],
      };
      hunks.push(current);
      continue;
    }
    const target = ensureImplicit();
    target.rows.push(r);
    if (r.oldNo !== undefined && r.oldNo > target.oldEnd) target.oldEnd = r.oldNo;
    if (r.newNo !== undefined && r.newNo > target.newEnd) target.newEnd = r.newNo;
  }

  return hunks;
}

function hasAnyNonWhitespace(s: string): boolean {
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c !== 32 && c !== 9 && c !== 10 && c !== 13) return true;
  }
  return false;
}

function isGitMetaLine(raw: string, firstCode: number): boolean {
  if (
    firstCode !== 105 &&
    firstCode !== 110 &&
    firstCode !== 100 &&
    firstCode !== 111 &&
    firstCode !== 115 &&
    firstCode !== 114 &&
    firstCode !== 99 &&
    firstCode !== 66 &&
    firstCode !== 71 &&
    firstCode !== 92
  ) {
    return false;
  }
  for (let i = 0; i < GIT_META_PREFIXES.length; i++) {
    if (raw.startsWith(GIT_META_PREFIXES[i])) return true;
  }
  return false;
}

function parseUnsignedInt(s: string, start: number, end: number): number {
  if (start >= end) return -1;
  let n = 0;
  for (let i = start; i < end; i++) {
    const c = s.charCodeAt(i);
    if (c < 48 || c > 57) return -1;
    n = n * 10 + (c - 48);
  }
  return n;
}

function parseHunkInto(
  raw: string,
  cur: ParsedFile | null,
  fallbackPath: string | undefined,
  files: ParsedFile[],
): { cur: ParsedFile | null; oldStart: number; newStart: number } | null {
  if (raw.length < 7 || raw.charCodeAt(1) !== 64 || raw.charCodeAt(2) !== 32) return null;
  const closeAt = raw.indexOf(' @@', 3);
  if (closeAt === -1) return null;

  let p = 3;
  while (p < closeAt && raw.charCodeAt(p) === 32) p++;
  if (p >= closeAt || raw.charCodeAt(p) !== 45) return null;
  p++;

  const oldSpace = raw.indexOf(' ', p);
  if (oldSpace === -1 || oldSpace >= closeAt) return null;
  const oldComma = raw.indexOf(',', p);
  const hasOldComma = oldComma !== -1 && oldComma < oldSpace;
  const oldStart = parseUnsignedInt(raw, p, hasOldComma ? oldComma : oldSpace);
  const oldCount = hasOldComma ? parseUnsignedInt(raw, oldComma + 1, oldSpace) : 1;

  p = oldSpace + 1;
  while (p < closeAt && raw.charCodeAt(p) === 32) p++;
  if (p >= closeAt || raw.charCodeAt(p) !== 43) return null;
  p++;

  let newEnd = closeAt;
  while (newEnd > p && raw.charCodeAt(newEnd - 1) === 32) newEnd--;
  const newComma = raw.indexOf(',', p);
  const hasNewComma = newComma !== -1 && newComma < newEnd;
  const newStart = parseUnsignedInt(raw, p, hasNewComma ? newComma : newEnd);
  const newCount = hasNewComma ? parseUnsignedInt(raw, newComma + 1, newEnd) : 1;

  if (oldStart < 0 || oldCount < 0 || newStart < 0 || newCount < 0) return null;

  let target = cur;
  if (!target && fallbackPath) {
    target = { path: fallbackPath, additions: 0, deletions: 0, rows: [] };
    files.push(target);
  }
  if (target) {
    const tailStart = closeAt + 3;
    const heading = tailStart < raw.length ? raw.slice(tailStart).trim() || undefined : undefined;
    target.rows.push({
      kind: 'hunk',
      text: raw,
      oldStart,
      oldCount,
      newStart,
      newCount,
      heading,
    });
  }
  return { cur: target, oldStart, newStart };
}

/** Parse a unified diff string into per-file row structures. */
export function parseUnifiedDiff(diff: string, fallbackPath?: string): ParsedFile[] {
  if (!diff || !hasAnyNonWhitespace(diff)) return [];

  const cacheKey =
    diff.length <= DIFF_CACHE_MAX_LEN ? (fallbackPath ? `${fallbackPath}\0${diff}` : diff) : '';
  if (cacheKey) {
    const cached = parsedDiffCache.get(cacheKey);
    if (cached) {
      parsedDiffCache.delete(cacheKey);
      parsedDiffCache.set(cacheKey, cached);
      return cached;
    }
  }

  const files: ParsedFile[] = [];
  let cur: ParsedFile | null = null;
  let oldNo = 0;
  let newNo = 0;
  const delBlock: DiffRow[] = [];
  const addBlock: DiffRow[] = [];

  const ensureFallback = () => {
    if (!cur && fallbackPath) {
      cur = { path: fallbackPath, additions: 0, deletions: 0, rows: [] };
      files.push(cur);
      oldNo = 1;
      newNo = 1;
    }
    return cur;
  };

  const flushBlock = () => {
    const dLen = delBlock.length;
    const aLen = addBlock.length;
    if ((dLen | aLen) === 0) return;
    if (cur) {
      const pairMax = dLen > aLen ? dLen : aLen;
      for (let i = 0; i < pairMax; i++) {
        if (i < dLen) cur.rows.push(delBlock[i]);
        if (i < aLen) cur.rows.push(addBlock[i]);
      }
    }
    delBlock.length = 0;
    addBlock.length = 0;
  };

  const len = diff.length;
  let lineStart = 0;
  while (lineStart <= len) {
    const nl = diff.indexOf('\n', lineStart);
    const rawEnd = nl === -1 ? len : nl;
    const lineEnd = rawEnd > lineStart && diff.charCodeAt(rawEnd - 1) === 13 ? rawEnd - 1 : rawEnd;
    const raw = diff.slice(lineStart, lineEnd);
    lineStart = nl === -1 ? len + 1 : nl + 1;

    const rLen = raw.length;
    const firstCode = rLen > 0 ? raw.charCodeAt(0) : 0;

    if (cur && firstCode === 32) {
      if ((delBlock.length | addBlock.length) !== 0) flushBlock();
      cur.rows.push({ kind: 'ctx', text: raw, oldNo, newNo });
      oldNo++;
      newNo++;
      continue;
    }

    if (firstCode === 43) {
      if (rLen >= 4 && raw.charCodeAt(1) === 43 && raw.charCodeAt(2) === 43 && raw.charCodeAt(3) === 32) {
        const cleanPath =
          rLen >= 6 && raw.charCodeAt(4) === 98 && raw.charCodeAt(5) === 47
            ? raw.slice(6)
            : raw.slice(4);
        if (!cur) {
          cur = {
            path: cleanPath === '/dev/null' && fallbackPath ? fallbackPath : cleanPath,
            additions: 0,
            deletions: 0,
            rows: [],
          };
          files.push(cur);
        } else if (cleanPath !== '/dev/null') {
          cur.path = cleanPath;
        }
        continue;
      }
      const target = cur ?? ensureFallback();
      if (target) {
        target.additions++;
        addBlock.push({ kind: 'add', text: raw, newNo });
        newNo++;
      }
      continue;
    }

    if (firstCode === 45) {
      if (rLen >= 4 && raw.charCodeAt(1) === 45 && raw.charCodeAt(2) === 45 && raw.charCodeAt(3) === 32) {
        continue;
      }
      const target = cur ?? ensureFallback();
      if (target) {
        target.deletions++;
        delBlock.push({ kind: 'del', text: raw, oldNo });
        oldNo++;
      }
      continue;
    }

    if (firstCode === 64) {
      if ((delBlock.length | addBlock.length) !== 0) flushBlock();
      const parsed = parseHunkInto(raw, cur, fallbackPath, files);
      if (parsed) {
        cur = parsed.cur;
        oldNo = parsed.oldStart;
        newNo = parsed.newStart;
        continue;
      }
    }

    if (firstCode === 100 && rLen >= 10 && raw.charCodeAt(1) === 105 && raw.startsWith('diff --git')) {
      if ((delBlock.length | addBlock.length) !== 0) flushBlock();
      const bIdx = raw.lastIndexOf(' b/');
      cur = {
        path: bIdx >= 0 ? raw.slice(bIdx + 3) : raw.slice(11),
        additions: 0,
        deletions: 0,
        rows: [],
      };
      files.push(cur);
      continue;
    }

    if (firstCode === 92 || isGitMetaLine(raw, firstCode)) continue;

    if (cur) {
      if ((delBlock.length | addBlock.length) !== 0) flushBlock();
      cur.rows.push({ kind: 'ctx', text: raw || ' ', oldNo, newNo });
      oldNo++;
      newNo++;
    }
  }

  if ((delBlock.length | addBlock.length) !== 0) flushBlock();

  let hasEmpty = false;
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    if (f.rows.length === 0 && f.additions === 0 && f.deletions === 0) {
      hasEmpty = true;
      break;
    }
  }
  const result = hasEmpty
    ? files.filter((f) => f.rows.length > 0 || f.additions > 0 || f.deletions > 0)
    : files;

  if (cacheKey) {
    if (parsedDiffCache.size >= DIFF_CACHE_MAX) {
      const oldest = parsedDiffCache.keys().next().value;
      if (oldest !== undefined) parsedDiffCache.delete(oldest);
    }
    parsedDiffCache.set(cacheKey, result);
  }
  return result;
}
