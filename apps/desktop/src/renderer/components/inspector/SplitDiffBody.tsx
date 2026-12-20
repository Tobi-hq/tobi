/**
 * SplitDiffBody — side-by-side (split) diff renderer pairing consecutive
 * deletions and additions with inline word-diff highlighting.
 */
import { memo, useMemo } from 'react';
import { cx } from '../ui';
import type { DiffRow, DiffSegment } from './diffParser';
import { computeWordDiff } from './wordDiff';

interface SplitPair {
  kind: 'hunk' | 'pair';
  key: string;
  heading?: string;
  left?: DiffRow;
  right?: DiffRow;
  leftSegs?: DiffSegment[];
  rightSegs?: DiffSegment[];
}

function stripDiffPrefix(row: DiffRow): string {
  if (row.kind === 'add' && row.text.startsWith('+')) return row.text.slice(1);
  if (row.kind === 'del' && row.text.startsWith('-')) return row.text.slice(1);
  if (row.kind === 'ctx' && row.text.startsWith(' ')) return row.text.slice(1);
  return row.text;
}

function buildSplitPairs(rows: DiffRow[]): SplitPair[] {
  const out: SplitPair[] = [];
  let i = 0;

  while (i < rows.length) {
    const r = rows[i];
    if (r.kind === 'hunk') {
      out.push({ kind: 'hunk', key: `h-${i}`, heading: r.text });
      i += 1;
      continue;
    }
    if (r.kind === 'ctx') {
      out.push({ kind: 'pair', key: `c-${i}`, left: r, right: r });
      i += 1;
      continue;
    }

    const dels: DiffRow[] = [];
    const adds: DiffRow[] = [];
    const startIdx = i;
    while (i < rows.length && rows[i].kind === 'del') {
      dels.push(rows[i]);
      i += 1;
    }
    while (i < rows.length && rows[i].kind === 'add') {
      adds.push(rows[i]);
      i += 1;
    }
    const maxLen = Math.max(dels.length, adds.length);
    for (let k = 0; k < maxLen; k += 1) {
      const left = dels[k];
      const right = adds[k];
      let leftSegs: DiffSegment[] | undefined;
      let rightSegs: DiffSegment[] | undefined;
      if (left && right && left.text.length <= 400 && right.text.length <= 400) {
        const wd = computeWordDiff(stripDiffPrefix(left), stripDiffPrefix(right));
        leftSegs = wd.oldSegs;
        rightSegs = wd.newSegs;
      }
      out.push({
        kind: 'pair',
        key: `p-${startIdx}-${k}`,
        left,
        right,
        leftSegs,
        rightSegs,
      });
    }
  }

  return out;
}

function renderSegments(row: DiffRow, segs?: DiffSegment[]) {
  if (!segs) return stripDiffPrefix(row);
  return segs.map((s, idx) =>
    s.changed ? (
      <span key={idx} className={row.kind === 'add' ? 'bg-diff-add-hl' : 'bg-diff-del-hl'}>
        {s.text}
      </span>
    ) : (
      s.text
    ),
  );
}

/** Side-by-side split diff viewer for a single file's parsed rows. */
export const SplitDiffBody = memo(function SplitDiffBody({ rows }: { rows: DiffRow[] }) {
  const pairs = useMemo(() => buildSplitPairs(rows), [rows]);

  return (
    <div className="min-w-0 font-code text-code-sm">
      {pairs.map((p) => {
        if (p.kind === 'hunk') {
          return (
            <div
              key={p.key}
              className="border-y border-hairline/60 bg-surface-container-low px-inset-sm py-inset-micro text-[11px] text-on-surface-variant"
            >
              {p.heading}
            </div>
          );
        }

        const left = p.left;
        const right = p.right;
        return (
          <div key={p.key} className="grid grid-cols-2 border-b border-hairline/20 leading-[1.55]">
            {/* Left (Old) */}
            <div
              className={cx(
                'grid min-w-0 grid-cols-[44px_16px_1fr] border-r border-hairline/60 px-1',
                left?.kind === 'del'
                  ? 'bg-diff-del-bg text-diff-del'
                  : !left
                    ? 'bg-surface-container-low/40'
                    : 'text-on-surface',
              )}
            >
              <span className="select-none pr-2 text-right text-[11px] tabular-nums text-on-surface-variant/70">
                {left?.oldNo ?? ''}
              </span>
              <span className="select-none text-center opacity-75">
                {left?.kind === 'del' ? '-' : ''}
              </span>
              <span className="min-w-0 whitespace-pre-wrap break-all selectable">
                {left ? renderSegments(left, p.leftSegs) : ''}
              </span>
            </div>

            {/* Right (New) */}
            <div
              className={cx(
                'grid min-w-0 grid-cols-[44px_16px_1fr] px-1',
                right?.kind === 'add'
                  ? 'bg-diff-add-bg text-diff-add'
                  : !right
                    ? 'bg-surface-container-low/40'
                    : 'text-on-surface',
              )}
            >
              <span className="select-none pr-2 text-right text-[11px] tabular-nums text-on-surface-variant/70">
                {right?.newNo ?? ''}
              </span>
              <span className="select-none text-center opacity-75">
                {right?.kind === 'add' ? '+' : ''}
              </span>
              <span className="min-w-0 whitespace-pre-wrap break-all selectable">
                {right ? renderSegments(right, p.rightSegs) : ''}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
});
