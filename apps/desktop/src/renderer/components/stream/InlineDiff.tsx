/**
 * Inline diff and line-numbered code renderers used inside edit/read tool cards.
 */
import { memo, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { ExpandableDiffBody, baseName, parseUnifiedDiff } from '../inspector/diffParser';
import { Delta, Icon, IconButton, ScrollArea, cx } from '../ui';

// ---------------------------------------------------------------------------
// Types & Pure Predicates
// ---------------------------------------------------------------------------

type InlineDiffRow =
  | { kind: 'hunk'; text: string }
  | { kind: 'add'; lineNo?: number; text: string }
  | { kind: 'del'; lineNo?: number; text: string }
  | { kind: 'ctx'; lineNo?: number; text: string };

const HUNK_HEADER_RE = /^@@\s+-\d+(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@/m;
const OLD_FILE_RE = /^---\s+/m;
const NEW_FILE_RE = /^\+\+\+\s+/m;
const LINE_PREFIX_CHECK_RE = /^\s*\d+(?:\||:|\t)/;
const LINE_PREFIX_PARSE_RE = /^\s*(\d+)(?:\||:|\t)\s?(.*)$/;

/** Returns true when `text` looks like a unified diff (`@@` or `---`/`+++`). */
export function isUnifiedDiff(text: string): boolean {
  return (
    HUNK_HEADER_RE.test(text) ||
    (OLD_FILE_RE.test(text) && NEW_FILE_RE.test(text))
  );
}

/** Returns true when `text` contains a `<<<<<<< SEARCH` / `=======` / `>>>>>>> REPLACE` patch. */
export function isSearchReplacePatch(text: string): boolean {
  return (
    text.includes('<<<<<<< SEARCH') &&
    text.includes('=======') &&
    text.includes('>>>>>>> REPLACE')
  );
}

// ---------------------------------------------------------------------------
// Components
// ---------------------------------------------------------------------------

/** Renders an inline unified diff card with expand-all, copy, and open-file actions. */
export const InlineUnifiedDiff = memo(function InlineUnifiedDiff({
  diff,
  filePath,
  client,
  threadId,
  onOpenFile,
}: {
  diff: string;
  filePath?: string;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenFile?: (relPath: string) => void;
}) {
  const { t } = useI18n();
  const [expandAll, setExpandAll] = useState(false);
  const [copied, setCopied] = useState(false);

  const parsed = useMemo(() => {
    const files = parseUnifiedDiff(diff, filePath || 'patch');
    return files[0] ?? null;
  }, [diff, filePath]);

  const displayPath = filePath || (parsed?.path && parsed.path !== 'patch' ? parsed.path : '');

  if (!parsed) return null;

  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
      <div className="flex items-center justify-between gap-rel-related border-b border-hairline bg-surface-container-low/80 px-inset-sm py-inset-micro">
        <div className="flex min-w-0 items-center gap-rel-related">
          <Icon name="description" size={13} className="shrink-0 text-on-surface-variant" />
          <span
            title={displayPath || undefined}
            className="truncate font-code text-code-sm text-on-surface"
          >
            {displayPath ? baseName(displayPath) : 'diff'}
          </span>
          {(parsed.additions > 0 || parsed.deletions > 0) && (
            <Delta add={parsed.additions} del={parsed.deletions} />
          )}
        </div>
        <div className="flex shrink-0 items-center gap-rel-tight">
          <IconButton
            icon={expandAll ? 'unfold_less' : 'unfold_more'}
            size={14}
            active={expandAll}
            label={expandAll ? t('diff.collapseContext') : t('diff.expandAll')}
            tooltipSide="top"
            className="h-6 w-6"
            onClick={() => setExpandAll((v) => !v)}
          />
          <IconButton
            icon={copied ? 'check' : 'content_copy'}
            size={13}
            label={copied ? t('workbench.copied') : t('workbench.copy')}
            tooltipSide="top"
            className="h-6 w-6"
            onClick={() => {
              void navigator.clipboard?.writeText(diff);
              setCopied(true);
              setTimeout(() => setCopied(false), 1200);
            }}
          />
          {onOpenFile && displayPath && (
            <IconButton
              icon="open_in_new"
              size={14}
              label={t('diff.openInFiles')}
              tooltipSide="top"
              className="h-6 w-6"
              onClick={() => onOpenFile(displayPath)}
            />
          )}
        </div>
      </div>

      <ScrollArea
        axis="both"
        variant="compact"
        noEndClearance
        viewportClassName="max-h-72 py-inset-micro font-code text-code-sm"
      >
        <ExpandableDiffBody
          rows={parsed.rows}
          filePath={displayPath || undefined}
          client={client}
          threadId={threadId}
          expandAll={expandAll}
          compact
        />
      </ScrollArea>
    </div>
  );
});

/** Renders a `SEARCH` / `REPLACE` patch block as added and removed lines. */
export const SearchReplaceDiff = memo(function SearchReplaceDiff({ patch }: { patch: string }) {
  const rows = useMemo<InlineDiffRow[]>(() => {
    const out: InlineDiffRow[] = [];
    const lines = patch.replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n');
    let mode: 'none' | 'search' | 'replace' = 'none';
    for (const line of lines) {
      if (line.trim() === '<<<<<<< SEARCH') {
        if (out.length > 0) out.push({ kind: 'hunk', text: '···' });
        mode = 'search';
        continue;
      }
      if (line.trim() === '=======' && mode === 'search') {
        mode = 'replace';
        continue;
      }
      if (line.trim() === '>>>>>>> REPLACE' && mode === 'replace') {
        mode = 'none';
        continue;
      }
      if (mode === 'search') out.push({ kind: 'del', text: line });
      else if (mode === 'replace') out.push({ kind: 'add', text: line });
    }
    return out;
  }, [patch]);

  return (
    <ScrollArea
      axis="both"
      variant="compact"
      noEndClearance
      className="rounded-lg border border-hairline bg-surface-container-lowest"
      viewportClassName="max-h-72 font-code text-code-sm"
    >
      {rows.map((r, i) => {
        if (r.kind === 'hunk') {
          return (
            <div
              key={i}
              className="border-y border-hairline/60 bg-surface-container-low/80 px-3 py-0 text-[11px] text-on-surface-variant"
            >
              {r.text}
            </div>
          );
        }
        const rowCls =
          r.kind === 'add' ? 'bg-diff-add-bg text-diff-add' : 'bg-diff-del-bg text-diff-del';
        const marker = r.kind === 'add' ? '+' : '-';
        return (
          <div key={i} className={cx('flex items-start px-inset-sm py-0 leading-5', rowCls)}>
            <span className="w-4 shrink-0 select-none opacity-80">{marker}</span>
            <span className="min-w-0 flex-1 whitespace-pre-wrap break-all selectable">
              {r.text || ' '}
            </span>
          </div>
        );
      })}
    </ScrollArea>
  );
});

/** Renders code lines with aligned line numbers (auto-stripping existing line prefixes). */
export const LineNumberedCode = memo(function LineNumberedCode({
  text,
  startLine,
}: {
  text: string;
  startLine: number;
}) {
  const rows = useMemo(() => {
    const raw = text.replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n');
    const nonEmpty = raw.filter((l) => l.length > 0);
    const allPrefixed =
      nonEmpty.length > 0 && nonEmpty.every((l) => LINE_PREFIX_CHECK_RE.test(l));
    return raw.map((line, idx) => {
      if (allPrefixed) {
        const m = LINE_PREFIX_PARSE_RE.exec(line);
        if (m) return { lineNo: Number(m[1]), content: m[2] };
      }
      return { lineNo: startLine + idx, content: line };
    });
  }, [startLine, text]);

  return (
    <ScrollArea
      axis="both"
      variant="compact"
      noEndClearance
      className="rounded-lg border border-hairline bg-surface-container-lowest"
      viewportClassName="max-h-72 font-code text-code-sm"
    >
      {rows.map((r, i) => (
        <div key={i} className="flex items-start px-inset-sm py-0 leading-5 text-on-surface">
          <span className="w-10 shrink-0 select-none pr-3 text-right text-[11px] text-on-surface-variant/75 tabular-nums">
            {r.lineNo}
          </span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-all selectable">
            {r.content || ' '}
          </span>
        </div>
      ))}
    </ScrollArea>
  );
});
