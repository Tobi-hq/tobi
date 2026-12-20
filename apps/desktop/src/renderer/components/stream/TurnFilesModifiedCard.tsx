/**
 * TurnFilesModifiedCard — per-turn summary card rendered below an assistant
 * response listing all files edited during that turn with +add/-del counts
 * and one-click navigation into the Inspector Review pane (`For Turn`).
 */
import { memo, useState } from 'react';
import { useI18n } from '../../i18n';
import { parseUnifiedDiff, baseName } from '../inspector/diffParser';
import { Delta, Icon, cx, splitSmartPath } from '../ui';
import { isSearchReplacePatch, isUnifiedDiff } from './InlineDiff';
import type { Block } from './shareImage';
import {
  classifyTool,
  extractToolPath,
  isToolCallCancelled,
  isToolCallFailed,
} from './toolClassify';

export interface TurnEditedFile {
  path: string;
  additions: number;
  deletions: number;
}

export interface TurnReviewRequest {
  turnId: string;
  turnPrompt: string;
  files: string[];
  focusFile?: string;
}

function normalizeRelPath(raw: string): string {
  return raw.trim().replace(/\\/g, '/').replace(/^\.\//, '');
}

function countLines(text: string): number {
  if (!text) return 0;
  const trimmed = text.endsWith('\n') ? text.slice(0, -1) : text;
  if (!trimmed) return 0;
  return trimmed.split('\n').length;
}

function countSearchReplaceDelta(patch: string): { additions: number; deletions: number } {
  let additions = 0;
  let deletions = 0;
  const re = /<<<<<<< SEARCH\r?\n([\s\S]*?)=======\r?\n([\s\S]*?)>>>>>>> REPLACE/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(patch)) !== null) {
    deletions += countLines(match[1]);
    additions += countLines(match[2]);
  }
  return { additions, deletions };
}

/**
 * Extract unique edited files and approximate `+add/-del` counts from a turn's
 * tool call blocks.
 */
export function extractTurnEditedFiles(
  blocks: readonly Block[],
  start: number,
  end: number,
): TurnEditedFile[] {
  const byPath = new Map<string, TurnEditedFile>();

  const record = (rawPath: string, additions: number, deletions: number) => {
    const path = normalizeRelPath(rawPath);
    if (!path) return;
    const prev = byPath.get(path);
    if (prev) {
      prev.additions += additions;
      prev.deletions += deletions;
    } else {
      byPath.set(path, { path, additions, deletions });
    }
  };

  for (let k = start; k < end; k += 1) {
    const b = blocks[k];
    if (b.kind !== 'tools') continue;
    for (const call of b.calls) {
      if (isToolCallFailed(call) || isToolCallCancelled(call)) continue;
      if (classifyTool(call.tool_name || '') !== 'edit') continue;

      const args = (call.arguments ?? {}) as Record<string, unknown>;
      const stdout = typeof call.stdout === 'string' ? call.stdout : '';
      const patchText =
        typeof args.patch === 'string'
          ? args.patch
          : typeof args.diff === 'string'
            ? args.diff
            : '';

      const fallbackPath = extractToolPath(args);
      const diffSource = isUnifiedDiff(stdout)
        ? stdout
        : isUnifiedDiff(patchText)
          ? patchText
          : '';

      if (diffSource) {
        const parsed = parseUnifiedDiff(diffSource, fallbackPath || undefined);
        if (parsed.length > 0) {
          for (const pf of parsed) {
            record(pf.path, pf.additions, pf.deletions);
          }
          continue;
        }
      }

      const targetPath = fallbackPath;
      if (!targetPath) continue;

      if (patchText && isSearchReplacePatch(patchText)) {
        const { additions, deletions } = countSearchReplaceDelta(patchText);
        record(targetPath, additions, deletions);
        continue;
      }

      if (typeof args.old_str === 'string' || typeof args.new_str === 'string') {
        const oldStr = typeof args.old_str === 'string' ? args.old_str : '';
        const newStr = typeof args.new_str === 'string' ? args.new_str : '';
        record(targetPath, countLines(newStr), countLines(oldStr));
        continue;
      }

      if (typeof args.content === 'string') {
        record(targetPath, countLines(args.content), 0);
        continue;
      }

      record(targetPath, 0, 0);
    }
  }

  return Array.from(byPath.values());
}

