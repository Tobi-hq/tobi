/**
 * FoldedChip — progressive disclosure for compacted context segments.
 *
 * Renders a compact single-line summary chip ("Compacted: <goal> · N steps saved")
 * and lazy-loads archived raw steps via `archive.get` RPC only when expanded.
 */
import { memo, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type { FoldedSegmentItem } from '../../rpc/protocol';
import {
  DelayedSkeleton,
  ExpandChevron,
  Expandable,
  Icon,
  OptimisticStatus,
  ScrollArea,
  Tag,
  Tooltip,
  cx,
  useOptimisticAction,
} from './ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface Props {
  item: FoldedSegmentItem;
  client: TobiRpcClient;
  threadId: string;
  onPin?: (segmentId: string, pinned: boolean) => void | Promise<void>;
}

interface ExpandedStep {
  step_id: number;
  commands: string[];
  exit_code: number | null;
  content: string;
  truncated: boolean;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a collapsible compacted-context chip with optimistic pin toggle and RPC archive fetch. */
export const FoldedChip = memo(function FoldedChip({ item, client, threadId, onPin }: Props) {
  const seg = item.segment;
  const [open, setOpen] = useState(false);
  const [everOpened, setEverOpened] = useState(false);
  const [loading, setLoading] = useState(false);
  const [steps, setSteps] = useState<ExpandedStep[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [optimisticPinned, setOptimisticPinned] = useState(seg.pinned);
  const pinAction = useOptimisticAction();
  const stepsSaved = seg.archived_steps.length;
  const archivedStepsKey = seg.archived_steps.join(',');
  const scopeKey = `${threadId}\0${seg.segment_id}\0${archivedStepsKey}`;
  const prevScopeKeyRef = useRef(scopeKey);
  const requestGenRef = useRef(0);
  const loadingRef = useRef(false);

  useEffect(() => {
    setOptimisticPinned(seg.pinned);
  }, [seg.pinned]);

  useEffect(() => {
    return () => {
      requestGenRef.current += 1;
    };
  }, []);

  useEffect(() => {
    if (prevScopeKeyRef.current === scopeKey) return;
    prevScopeKeyRef.current = scopeKey;
    requestGenRef.current += 1;
    loadingRef.current = false;
    setOpen(false);
    setEverOpened(false);
    setLoading(false);
    setSteps(null);
    setError(null);
  }, [scopeKey]);

  function handlePinToggle() {
    if (!onPin) return;
    const prevPinned = optimisticPinned;
    const nextPinned = !prevPinned;
    void pinAction.run({
      apply: () => setOptimisticPinned(nextPinned),
      commit: async () => {
        await Promise.resolve(onPin(seg.segment_id, nextPinned));
      },
      rollback: () => setOptimisticPinned(prevPinned),
    });
  }

  async function toggle() {
    const willOpen = !open;
    setOpen(willOpen);
    if (willOpen) setEverOpened(true);
    if (!willOpen || steps || loading || loadingRef.current) return;
    const gen = ++requestGenRef.current;
    loadingRef.current = true;
    setLoading(true);
    setError(null);
    try {
      const res = await client.call('archive.get', {
        thread_id: threadId,
        step_ids: seg.archived_steps,
      });
      if (requestGenRef.current !== gen) return;
      setSteps(res.steps);
    } catch (e) {
      if (requestGenRef.current !== gen) return;
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (requestGenRef.current === gen) {
        loadingRef.current = false;
        setLoading(false);
      }
    }
  }

  return (
    <div
      className={cx(
        'rounded-xl border border-hairline bg-surface-container-low',
        pinAction.shaking && 'tobi-shake-error',
      )}
    >
      <div className="flex w-full items-center gap-gutter-xs px-gutter-sm py-gutter-xs">
        <button
          type="button"
          onClick={() => void toggle()}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-gutter-xs text-left transition-colors duration-state-change ease-state-change hover:text-on-surface"
        >
          <ExpandChevron open={open} size={16} className="text-on-surface-variant" />
          <span className="truncate font-label text-label-md text-on-surface">
            Compacted: {seg.goal || seg.segment_id}
          </span>
          <span className="shrink-0 font-label text-label-md text-on-surface-variant tabular-nums">
            · {stepsSaved} steps saved
          </span>
          <Tag tone={optimisticPinned ? 'add' : 'neutral'}>
            {optimisticPinned ? 'Pinned' : 'Compacted'}
          </Tag>
          <span className="ml-auto shrink-0 font-code text-code-sm text-on-surface-variant tabular-nums">
            {seg.raw_tokens.toLocaleString()} → {seg.summary_tokens.toLocaleString()} tok
          </span>
        </button>
        <OptimisticStatus
          status={pinAction.status}
          error={pinAction.error}
          onRetry={() => void pinAction.retry()}
        />
        {onPin && (
          <Tooltip label={optimisticPinned ? 'Unpin segment' : 'Pin segment'}>
            <button
              type="button"
              onClick={handlePinToggle}
              aria-pressed={optimisticPinned}
              className={cx(
                'inline-flex items-center gap-gutter-2xs rounded-sm px-gutter-xs py-gutter-2xs font-label text-label-sm',
                'transition-colors duration-state-change ease-state-change',
                optimisticPinned
                  ? 'bg-primary text-on-primary'
                  : 'bg-surface-container text-on-surface-variant hover:text-on-surface',
              )}
            >
              <Icon name="push_pin" size={13} />
              {optimisticPinned ? 'Pinned' : 'Pin'}
            </button>
          </Tooltip>
        )}
      </div>

      <Expandable open={open}>
        {(open || everOpened) && (
          <div className="border-t border-hairline bg-surface-container-lowest px-gutter-sm py-gutter-xs flex flex-col gap-gutter-xs">
            {seg.summary && (
              <ScrollArea
                axis="y"
                variant="compact"
                noEndClearance
                className="rounded-sm border border-hairline bg-surface-container-low"
                viewportClassName="max-h-64 p-gutter-xs"
              >
                <div className="whitespace-pre-wrap break-words font-body text-body-sm text-on-surface-variant">
                  <span className="font-label text-label-sm text-on-surface">Summary · </span>
                  {seg.summary}
                </div>
              </ScrollArea>
            )}
            <DelayedSkeleton loading={loading} rows={3} variant="code" />
            {error && (
              <span className="font-body text-body-sm text-error">archive.get failed: {error}</span>
            )}
            {steps && steps.length === 0 && (
              <span className="font-body text-body-sm text-on-surface-variant">
                No archived steps returned.
              </span>
            )}
            {steps?.map((s) => (
              <div key={s.step_id} className="rounded border border-hairline p-gutter-xs">
                <div className="mb-gutter-2xs flex items-center gap-gutter-xs font-label text-label-sm text-on-surface">
                  <span>step {s.step_id}</span>
                  {s.exit_code !== null && (
                    <span className={s.exit_code === 0 ? 'text-diff-add' : 'text-diff-del'}>
                      · exit {s.exit_code}
                    </span>
                  )}
                  {s.truncated && <span className="text-on-surface-variant">· truncated</span>}
                </div>
                {s.commands.length > 0 && (
                  <ScrollArea
                    axis="x"
                    variant="compact"
                    noEndClearance
                    className="mb-gutter-2xs rounded-sm bg-surface-container-low"
                    viewportClassName="p-gutter-xs"
                  >
                    <pre className="font-code text-code-sm text-on-surface">
                      {s.commands.join('\n')}
                    </pre>
                  </ScrollArea>
                )}
                <ScrollArea
                  axis="both"
                  variant="compact"
                  noEndClearance
                  className="rounded-sm bg-surface-container-low"
                  viewportClassName="max-h-64 p-gutter-xs"
                >
                  <pre className="whitespace-pre-wrap font-code text-code-sm text-on-surface">
                    {s.content}
                  </pre>
                </ScrollArea>
              </div>
            ))}
          </div>
        )}
      </Expandable>
    </div>
  );
});
