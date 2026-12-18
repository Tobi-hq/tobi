/**
 * User prompt bubble and stream context-menu item components.
 *
 * Renders inline mention/quote chips inside user messages with `React.memo`
 * and optional undo/copy hover actions.
 */
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { TurnAttachment } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  formatAttachmentToken,
  iconForMentionKind,
  sanitizeQuoteLabel,
} from '../InlineComposerEditor';
import { ImageLightbox, type LightboxImageItem } from '../composer/ImageLightbox';
import { SkillChipHoverCard } from '../composer/SkillChipHoverCard';
import { Icon, Tooltip, cx, isFlightActive, landMessageFlight } from '../ui';

// ---------------------------------------------------------------------------
// Helpers & Constants
// ---------------------------------------------------------------------------

const EMPTY_ATTACHMENTS: TurnAttachment[] = [];

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

/** Menu button row used in stream right-click context menus and submenus. */
export const StreamMenuItem = memo(function StreamMenuItem({
  icon,
  label,
  hasSubmenu = false,
  active = false,
  onMouseEnter,
  onMouseMove,
  onKeyDown,
  onClick,
}: {
  icon: string;
  label: string;
  hasSubmenu?: boolean;
  active?: boolean;
  onMouseEnter?: (e: ReactMouseEvent<HTMLButtonElement>) => void;
  onMouseMove?: (e: ReactMouseEvent<HTMLButtonElement>) => void;
  onKeyDown?: (e: ReactKeyboardEvent<HTMLButtonElement>) => void;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onMouseEnter={onMouseEnter}
      onMouseMove={onMouseMove}
      onKeyDown={onKeyDown}
      onClick={onClick}
      className={cx(
        'flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors',
        active ? 'bg-surface-container' : 'hover:bg-surface-container',
      )}
    >
      <Icon name={icon} size={16} className="shrink-0 text-on-surface-variant" />
      <span className="flex-1 truncate font-label text-label-md">{label}</span>
      {hasSubmenu && <Icon name="chevron_right" size={14} className="shrink-0 text-on-surface-variant" />}
    </button>
  );
});

