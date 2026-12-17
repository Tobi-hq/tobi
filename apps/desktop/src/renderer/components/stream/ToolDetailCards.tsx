/**
 * Expandable detail cards for tool calls (`RunToolCard`, `EditToolCard`,
 * `ReadOrSearchToolCard`, `GenericToolCard`).
 *
 * `RunToolCard` smoothly auto-scrolls incremental `shell` `stdout`/`stderr`
 * output chunks while streaming and distinguishes cancelled/failed badges.
 */
import { memo, useEffect, useMemo, useRef } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import { AnsiText } from '../ansi';
import { Icon, ScrollArea, Tooltip, cx } from '../ui';
import {
  InlineUnifiedDiff,
  LineNumberedCode,
  SearchReplaceDiff,
  isSearchReplacePatch,
  isUnifiedDiff,
} from './InlineDiff';
import { AnimatedStreamText, type StreamRenderContext } from './StreamTextEffects';
import { usePacedStream } from './streamBuffer';
import { resolveSurfaceConfig, useStreamMotionStore } from './streamMotionConfig';
import { usePrefersReducedMotion } from './streamScheduler';
import { formatJsonIfValid, numOr } from './toolClassify';

// ---------------------------------------------------------------------------
// Live Tool Stream Text
// ---------------------------------------------------------------------------

function LiveToolText({ text, className }: { text: string; className?: string }) {
  const reducedMotion = usePrefersReducedMotion();
  const motionStore = useStreamMotionStore();
  const toolCfg = resolveSurfaceConfig('tool', motionStore);
  const paced = usePacedStream(
    text,
    true,
    toolCfg.effect,
    toolCfg.unit,
    toolCfg.settings,
    0,
    reducedMotion,
  );
  const ctx = useMemo<StreamRenderContext>(
    () => ({
      settled: paced.settled,
      effect: toolCfg.effect,
      unit: toolCfg.unit,
      settings: toolCfg.settings,
      birthTimes: paced.birthTimes,
      frontRef: paced.frontRef,
      replayNonce: 0,
    }),
    [paced.settled, paced.birthTimes, paced.frontRef, toolCfg.effect, toolCfg.unit, toolCfg.settings],
  );

  return (
    <AnimatedStreamText
      text={paced.settled ? text : paced.visibleText}
      startOffset={0}
      ctx={ctx}
      preserveWhitespace
      className={className}
    />
  );
}

// ---------------------------------------------------------------------------
// Tool Detail Cards
// ---------------------------------------------------------------------------

/** Drop duplicate `stdout` when a failed tool echoes the identical message to both `stdout` and `stderr`. */
function dedupeStdout(stdout?: string, stderr?: string): string | undefined {
  if (!stdout) return undefined;
  if (stderr && stdout.trim() === stderr.trim()) return undefined;
  return stdout;
}

/**
 * Renders shell/command invocation header, status badges, and auto-scrolling
 * ANSI/live output stream.
 */