/** Pick a crisp color-coded file badge label based on file extension. */
export function fileExtMeta(filePath: string): { icon: string; colorClass: string } {
  const lower = filePath.toLowerCase();
  if (lower.endsWith('.tsx') || lower.endsWith('.jsx')) {
    return { icon: 'code', colorClass: 'text-sky-500' };
  }
  if (lower.endsWith('.ts') || lower.endsWith('.mts')) {
    return { icon: 'code', colorClass: 'text-blue-500' };
  }
  if (lower.endsWith('.py')) {
    return { icon: 'terminal', colorClass: 'text-emerald-500' };
  }
  if (lower.endsWith('.css') || lower.endsWith('.scss')) {
    return { icon: 'palette', colorClass: 'text-purple-500' };
  }
  if (lower.endsWith('.json') || lower.endsWith('.toml') || lower.endsWith('.yaml') || lower.endsWith('.yml')) {
    return { icon: 'data_object', colorClass: 'text-amber-500' };
  }
  if (lower.endsWith('.md') || lower.endsWith('.mdx')) {
    return { icon: 'description', colorClass: 'text-on-surface-variant' };
  }
  return { icon: 'draft', colorClass: 'text-on-surface-variant' };
}

export interface TurnFilesModifiedCardProps {
  turnId: string;
  turnPrompt: string;
  files: TurnEditedFile[];
  onReviewTurn?: (req: TurnReviewRequest) => void;
}

/** Collapsible per-turn modified files card with one-click Review navigation. */
export const TurnFilesModifiedCard = memo(function TurnFilesModifiedCard({
  turnId,
  turnPrompt,
  files,
  onReviewTurn,
}: TurnFilesModifiedCardProps) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(true);

  if (files.length === 0) return null;

  let totalAdd = 0;
  let totalDel = 0;
  for (const f of files) {
    totalAdd += f.additions;
    totalDel += f.deletions;
  }

  const allPaths = files.map((f) => f.path);

  return (
    <div className="my-2 flex flex-col gap-1">
      <div className="flex items-center justify-between gap-2 px-1">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="inline-flex items-center gap-2 rounded-md py-1 text-left transition-colors hover:text-on-surface"
        >
          <span className="font-label text-label-md font-medium text-on-surface">
            {t('review.turnFilesModified', { count: files.length })}
          </span>
          {(totalAdd > 0 || totalDel > 0) && <Delta add={totalAdd} del={totalDel} />}
          <Icon
            name={expanded ? 'expand_more' : 'chevron_right'}
            size={15}
            className="text-on-surface-variant"
          />
        </button>

        {onReviewTurn && (
          <button
            type="button"
            onClick={() =>
              onReviewTurn({
                turnId,
                turnPrompt,
                files: allPaths,
              })
            }
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="difference" size={14} />
            <span>{t('workbench.review')}</span>
          </button>
        )}
      </div>

      {expanded && (
        <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-low/70">
          {files.map((file, idx) => {
            const parts = splitSmartPath(file.path);
            const meta = fileExtMeta(file.path);
            return (
              <button
                key={file.path}
                type="button"
                onClick={() =>
                  onReviewTurn?.({
                    turnId,
                    turnPrompt,
                    files: allPaths,
                    focusFile: file.path,
                  })
                }
                className={cx(
                  'flex w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:bg-surface-container',
                  idx > 0 && 'border-t border-hairline/50',
                )}
              >
                <Icon name={meta.icon} size={15} className={cx('shrink-0', meta.colorClass)} />
                <span className="shrink-0 font-label text-label-md text-on-surface">
                  {baseName(file.path)}
                </span>
                {parts.dirPrefix && (
                  <span className="min-w-0 flex-1 truncate font-code text-code-sm text-on-surface-variant/75">
                    {parts.dirPrefix.replace(/\/$/, '')}
                  </span>
                )}
                {!parts.dirPrefix && <span className="flex-1" />}
                {(file.additions > 0 || file.deletions > 0) && (
                  <Delta add={file.additions} del={file.deletions} />
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
});
