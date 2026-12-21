/**
 * Expandable detail cards for tool calls (`RunToolCard`, `EditToolCard`,
 * `ReadOrSearchToolCard`, `GenericToolCard`).
 *
 * `RunToolCard` smoothly auto-scrolls incremental `shell` `stdout`/`stderr`
 * output chunks while streaming and distinguishes cancelled/failed badges.
 */
import { memo, useEffect, useMemo, useRef, useState } from 'react';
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

const SHELL_PREVIEW_TAIL_LINES = 7;

/**
 * Renders Codex-style shell/command card with top fade-out tail preview,
 * centered `•••` expand pill, auto-scrolling live stream, and bottom status.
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
  const [showFullOutput, setShowFullOutput] = useState(false);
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

  const combinedText = useMemo(() => {
    if (effectiveStdout && stderr) return `${effectiveStdout}\n${stderr}`;
    return effectiveStdout || stderr || '';
  }, [effectiveStdout, stderr]);

  const { isLongOutput, tailPreview } = useMemo(() => {
    if (!combinedText) return { isLongOutput: false, tailPreview: '' };
    const lines = combinedText.replace(/\r\n/g, '\n').split('\n');
    while (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
    if (lines.length <= SHELL_PREVIEW_TAIL_LINES + 1) {
      return { isLongOutput: false, tailPreview: combinedText };
    }
    return {
      isLongOutput: true,
      tailPreview: lines.slice(-SHELL_PREVIEW_TAIL_LINES).join('\n'),
    };
  }, [combinedText]);

  const useCollapsedPreview = !isStreaming && isLongOutput && !showFullOutput;

  // Smoothly auto-scroll shell output as incremental stdout/stderr chunks arrive.
  useEffect(() => {
    const el = outputRef.current;
    if (!el || !isStreaming) return;
    el.scrollTop = el.scrollHeight;
  }, [isStreaming, effectiveStdout, stderr]);

  return (
    <div className="overflow-hidden rounded-xl border border-hairline/80 bg-surface-container-low/70">
      <div className="flex items-center justify-between gap-2 px-3 pt-2 pb-1">
        <div className="flex min-w-0 items-center gap-2">
          <span className="font-label text-label-sm text-on-surface-variant">Shell</span>
          {cwd && (
            <span
              title={cwd}
              className="max-w-[180px] truncate rounded-sm bg-surface-container px-1 py-0 font-code text-[11px] text-on-surface-variant"
            >
              {cwd}
            </span>
          )}
          {timeoutLabel && (
            <span className="rounded-sm bg-surface-container px-1 py-0 font-code text-[11px] text-on-surface-variant tabular-nums">
              {timeoutLabel}
            </span>
          )}
        </div>
        {cmd !== null && (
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
        )}
      </div>

      {cmd !== null && (
        <div className="flex items-start gap-2 px-3 pb-2">
          <span className="select-none font-code text-code-sm text-on-surface-variant/80">$</span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-all font-code text-code-sm text-on-surface selectable">
            {cmd}
          </span>
        </div>
      )}

      {hasOutput && (
        <div className="relative px-3 pb-2">
          {useCollapsedPreview ? (
            <>
              <div
                className="overflow-hidden"
                style={{
                  WebkitMaskImage:
                    'linear-gradient(to bottom, transparent 0%, rgba(0,0,0,0.45) 28%, black 60%, black 100%)',
                  maskImage:
                    'linear-gradient(to bottom, transparent 0%, rgba(0,0,0,0.45) 28%, black 60%, black 100%)',
                }}
              >
                <pre className="overflow-x-auto whitespace-pre font-code text-code-sm text-on-surface/90 selectable">
                  <AnsiText text={tailPreview} />
                </pre>
              </div>
              <div className="mt-1 flex justify-center">
                <Tooltip label={t('stream.toolShowFullOutput' as MsgKey)}>
                  <button
                    type="button"
                    onClick={() => setShowFullOutput(true)}
                    aria-label={t('stream.toolShowFullOutput' as MsgKey)}
                    className="inline-flex h-7 items-center justify-center rounded-full border border-hairline bg-surface-container-lowest px-3 text-on-surface-variant shadow-sm transition-colors hover:bg-surface-container hover:text-on-surface"
                  >
                    <Icon name="more_horiz" size={16} />
                  </button>
                </Tooltip>
              </div>
            </>
          ) : (
            <>
              <ScrollArea
                axis="both"
                variant="compact"
                noEndClearance
                viewportRef={outputRef}
                viewportClassName="max-h-72"
              >
                <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface selectable">
                  {effectiveStdout &&
                    (isStreaming && !/\x1b\[/.test(effectiveStdout) ? (
                      <LiveToolText text={effectiveStdout} />
                    ) : (
                      <AnsiText text={effectiveStdout} />
                    ))}
                  {effectiveStdout && stderr ? '\n' : null}
                  {stderr &&
                    (isStreaming && !/\x1b\[/.test(stderr) ? (
                      <LiveToolText text={stderr} className="text-diff-del" />
                    ) : (
                      <AnsiText text={stderr} className="text-diff-del" />
                    ))}
                </pre>
              </ScrollArea>
              {!isStreaming && isLongOutput && (
                <div className="mt-2 flex justify-center">
                  <button
                    type="button"
                    onClick={() => setShowFullOutput(false)}
                    className="inline-flex h-6 items-center gap-1 rounded-full border border-hairline bg-surface-container-lowest px-3 font-label text-[11px] text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                  >
                    <span>{t('stream.toolCollapseOutput' as MsgKey)}</span>
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      <div className="flex items-center justify-end gap-2 px-3 pb-2">
        {isStreaming && (
          <span className="inline-flex items-center gap-1 font-label text-[11px] text-status-running">
            <Icon name="progress_activity" size={12} spin />
            <span>{t('stream.toolStreaming' as MsgKey)}</span>
          </span>
        )}
        {cancelled && (
          <span className="inline-flex items-center gap-1 font-label text-[11px] text-amber-600 dark:text-amber-400">
            <Icon name="cancel" size={12} />
            <span>{t('stream.toolCancelled' as MsgKey)}</span>
          </span>
        )}
        {failed && !cancelled && (
          <span className="inline-flex items-center gap-1 font-label text-[11px] text-diff-del tabular-nums">
            <Icon name="close" size={12} />
            <span>
              {exitCode != null && exitCode !== 0
                ? `${t('stream.toolFailed' as MsgKey)} (exit ${exitCode})`
                : t('stream.toolFailed' as MsgKey)}
            </span>
          </span>
        )}
        {completed && !failed && !cancelled && (
          <span className="inline-flex items-center gap-1 font-label text-[11px] text-on-surface-variant/80">
            <Icon name="check" size={12} />
            <span>{t('stream.toolSucceeded' as MsgKey)}</span>
          </span>
        )}
      </div>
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