export const RunToolCard = memo(function RunToolCard({
  cmd,
  args,
  stdout,
  stderr,
  exitCode,
  completed,
  cancelled = false,
  failed = false,
  copiedCmd,
  onCopyCmd,
}: {
  cmd: string | null;
  args: Record<string, unknown>;
  stdout?: string;
  stderr?: string;
  exitCode?: number | null;
  completed: boolean;
  cancelled?: boolean;
  failed?: boolean;
  copiedCmd: boolean;
  onCopyCmd: () => void;
}) {
  const { t } = useI18n();
  const outputRef = useRef<HTMLDivElement>(null);
  const cwd = typeof args.cwd === 'string' && args.cwd ? args.cwd : null;
  const timeoutRaw = numOr(args.timeout_s) ?? numOr(args.timeout);
  const timeoutLabel =
    timeoutRaw !== undefined
      ? args.timeout_s !== undefined || timeoutRaw < 1000
        ? `${timeoutRaw}s`
        : `${Math.round(timeoutRaw / 1000)}s`
      : null;
  const effectiveStdout = dedupeStdout(stdout, stderr);
  const hasOutput = Boolean(effectiveStdout || stderr);
  const isStreaming = !completed && !cancelled && !failed;

  // Smoothly auto-scroll shell output as incremental stdout/stderr chunks arrive.
  useEffect(() => {
    const el = outputRef.current;
    if (!el || !isStreaming) return;
    el.scrollTop = el.scrollHeight;
  }, [isStreaming, effectiveStdout, stderr]);

  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
      {cmd !== null && (
        <div
          className={cx(
            'flex items-start gap-2 bg-surface-container-low/80 px-3 py-2',
            hasOutput || completed || cancelled || failed ? 'border-b border-hairline/70' : '',
          )}
        >
          <span className="select-none font-code text-code-sm text-on-surface-variant">$</span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-all font-code text-code-sm text-on-surface selectable">
            {cmd}
          </span>
          <div className="flex shrink-0 items-center gap-1">
            {cwd && (
              <span
                title={cwd}
                className="max-w-[140px] truncate rounded-sm bg-surface-container px-1 py-0 font-code text-[11px] text-on-surface-variant"
              >
                {cwd}
              </span>
            )}
            {timeoutLabel && (
              <span className="rounded-sm bg-surface-container px-1 py-0 font-code text-[11px] text-on-surface-variant tabular-nums">
                {timeoutLabel}
              </span>
            )}
            {isStreaming && (
              <span className="inline-flex items-center gap-rel-tight rounded-sm bg-status-running/15 px-inset-xs py-0 leading-4 font-label text-[11px] text-status-running">
                <Icon name="progress_activity" size={11} spin />
                <span>{t('stream.toolStreaming' as MsgKey)}</span>
              </span>
            )}
            {cancelled && (
              <span className="rounded-sm bg-amber-500/15 px-inset-xs py-0 leading-4 font-label text-[11px] text-amber-600 dark:text-amber-400">
                {t('stream.toolCancelled' as MsgKey)}
              </span>
            )}
            {failed && !cancelled && (
              <span className="rounded-sm bg-diff-del-bg px-inset-xs py-0 leading-4 font-label text-[11px] text-diff-del">
                {t('stream.toolFailed' as MsgKey)}
              </span>
            )}
            {exitCode != null && exitCode !== 0 && (
              <span className="rounded-sm bg-diff-del-bg px-1 py-0 font-code text-[11px] text-diff-del tabular-nums">
                exit {exitCode}
              </span>
            )}
            <Tooltip label="Copy command">
              <button
                type="button"
                onClick={onCopyCmd}
                aria-label="Copy command"
                className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface"
              >
                <Icon name={copiedCmd ? 'check' : 'content_copy'} size={13} />
              </button>
            </Tooltip>
          </div>
        </div>
      )}

      {hasOutput ? (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          viewportRef={outputRef}
          viewportClassName="max-h-64 p-3"
        >
          <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
            {effectiveStdout && (isStreaming && !/\x1b\[/.test(effectiveStdout) ? <LiveToolText text={effectiveStdout} /> : <AnsiText text={effectiveStdout} />)}
            {effectiveStdout && stderr ? '\n' : null}
            {stderr && (isStreaming && !/\x1b\[/.test(stderr) ? <LiveToolText text={stderr} className="text-diff-del" /> : <AnsiText text={stderr} className="text-diff-del" />)}
          </pre>
        </ScrollArea>
      ) : (
        (completed || cancelled || failed) && (
          <div className="px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {cancelled
              ? t('stream.toolCancelled' as MsgKey)
              : failed
                ? t('stream.toolFailed' as MsgKey)
                : 'No output'}
          </div>
        )
      )}
    </div>
  );
});

/** Renders file-edit unified diffs, search/replace patches, or raw written content. */
export const EditToolCard = memo(function EditToolCard({
  args,
  stdout,
  stderr,
  filePath,
  client,
  threadId,
  onOpenFile,
}: {
  args: Record<string, unknown>;
  stdout?: string;
  stderr?: string;
  filePath?: string;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenFile?: (relPath: string) => void;
}) {
  const patchText =
    typeof args.patch === 'string'
      ? args.patch
      : typeof args.diff === 'string'
        ? args.diff
        : null;
  const contentText =
    typeof args.content === 'string'
      ? args.content
      : typeof args.new_str === 'string'
        ? args.new_str
        : null;

  const effectiveStdout = dedupeStdout(stdout, stderr);

  return (
    <div className="flex flex-col gap-1">
      {effectiveStdout && isUnifiedDiff(effectiveStdout) ? (
        <InlineUnifiedDiff
          diff={effectiveStdout}
          filePath={filePath}
          client={client}
          threadId={threadId}
          onOpenFile={onOpenFile}
        />
      ) : patchText && isUnifiedDiff(patchText) ? (
        <InlineUnifiedDiff
          diff={patchText}
          filePath={filePath}
          client={client}
          threadId={threadId}
          onOpenFile={onOpenFile}
        />
      ) : patchText && isSearchReplacePatch(patchText) ? (
        <SearchReplaceDiff patch={patchText} />
      ) : contentText !== null ? (
        <LineNumberedCode text={contentText} startLine={1} />
      ) : effectiveStdout ? (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="rounded-lg border border-hairline bg-surface-container-lowest"
          viewportClassName="max-h-64 p-3"
        >
          <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
            <AnsiText text={effectiveStdout} />
          </pre>
        </ScrollArea>
      ) : null}

      {stderr && (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="rounded-lg border border-hairline bg-diff-del-bg"
          viewportClassName="max-h-40 p-3"
        >
          <pre className="whitespace-pre-wrap font-code text-code-sm text-diff-del selectable">
            <AnsiText text={stderr} className="text-diff-del" />
          </pre>
        </ScrollArea>
      )}
    </div>
  );
});

