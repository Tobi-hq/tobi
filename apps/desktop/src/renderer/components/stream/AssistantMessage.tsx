/**
 * Assistant response message component with reasoning disclosure, incremental
 * streaming markdown stabilization, and O(1) settled historical fast-path.
 */
import { memo, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { useI18n, type MsgKey } from '../../i18n';
import { ExpandChevron, Expandable, Icon, Tooltip, cx, useDismiss } from '../ui';
import { formatTurnDuration } from './toolClassify';
import { Markdown } from './MarkdownView';
import { AnimatedStreamText, type StreamRenderContext } from './StreamTextEffects';
import { ThinkingRose } from './ThinkingRose';
import { LocalLinkContext } from './markdownPrimitives';
import { usePacedStream } from './streamBuffer';
import { resolveSurfaceConfig, useStreamMotionStore } from './streamMotionConfig';
import { usePrefersReducedMotion } from './streamScheduler';
import { stabilizeStreamingMarkdown } from './streamingMarkdown';

type GoalMarker = 'complete' | 'blocked';

const GOAL_MARKER_LINE_RE = /^`?\[GOAL_(COMPLETE|BLOCKED)\]`?$/i;
const FENCE_OPEN_OR_CLOSE_RE = /^\s*(?:```|~~~)/;

function extractGoalMarker(
  raw: string,
  streaming: boolean,
): { body: string; marker: GoalMarker | null } {
  const trimmedRight = raw.replace(/\s+$/, '');
  if (!trimmedRight) {
    return { body: raw, marker: null };
  }
  const lines = trimmedRight.split(/\r?\n/);
  const lastLine = (lines[lines.length - 1] ?? '').trim();
  if (!lastLine) {
    return { body: raw, marker: null };
  }

  let fenceCount = 0;
  for (let i = 0; i < lines.length - 1; i += 1) {
    if (FENCE_OPEN_OR_CLOSE_RE.test(lines[i])) {
      fenceCount += 1;
    }
  }
  if (fenceCount % 2 === 1) {
    return { body: raw, marker: null };
  }

  const exact = lastLine.match(GOAL_MARKER_LINE_RE);
  if (exact) {
    const body = lines.slice(0, -1).join('\n').replace(/\s+$/, '');
    const marker: GoalMarker = exact[1].toUpperCase() === 'COMPLETE' ? 'complete' : 'blocked';
    return { body, marker };
  }

  if (streaming) {
    const upper = lastLine.toUpperCase();
    if (
      upper.length >= 2 &&
      upper.startsWith('[G') &&
      ('[GOAL_COMPLETE]'.startsWith(upper) || '[GOAL_BLOCKED]'.startsWith(upper))
    ) {
      const body = lines.slice(0, -1).join('\n').replace(/\s+$/, '');
      return { body, marker: null };
    }
  }

  return { body: raw, marker: null };
}

/**
 * Renders an assistant response with optional reasoning disclosure, incremental
 * streaming markdown stabilization, copy/retry/fork actions, and O(1) settled fast-path.
 */
export const AssistantMessage = memo(function AssistantMessage({
  text,
  reasoning,
  streaming,
  showActions = false,
  durationMs,
  subdued = false,
  precededByWorkLog = false,
  replayTarget = false,
  onFork,
  onRetry,
  onContextMenu,
  onOpenLocalLink,
}: {
  text: string;
  reasoning?: string;
  streaming: boolean;
  showActions?: boolean;
  durationMs?: number;
  subdued?: boolean;
  precededByWorkLog?: boolean;
  replayTarget?: boolean;
  onFork?: (mode: 'current' | 'worktree') => void;
  onRetry?: () => void;
  onContextMenu?: (e: React.MouseEvent) => void;
  onOpenLocalLink?: (href: string) => void;
}) {
  const { t } = useI18n();
  const parsed = useMemo(() => extractGoalMarker(text, streaming), [text, streaming]);
  const bodyText = parsed.body;
  const reducedMotion = usePrefersReducedMotion();
  const motionStore = useStreamMotionStore();
  const proseResolved = resolveSurfaceConfig('prose', motionStore);
  const codeResolved = resolveSurfaceConfig('code', motionStore);
  const reasoningResolved = resolveSurfaceConfig('reasoning', motionStore);
  const effectiveReplay = replayTarget ? motionStore.replayNonce : 0;
  const codeTailChars =
    codeResolved.effect === 'decode'
      ? codeResolved.settings.decode.tail
      : codeResolved.effect === 'pixel-trail'
        ? codeResolved.settings.pixelTrail.width + Math.ceil(codeResolved.settings.pixelTrail.width / 2)
        : codeResolved.effect === 'soft-edge'
          ? Math.ceil(2.4 * codeResolved.settings.softEdge.edge)
          : 0;

  const prosePaced = usePacedStream(
    bodyText,
    streaming,
    proseResolved.effect,
    proseResolved.unit,
    proseResolved.settings,
    effectiveReplay,
    reducedMotion,
    codeTailChars,
  );

  const reasoningPaced = usePacedStream(
    reasoning ?? '',
    streaming && !bodyText,
    reasoningResolved.effect,
    reasoningResolved.unit,
    reasoningResolved.settings,
    effectiveReplay,
    reducedMotion,
  );

  const isActivelyRevealing = streaming || !prosePaced.settled;
  const [announceDone, setAnnounceDone] = useState(false);
  const wasBusyRef = useRef(streaming);

  useEffect(() => {
    if (isActivelyRevealing) {
      wasBusyRef.current = true;
      setAnnounceDone(false);
    } else if (wasBusyRef.current && (bodyText.trim() || parsed.marker)) {
      wasBusyRef.current = false;
      setAnnounceDone(true);
    }
  }, [isActivelyRevealing, bodyText, parsed.marker]);

  const proseRenderCtx = useMemo<StreamRenderContext | undefined>(
    () =>
      prosePaced.settled
        ? undefined
        : {
            settled: false,
            effect: proseResolved.effect,
            unit: proseResolved.unit,
            settings: proseResolved.settings,
            birthTimes: prosePaced.birthTimes,
            frontRef: prosePaced.frontRef,
            replayNonce: effectiveReplay,
          },
    [
      prosePaced.settled,
      prosePaced.birthTimes,
      prosePaced.frontRef,
      proseResolved.effect,
      proseResolved.unit,
      proseResolved.settings,
      effectiveReplay,
    ],
  );

  const codeRenderCtx = useMemo<StreamRenderContext | undefined>(
    () =>
      prosePaced.settled
        ? undefined
        : {
            settled: false,
            effect: codeResolved.effect,
            unit: codeResolved.unit,
            settings: codeResolved.settings,
            birthTimes: prosePaced.birthTimes,
            frontRef: prosePaced.frontRef,
            replayNonce: effectiveReplay,
          },
    [
      prosePaced.settled,
      prosePaced.birthTimes,
      prosePaced.frontRef,
      codeResolved.effect,
      codeResolved.unit,
      codeResolved.settings,
      effectiveReplay,
    ],
  );

  const reasoningRenderCtx = useMemo<StreamRenderContext>(
    () => ({
      settled: reasoningPaced.settled,
      effect: reasoningResolved.effect,
      unit: reasoningResolved.unit,
      settings: reasoningResolved.settings,
      birthTimes: reasoningPaced.birthTimes,
      frontRef: reasoningPaced.frontRef,
      replayNonce: effectiveReplay,
    }),
    [
      reasoningPaced.settled,
      reasoningPaced.birthTimes,
      reasoningPaced.frontRef,
      reasoningResolved.effect,
      reasoningResolved.unit,
      reasoningResolved.settings,
      effectiveReplay,
    ],
  );

  const [copied, setCopied] = useState(false);
  const [forkOpen, setForkOpen] = useState(false);
  const [forkUp, setForkUp] = useState(false);
  const [reasoningOpen, setReasoningOpen] = useState(false);
  const [everOpenedReasoning, setEverOpenedReasoning] = useState(false);
  const forkRef = useDismiss(forkOpen, () => setForkOpen(false));

  const copy = () => {
    void navigator.clipboard?.writeText(bodyText);
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  };

  if (!streaming && prosePaced.settled && !bodyText.trim() && !reasoning?.trim() && !parsed.marker) {
    return null;
  }

  const displayMarkdown = prosePaced.settled
    ? bodyText
    : stabilizeStreamingMarkdown(prosePaced.visibleText);
  const waitingForFirstText = streaming && prosePaced.visibleText.length === 0;
  const hasReasoning = Boolean(reasoning && reasoning.trim());

  return (
    <div
      aria-busy={isActivelyRevealing}
      onContextMenu={onContextMenu}
      className={cx(
        'group flex min-w-0 max-w-full flex-col gap-gutter-sm',
        subdued && 'text-body-sm text-on-surface-variant',
        precededByWorkLog && 'border-t border-hairline/70 pt-gutter-sm',
      )}
    >
      {precededByWorkLog && (
        <div className="flex items-center gap-gutter-2xs font-label text-label-sm text-on-surface-variant">
          <Icon name="check_circle" size={13} className="text-diff-add" />
          <span>{t('stream.finalAnswer')}</span>
        </div>
      )}
      {announceDone && (
        <span className="sr-only" aria-live="polite">
          {t('stream.responseComplete')}
        </span>
      )}

      {hasReasoning && (
        <div className="flex flex-col gap-gutter-2xs">
          <button
            type="button"
            onClick={() =>
              setReasoningOpen((v) => {
                const next = !v;
                if (next) setEverOpenedReasoning(true);
                return next;
              })
            }
            aria-expanded={reasoningOpen}
            className="inline-flex items-center gap-gutter-2xs self-start rounded px-gutter-xs py-gutter-2xs -ml-gutter-xs text-on-surface-variant transition-colors duration-state-change ease-state-change hover:bg-surface-container-low hover:text-on-surface"
          >
            {waitingForFirstText && !reasoningOpen ? (
              <ThinkingRose active label={t('stream.thinking')} skipWithinMs={0} />
            ) : (
              <>
                <Icon name="psychology" size={14} />
                <span className="font-label text-label-sm">
                  {waitingForFirstText ? t('stream.thinking') : 'Thought process'}
                </span>
              </>
            )}
            <ExpandChevron open={reasoningOpen} size={14} />
          </button>
          <Expandable open={reasoningOpen}>
            {(reasoningOpen || everOpenedReasoning) && (
              <div className="border-l-2 border-outline-variant pl-gutter-sm font-body text-body-sm text-on-surface-variant whitespace-pre-wrap selectable">
                <AnimatedStreamText
                  text={reasoningPaced.settled ? (reasoning ?? '') : reasoningPaced.visibleText}
                  startOffset={0}
                  ctx={reasoningRenderCtx}
                  preserveWhitespace
                />
              </div>
            )}
          </Expandable>
        </div>
      )}

      {!hasReasoning && waitingForFirstText && (
        <div className="min-h-[28px]">
          <ThinkingRose active={waitingForFirstText} label={t('stream.thinking')} />
        </div>
      )}

      {displayMarkdown && (
        <div className={cx('min-w-0', isActivelyRevealing && 'min-h-[28px]')}>
          <LocalLinkContext.Provider value={onOpenLocalLink ?? null}>
            <Markdown
              text={displayMarkdown}
              proseCtx={proseRenderCtx}
              codeCtx={codeRenderCtx}
            />
          </LocalLinkContext.Provider>
        </div>
      )}

      {parsed.marker && !isActivelyRevealing && (
        <div className="flex items-center">
          <span
            className={cx(
              'inline-flex items-center gap-gutter-2xs rounded-md border px-2 py-1 font-label text-label-sm',
              parsed.marker === 'complete'
                ? 'border-diff-add/30 bg-diff-add-bg/60 text-diff-add'
                : 'border-outline-variant bg-surface-container-low text-on-surface-variant',
            )}
          >
            <Icon
              name={parsed.marker === 'complete' ? 'check_circle' : 'warning'}
              size={14}
            />
            <span>
              {t(parsed.marker === 'complete' ? 'stream.goalComplete' : 'stream.goalBlocked')}
            </span>
          </span>
        </div>
      )}

      {showActions && !isActivelyRevealing && (bodyText.trim() || parsed.marker) && (
        <div
          className={cx(
            'tobi-actions-fade relative flex items-center gap-gutter-xs pt-gutter-2xs transition-opacity group-hover:opacity-100',
            forkOpen && 'z-20',
          )}
        >
          <Tooltip label={t('stream.copyResponse')}>
            <button
              type="button"
              aria-label={t('stream.copyResponse')}
              onClick={copy}
              className="inline-flex items-center justify-center w-8 h-8 rounded-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface hover:bg-surface-container"
            >
              <Icon name={copied ? 'check' : 'content_copy'} size={16} />
            </button>
          </Tooltip>

          {onRetry && (
            <Tooltip label={t('stream.retryResponse')}>
              <button
                type="button"
                aria-label={t('stream.retryResponse')}
                onClick={onRetry}
                className="inline-flex items-center justify-center w-8 h-8 rounded-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface hover:bg-surface-container"
              >
                <Icon name="refresh" size={16} />
              </button>
            </Tooltip>
          )}

          {onFork && (
            <div ref={forkRef} className="relative">
              <button
                type="button"
                aria-expanded={forkOpen}
                aria-haspopup="menu"
                onClick={() => {
                  const next = !forkOpen;
                  if (next && forkRef.current) {
                    const rect = forkRef.current.getBoundingClientRect();
                    const scroller = forkRef.current.closest('.overflow-y-auto');
                    const limitBottom = scroller
                      ? scroller.getBoundingClientRect().bottom
                      : window.innerHeight;
                    setForkUp(limitBottom - rect.bottom < 140);
                  }
                  setForkOpen(next);
                }}
                className="inline-flex items-center gap-1 h-8 px-2 rounded-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface hover:bg-surface-container"
              >
                <Icon name="call_split" size={16} />
                <span className="font-label text-label-md">{t('stream.fork')}</span>
                <Icon name="keyboard_arrow_down" size={14} />
              </button>

              {forkOpen && (
                <div
                  role="menu"
                  style={{
                    '--tobi-origin': forkUp ? 'bottom left' : 'top left',
                    '--tobi-enter-y': forkUp ? '6px' : '-6px',
                  } as CSSProperties}
                  className={cx(
                    'tobi-popover-in absolute left-0 z-20 w-72 rounded-lg border border-hairline bg-surface-container-lowest shadow-popover p-gutter-2xs flex flex-col gap-0',
                    forkUp ? 'bottom-9' : 'top-9',
                  )}
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setForkOpen(false);
                      onFork('current');
                    }}
                    className="flex w-full items-start gap-gutter-xs rounded px-gutter-xs py-gutter-xs text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container"
                  >
                    <span className="inline-flex h-5 shrink-0 items-center">
                      <Icon name="folder_open" size={16} className="text-on-surface-variant" />
                    </span>
                    <span className="flex flex-col">
                      <span className="font-label text-label-md text-on-surface">
                        {t('thread.forkCurrent')}
                      </span>
                      <span className="font-body text-body-sm text-on-surface-variant">
                        {t('stream.forkCurrentDesc')}
                      </span>
                    </span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setForkOpen(false);
                      onFork('worktree');
                    }}
                    className="flex w-full items-start gap-gutter-xs rounded px-gutter-xs py-gutter-xs text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container"
                  >
                    <span className="inline-flex h-5 shrink-0 items-center">
                      <Icon name="account_tree" size={16} className="text-on-surface-variant" />
                    </span>
                    <span className="flex flex-col">
                      <span className="font-label text-label-md text-on-surface">
                        {t('thread.forkWorktree')}
                      </span>
                      <span className="font-body text-body-sm text-on-surface-variant">
                        {t('stream.forkWorktreeDesc')}
                      </span>
                    </span>
                  </button>
                </div>
              )}
            </div>
          )}

          {typeof durationMs === 'number' && durationMs > 0 && (
            <span className="ml-1 inline-flex items-center gap-1 font-label text-label-sm tabular-nums text-on-surface-variant/75">
              <span>{t('stream.turnDuration' as MsgKey, { duration: formatTurnDuration(durationMs) })}</span>
            </span>
          )}
        </div>
      )}
    </div>
  );
});