const PromptChip = memo(function PromptChip({
  att,
  fallbackQuoteLabel,
  client,
  threadId,
  onOpenFile,
}: {
  att?: TurnAttachment;
  fallbackQuoteLabel?: string;
  client?: TobiRpcClient;
  threadId?: string;
  onOpenFile?: (path: string) => void;
}) {
  const { t } = useI18n();
  const isQuote = att ? att.kind === 'quote' : true;
  const isSkill = att?.kind === 'skill';
  const displayLabel = att
    ? att.kind === 'quote'
      ? `${t('mention.quotePrefix')}: ${sanitizeQuoteLabel(att.label || att.content || '')}`
      : isSkill
        ? att.label || att.ref
        : att.prefix
          ? `@${att.prefix}:${att.label || att.ref}`
          : `@${att.label || att.ref}`
    : `${t('mention.quotePrefix')}: ${fallbackQuoteLabel ?? ''}`;
  const preview =
    att?.content && !att.content.startsWith('data:')
      ? sanitizeQuoteLabel(att.content, 120)
      : att?.ref || att?.label || fallbackQuoteLabel || '';
  const title = isSkill ? undefined : isQuote ? t('mention.quoteChipTitle', { preview }) : preview;
  const icon = att?.icon || iconForMentionKind(att?.kind ?? 'quote');

  const chipRef = useRef<HTMLSpanElement>(null);
  const [hoverRect, setHoverRect] = useState<DOMRect | null>(null);
  const closeTimerRef = useRef<number | null>(null);

  const cancelClose = useCallback(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }, []);

  const scheduleClose = useCallback(() => {
    cancelClose();
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null;
      setHoverRect(null);
    }, 140);
  }, [cancelClose]);

  useEffect(() => () => cancelClose(), [cancelClose]);

  const meta = att?.metadata as Record<string, unknown> | undefined;
  const skillPath = typeof meta?.path === 'string' ? meta.path : undefined;
  const skillDesc = typeof meta?.description === 'string' ? meta.description : undefined;

  return (
    <span
      ref={isSkill ? chipRef : undefined}
      title={title}
      onMouseEnter={
        isSkill
          ? () => {
              cancelClose();
              if (chipRef.current) setHoverRect(chipRef.current.getBoundingClientRect());
            }
          : undefined
      }
      onMouseLeave={isSkill ? scheduleClose : undefined}
      className={cx(
        'tobi-inline-chip tobi-inline-chip--prompt',
        isQuote && 'tobi-inline-chip--quote',
        isSkill && 'tobi-inline-chip--skill',
      )}
    >
      <Icon name={icon} size={13} animated={false} className="tobi-inline-chip__icon" />
      <span className="tobi-inline-chip__label">{displayLabel}</span>
      {isSkill && hoverRect && (
        <SkillChipHoverCard
          name={att?.label || att?.ref || displayLabel}
          description={skillDesc}
          skillPath={skillPath}
          anchorRect={hoverRect}
          client={client}
          threadId={threadId}
          onOpenFile={onOpenFile}
          onClose={() => {
            cancelClose();
            setHoverRect(null);
          }}
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
        />
      )}
    </span>
  );
});

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a user prompt bubble with resolved attachment/quote chips and hover actions. */
export const PromptBubble = memo(function PromptBubble({
  text,
  attachments,
  blockId,
  turnId,
  flightId,
  source,
  client,
  threadId,
  highlighted = false,
  onContextMenu,
  onRequestUndo,
  onOpenFile,
}: {
  text: string;
  attachments?: TurnAttachment[];
  blockId?: string;
  turnId?: string;
  flightId?: string;
  source?: string;
  client?: TobiRpcClient;
  threadId?: string;
  highlighted?: boolean;
  onContextMenu?: (e: React.MouseEvent) => void;
  onRequestUndo?: (turnId: string) => void;
  onOpenFile?: (path: string) => void;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const [flightPhase, setFlightPhase] = useState<'idle' | 'hidden' | 'revealing'>(() =>
    flightId && isFlightActive(flightId) ? 'hidden' : 'idle',
  );
  const handledFlightRef = useRef(flightPhase !== 'idle');

  useLayoutEffect(() => {
    if (flightPhase !== 'hidden' || !flightId) return undefined;

    let rafId = 0;
    const fallbackTimer = window.setTimeout(() => {
      setFlightPhase('idle');
    }, 900);

    rafId = window.requestAnimationFrame(() => {
      const rect = bubbleRef.current?.getBoundingClientRect();
      if (rect && rect.width > 0 && rect.height > 0) {
        landMessageFlight(
          flightId,
          { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
          () => setFlightPhase('revealing'),
        );
      } else {
        setFlightPhase('idle');
      }
    });

    return () => {
      window.cancelAnimationFrame(rafId);
      window.clearTimeout(fallbackTimer);
    };
  }, [flightId, flightPhase]);

  useEffect(() => {
    if (flightPhase !== 'revealing') return undefined;
    const timer = window.setTimeout(() => {
      setFlightPhase('idle');
    }, 140);
    return () => window.clearTimeout(timer);
  }, [flightPhase]);

  const { nodes, unmatched } = useMemo(() => {
    const atts = attachments ?? EMPTY_ATTACHMENTS;
    if (!text) {
      return { nodes: [] as ReactNode[], unmatched: atts };
    }
    // Fast-path: plain prompts without `@` tokens or attachments need zero RegExp compilation.
    if (atts.length === 0 && !text.includes('@[')) {
      return { nodes: [text] as ReactNode[], unmatched: EMPTY_ATTACHMENTS };
    }

    const matchedIndices = new Set<number>();
    const tokenToAttIdx = new Map<string, number>();
    const tokenStrings: string[] = [];

    atts.forEach((att, idx) => {
      const tok = formatAttachmentToken(att);
      if (!tokenToAttIdx.has(tok)) {
        tokenToAttIdx.set(tok, idx);
        tokenStrings.push(tok);
      }
    });

    tokenStrings.sort((a, b) => b.length - a.length);

    const parts: string[] = [
      ...tokenStrings.map(escapeRegExp),
      '@\\[Quote:\\s*([^\\]]+)\\]',
    ];
    const pattern = new RegExp(parts.join('|'), 'g');
    const out: ReactNode[] = [];
    let lastIdx = 0;
    let matchIdx = 0;

    for (const match of text.matchAll(pattern)) {
      const idx = match.index ?? 0;
      if (idx > lastIdx) {
        out.push(text.slice(lastIdx, idx));
      }
      const matchedStr = match[0];
      const attIdx = tokenToAttIdx.get(matchedStr);
      if (attIdx !== undefined) {
        matchedIndices.add(attIdx);
        out.push(
          <PromptChip
            key={`c-${matchIdx}`}
            att={atts[attIdx]}
            client={client}
            threadId={threadId}
            onOpenFile={onOpenFile}
          />,
        );
      } else {
        const quoteLbl = match[1]?.trim() ?? '';
        const fuzzyIdx = atts.findIndex(
          (a, i) =>
            !matchedIndices.has(i) &&
            a.kind === 'quote' &&
            sanitizeQuoteLabel(a.label || a.content || '') === quoteLbl,
        );
        if (fuzzyIdx >= 0) {
          matchedIndices.add(fuzzyIdx);
          out.push(
            <PromptChip
              key={`c-${matchIdx}`}
              att={atts[fuzzyIdx]}
              client={client}
              threadId={threadId}
              onOpenFile={onOpenFile}
            />,
          );
        } else {
          out.push(<PromptChip key={`c-${matchIdx}`} fallbackQuoteLabel={quoteLbl} />);
        }
      }
      lastIdx = idx + matchedStr.length;
      matchIdx += 1;
    }

    if (lastIdx < text.length) {
      out.push(text.slice(lastIdx));
    }

    return {
      nodes: out,
      unmatched: atts.filter((_, idx) => !matchedIndices.has(idx)),
    };
  }, [attachments, client, onOpenFile, text, threadId]);

  const hasCopyableText = text.trim().length > 0;
  const imageAtts = useMemo(
    () => (attachments ?? EMPTY_ATTACHMENTS).filter((att) => att.kind === 'image'),
    [attachments],
  );
  const chipAtts = useMemo(
    () => unmatched.filter((att) => att.kind !== 'image'),
    [unmatched],
  );
  const showTextBubble = hasCopyableText || chipAtts.length > 0;

  const lightboxItems = useMemo<LightboxImageItem[]>(
    () =>
      imageAtts.map((att, idx) => {
        const meta = att.metadata as Record<string, unknown> | undefined;
        const previewSrc =
          typeof meta?.preview_data_url === 'string' &&
          meta.preview_data_url.startsWith('data:image/')
            ? meta.preview_data_url
            : undefined;
        const dataUrl =
          typeof meta?.data_url === 'string' && meta.data_url.startsWith('data:image/')
            ? meta.data_url
            : typeof att.content === 'string' && att.content.startsWith('data:image/')
              ? att.content
              : undefined;
        return {
          id: `${att.ref || idx}`,
          label: att.label || 'image',
          previewSrc: previewSrc || dataUrl,
          fullSrc: dataUrl,
          filePath: typeof meta?.path === 'string' ? meta.path : undefined,
          mimeType: typeof meta?.mime_type === 'string' ? meta.mime_type : undefined,
        };
      }),
    [imageAtts],
  );

  const flightStyleClass = cx(
    !handledFlightRef.current && 'tobi-bubble-in',
    flightPhase === 'hidden' && 'opacity-0',
    flightPhase === 'revealing' && 'opacity-100 transition-opacity duration-100 ease-out',
  );

  if (source === 'subagent_wakeup') {
    const isFailedWakeup = /^\[Subagent Failed\]/i.test(text);
    const summaryText =
      text.replace(/^\[(Subagent (?:Completed|Failed)|Subagents Finished)\]\s*/i, '').trim() ||
      text;
    return (
      <div
        data-block-id={blockId}
        data-prompt-source="subagent_wakeup"
        className={cx(
          'flex items-center gap-gutter-xs py-gutter-2xs text-on-surface-variant',
          highlighted && 'rounded-md bg-surface-container-low px-inset-sm',
        )}
      >
        <div className="h-px flex-1 bg-hairline/70" />
        <div className="inline-flex max-w-full items-center gap-gutter-xs rounded-full border border-hairline bg-surface-container-low/80 px-inset-sm py-gutter-2xs font-label text-label-sm text-on-surface-variant">
          <Icon
            name={isFailedWakeup ? 'error_outline' : 'smart_toy'}
            size={14}
            className={cx('shrink-0', isFailedWakeup ? 'text-status-error' : 'text-on-surface-variant')}
          />
          <span className="shrink-0">{t('stream.subagentWakeup')}</span>
          <span aria-hidden="true" className="text-outline">
            ·
          </span>
          <span className="min-w-0 truncate font-body text-body-sm text-on-surface">
            {summaryText}
          </span>
        </div>
        <div className="h-px flex-1 bg-hairline/70" />
      </div>
    );
  }

  return (
    <div
      data-turn-block-id={blockId}
      data-turn-id={turnId}
      onContextMenu={onContextMenu}
      className="group self-end first:mt-0 mt-2 flex max-w-[80%] min-w-0 flex-col items-end gap-2"
    >
      {lightboxItems.length > 0 && (
        <div
          ref={!showTextBubble ? bubbleRef : undefined}
          aria-label={t('mention.attachmentsLabel')}
          className={cx(
            'flex max-w-full flex-wrap justify-end gap-2',
            !showTextBubble && flightStyleClass,
          )}
        >
          {lightboxItems.map((img, idx) => {
            const thumbSrc = img.previewSrc || img.fullSrc;
            return (
              <button
                key={`${img.id}:${idx}`}
                type="button"
                aria-label={t('composer.imagePreview', { name: img.label })}
                onClick={() => setLightboxIndex(idx)}
                className="group/img relative h-24 w-24 shrink-0 cursor-zoom-in overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest shadow-sm transition-colors hover:border-outline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
              >
                {thumbSrc ? (
                  <img
                    src={thumbSrc}
                    alt={img.label}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <div className="flex h-full w-full items-center justify-center text-on-surface-variant">
                    <Icon name="image" size={20} />
                  </div>
                )}
              </button>
            );
          })}
        </div>
      )}

      {showTextBubble && (
        <div
          ref={bubbleRef}
          className={cx(
            flightStyleClass,
            'w-full min-w-0 overflow-hidden rounded-xl border border-hairline/70 bg-surface-container px-4 py-3',
            highlighted && 'ring-2 ring-status-running/45 transition-shadow duration-300',
          )}
        >
          {chipAtts.length > 0 && (
            <div
              aria-label={t('mention.attachmentsLabel')}
              className={cx('flex flex-wrap items-center gap-1', hasCopyableText && 'mb-2')}
            >
              {chipAtts.map((att, idx) => (
                <PromptChip
                  key={`${att.kind}:${att.ref}:${idx}`}
                  att={att}
                  client={client}
                  threadId={threadId}
                  onOpenFile={onOpenFile}
                />
              ))}
            </div>
          )}
          {hasCopyableText && (
            <p className="font-body text-body-lg text-on-surface selectable whitespace-pre-wrap [overflow-wrap:anywhere] leading-relaxed">
              {nodes}
            </p>
          )}
        </div>
      )}

      <ImageLightbox
        images={lightboxItems}
        activeIndex={lightboxIndex}
        onChangeIndex={setLightboxIndex}
        onClose={() => setLightboxIndex(null)}
        client={client}
        threadId={threadId}
      />

      {(hasCopyableText || (turnId && onRequestUndo)) && (
        <div className="flex items-center gap-1 px-1 opacity-0 transition-opacity duration-state-change group-hover:opacity-100 group-focus-within:opacity-100 tobi-touch-visible">
          {hasCopyableText && (
            <Tooltip label={copied ? t('common.copied') : t('common.copy')} side="bottom">
              <button
                type="button"
                aria-label={t('common.copy')}
                onClick={() => {
                  void navigator.clipboard?.writeText(text);
                  setCopied(true);
                  window.setTimeout(() => setCopied(false), 1500);
                }}
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
              >
                <Icon name={copied ? 'check' : 'content_copy'} size={14} />
              </button>
            </Tooltip>
          )}
          {turnId && onRequestUndo && (
            <Tooltip label={t('stream.undoToHere')} side="bottom">
              <button
                type="button"
                aria-label={t('stream.undoToHere')}
                onClick={() => onRequestUndo(turnId)}
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-error transition-colors hover:bg-error-container/70"
              >
                <Icon name="undo" size={14} />
              </button>
            </Tooltip>
          )}
        </div>
      )}
    </div>
  );
});