/** Renders file read output with line numbers or search/list results with filter pills. */
export const ReadOrSearchToolCard = memo(function ReadOrSearchToolCard({
  isCodeRead,
  args,
  stdout,
  stderr,
}: {
  isCodeRead: boolean;
  args: Record<string, unknown>;
  stdout?: string;
  stderr?: string;
}) {
  const effectiveStdout = dedupeStdout(stdout, stderr);
  const startLine = numOr(args.start_line) ?? 1;
  const filterPills: string[] = [];
  if (!isCodeRead) {
    if (typeof args.path === 'string' && args.path) filterPills.push(`path: ${args.path}`);
    if (typeof args.glob === 'string' && args.glob) filterPills.push(`glob: ${args.glob}`);
    if (typeof args.max_results === 'number') filterPills.push(`limit: ${args.max_results}`);
  }

  return (
    <div className="flex flex-col gap-1">
      {filterPills.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          {filterPills.map((pill) => (
            <span
              key={pill}
              className="rounded-sm border border-hairline bg-surface-container-low px-2 py-0 font-code text-[11px] text-on-surface-variant"
            >
              {pill}
            </span>
          ))}
        </div>
      )}

      {effectiveStdout &&
        (isCodeRead ? (
          <LineNumberedCode text={effectiveStdout} startLine={startLine} />
        ) : (
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="rounded-lg border border-hairline bg-surface-container-lowest"
            viewportClassName="max-h-64 p-3"
          >
            <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
              <AnsiText text={effectiveStdout} />
            </pre>
          </ScrollArea>
        ))}

      {stderr && (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="rounded-lg border border-hairline bg-diff-del-bg"
          viewportClassName="max-h-40 p-3"
        >
          <pre className="whitespace-pre-wrap font-code text-code-sm text-diff-del selectable">
            <AnsiText text={stderr} className="text-diff-del" />
          </pre>
        </ScrollArea>
      )}
    </div>
  );
});

/** Renders arguments and formatted stdout/stderr for unclassified or MCP tool calls. */
export const GenericToolCard = memo(function GenericToolCard({
  args,
  stdout,
  stderr,
}: {
  args: [string, unknown][];
  stdout?: string;
  stderr?: string;
}) {
  const effectiveStdout = dedupeStdout(stdout, stderr);
  const formattedStdout = useMemo(
    () => (effectiveStdout ? formatJsonIfValid(effectiveStdout) : undefined),
    [effectiveStdout],
  );
  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
      {args.length > 0 && (
        <div className="flex flex-col gap-1 border-b border-hairline/70 bg-surface-container-low/70 px-3 py-2">
          {args.map(([k, v]) => {
            const raw = typeof v === 'string' ? v : JSON.stringify(v, null, 2);
            const multiline = raw.includes('\n') || raw.length > 80;
            return (
              <div
                key={k}
                className={cx(
                  'font-code text-[12px]',
                  multiline ? 'flex flex-col gap-1' : 'flex items-baseline gap-2',
                )}
              >
                <span className="shrink-0 text-on-surface-variant">{k}:</span>
                {multiline ? (
                  <ScrollArea
                    axis="both"
                    variant="compact"
                    noEndClearance
                    className="rounded border border-hairline/50 bg-surface-container-lowest"
                    viewportClassName="max-h-36 px-2 py-1"
                  >
                    <pre className="whitespace-pre-wrap text-on-surface selectable">
                      {raw}
                    </pre>
                  </ScrollArea>
                ) : (
                  <span className="truncate text-on-surface selectable">{raw}</span>
                )}
              </div>
            );
          })}
        </div>
      )}
      {(formattedStdout || stderr) && (
        <ScrollArea axis="both" variant="compact" noEndClearance viewportClassName="max-h-64 p-3">
          <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
            {formattedStdout && <AnsiText text={formattedStdout} />}
            {formattedStdout && stderr ? '\n' : null}
            {stderr && <AnsiText text={stderr} className="text-diff-del" />}
          </pre>
        </ScrollArea>
      )}
    </div>
  );
});
