/**
 * InlineComposerEditor — Antigravity-style inline-chip contentEditable editor.
 *
 * `@` mentions and quoted excerpts live directly inline on the same text
 * baseline as typed prose. React never renders children inside the
 * `contentEditable` root so browser text editing, cursor movement, undo, and
 * CJK IME composition never collide with Virtual DOM reconciliation.
 */
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type { TurnAttachment } from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { cx, useExternalOverlayScrollbar } from './ui';
import {
  attachmentKey,
  buildChipDomElement,
  needsLeadingSpaceAtRange,
  sanitizeQuoteLabel,
  serializeEditorNodes,
  type ActiveMentionMatch,
  type ActiveSlashMatch,
  type SavedMentionSpan,
} from './composer/inlineChipDom';
import { SkillChipHoverCard } from './composer/SkillChipHoverCard';
import {
  detectEditorTriggers,
  insertChipAtDomRange,
  placeCaretAfterNode,
  populateDraftIntoRoot,
  resolveEditableRange,
} from './composer/inlineChipRestore';
import { useInlineEditorEvents } from './composer/useInlineEditorEvents';

export {
  attachmentKey,
  formatAttachmentToken,
  iconForMentionKind,
  sanitizeQuoteLabel,
  type ActiveMentionMatch,
  type ActiveSlashMatch,
} from './composer/inlineChipDom';

export interface InlineComposerEditorHandle {
  focus: () => void;
  clear: () => void;
  setText: (text: string) => void;
  insertText: (text: string, options?: { ensureLeadingSpace?: boolean }) => void;
  insertChip: (attachment: TurnAttachment, options?: { replaceActiveMention?: boolean }) => void;
  insertQuoteChip: (quotedText: string) => void;
  restoreDraft: (text: string, attachments?: TurnAttachment[]) => void;
  getSerialized: () => { text: string; attachments: TurnAttachment[] };
  getContentRect: () => DOMRect | null;
  replaceActiveMentionQuery: (attachment: TurnAttachment) => boolean;
  replaceActiveSlashQuery: (attachment: TurnAttachment) => boolean;
}

interface HoveredSkillChipState {
  chipEl: HTMLElement;
  anchorRect: DOMRect;
  name: string;
  description?: string;
  skillPath?: string;
}

interface Props {
  value: string;
  placeholder: string;
  disabled?: boolean;
  sendOnEnter?: boolean;
  className?: string;
  onChange: (text: string) => void;
  onAttachmentsChange?: (attachments: TurnAttachment[]) => void;
  onPasteImages?: (files: File[]) => void;
  onMentionMatchChange?: (match: ActiveMentionMatch | null) => void;
  onSlashQueryChange?: (query: string | null) => void;
  onSlashMatchChange?: (match: ActiveSlashMatch | null) => void;
  client?: TobiRpcClient;
  threadId?: string | null;
  onOpenFile?: (path: string) => void;
  onSubmit?: () => void;
  /** Return true if the parent handled the keydown (e.g. palette navigation). */
  onSpecialKeyDown?: (e: KeyboardEvent<HTMLDivElement>) => boolean;
}

let nextQuoteSeq = 0;

/** ContentEditable prompt input supporting inline mention/quote chips and CJK IME safety. */
export const InlineComposerEditor = forwardRef<InlineComposerEditorHandle, Props>(
  function InlineComposerEditor(
    {
      value,
      placeholder,
      disabled = false,
      sendOnEnter = true,
      className,
      onChange,
      onAttachmentsChange,
      onPasteImages,
      onMentionMatchChange,
      onSlashQueryChange,
      onSlashMatchChange,
      client,
      threadId,
      onOpenFile,
      onSubmit,
      onSpecialKeyDown,
    },
    ref,
  ) {
    const { t } = useI18n();
    const editorRef = useRef<HTMLDivElement | null>(null);
    const { wake: wakeScrollbar, layerNode: scrollbarLayer } = useExternalOverlayScrollbar(
      editorRef,
      'compact',
    );
    const chipMapRef = useRef(new WeakMap<HTMLElement, TurnAttachment>());
    const chipByIdRef = useRef(new Map<string, TurnAttachment>());
    const savedRangeRef = useRef<Range | null>(null);
    const activeMentionRef = useRef<SavedMentionSpan | null>(null);
    const activeSlashRef = useRef<SavedMentionSpan | null>(null);
    const isComposingRef = useRef(false);
    // Start at '' so remounting with a persisted draft in `value` hydrates the DOM.
    const lastEmittedTextRef = useRef('');
    const [isEmpty, setIsEmpty] = useState(value.length === 0);
    const [hoveredSkill, setHoveredSkill] = useState<HoveredSkillChipState | null>(null);
    const hoverCloseTimerRef = useRef<number | null>(null);

    const cancelHoverClose = useCallback(() => {
      if (hoverCloseTimerRef.current !== null) {
        window.clearTimeout(hoverCloseTimerRef.current);
        hoverCloseTimerRef.current = null;
      }
    }, []);

    const scheduleHoverClose = useCallback(() => {
      cancelHoverClose();
      hoverCloseTimerRef.current = window.setTimeout(() => {
        hoverCloseTimerRef.current = null;
        setHoveredSkill(null);
      }, 140);
    }, [cancelHoverClose]);

    useEffect(() => () => cancelHoverClose(), [cancelHoverClose]);

    const saveRange = useCallback((r: Range) => {
      savedRangeRef.current = r;
    }, []);

    const resolveAttachment = useCallback((el: HTMLElement): TurnAttachment | undefined => {
      const direct = chipMapRef.current.get(el);
      if (direct) return direct;
      const chipId = el.dataset.chipId;
      return chipId ? chipByIdRef.current.get(chipId) : undefined;
    }, []);

    const updateTriggers = useCallback(
      (serializedText: string, attachmentCount: number) => {
        const root = editorRef.current;
        if (!root || isComposingRef.current) return;
        const detected = detectEditorTriggers(root, serializedText, attachmentCount);
        activeMentionRef.current = detected.mentionSpan;
        activeSlashRef.current = detected.slashSpan;
        onSlashQueryChange?.(detected.slashQuery);
        onSlashMatchChange?.(
          detected.slashQuery !== null
            ? { query: detected.slashQuery, atStart: detected.slashAtStart }
            : null,
        );
        onMentionMatchChange?.(detected.mentionMatch);
      },
      [onMentionMatchChange, onSlashMatchChange, onSlashQueryChange],
    );

    const syncFromDom = useCallback(
      (detectTriggers = true) => {
        const root = editorRef.current;
        if (!root) return;
        const { text, attachments } = serializeEditorNodes(root, resolveAttachment);
        lastEmittedTextRef.current = text;
        setIsEmpty(text.length === 0 && attachments.length === 0);
        onChange(text);
        onAttachmentsChange?.(attachments);
        if (detectTriggers) updateTriggers(text, attachments.length);
      },
      [onAttachmentsChange, onChange, resolveAttachment, updateTriggers],
    );

    const removeChipElement = useCallback(
      (chipEl: HTMLElement) => {
        const root = editorRef.current;
        if (!root || !root.contains(chipEl)) return;
        cancelHoverClose();
        setHoveredSkill((prev) => (prev?.chipEl === chipEl ? null : prev));
        const parent = chipEl.parentNode;
        if (!parent) return;

        const idx = Array.from(parent.childNodes).indexOf(chipEl);
        parent.removeChild(chipEl);

        if (document.activeElement === root) {
          const sel = window.getSelection();
          if (sel) {
            const range = document.createRange();
            range.setStart(parent, Math.min(idx, parent.childNodes.length));
            range.collapse(true);
            sel.removeAllRanges();
            sel.addRange(range);
            savedRangeRef.current = range.cloneRange();
          }
        }
        syncFromDom(true);
      },
      [syncFromDom],
    );

    const createChipElement = useCallback(
      (att: TurnAttachment): HTMLElement => {
        const chipId = `${attachmentKey(att)}::${Math.random().toString(36).slice(2, 8)}`;
        const displayLabel = att.label || att.ref;
        const preview = att.content ? sanitizeQuoteLabel(att.content, 120) : att.ref || displayLabel;
        const chip = buildChipDomElement(
          att,
          chipId,
          t('mention.quotePrefix'),
          t('mention.quoteChipTitle', { preview }),
          t('mention.removeAttachment', { label: displayLabel }),
          removeChipElement,
        );
        chipMapRef.current.set(chip, att);
        chipByIdRef.current.set(chipId, att);
        return chip;
      },
      [removeChipElement, t],
    );

    const insertChipWithCleanup = useCallback(
      (att: TurnAttachment, targetRange: Range | null, leadingSpace: boolean) => {
        const root = editorRef.current;
        if (!root) return;
        insertChipAtDomRange(root, createChipElement(att), targetRange, leadingSpace, saveRange);
        activeMentionRef.current = null;
        activeSlashRef.current = null;
        onMentionMatchChange?.(null);
        onSlashQueryChange?.(null);
        onSlashMatchChange?.(null);
        syncFromDom(false);
      },
      [
        createChipElement,
        onMentionMatchChange,
        onSlashMatchChange,
        onSlashQueryChange,
        saveRange,
        syncFromDom,
      ],
    );

    const replaceActiveMentionQuery = useCallback(
      (att: TurnAttachment): boolean => {
        const root = editorRef.current;
        const active = activeMentionRef.current;
        if (!root || !active || !root.contains(active.node)) return false;

        const range = document.createRange();
        const maxLen = (active.node.nodeValue ?? '').length;
        range.setStart(active.node, Math.min(active.startOffset, maxLen));
        range.setEnd(active.node, Math.min(active.endOffset, maxLen));
        insertChipWithCleanup(att, range, false);
        return true;
      },
      [insertChipWithCleanup],
    );

    const replaceActiveSlashQuery = useCallback(
      (att: TurnAttachment): boolean => {
        const root = editorRef.current;
        const active = activeSlashRef.current;
        if (!root || !active || !root.contains(active.node)) return false;

        const range = document.createRange();
        const maxLen = (active.node.nodeValue ?? '').length;
        range.setStart(active.node, Math.min(active.startOffset, maxLen));
        range.setEnd(active.node, Math.min(active.endOffset, maxLen));
        insertChipWithCleanup(att, range, false);
        return true;
      },
      [insertChipWithCleanup],
    );

    const insertChip = useCallback(
      (att: TurnAttachment, options?: { replaceActiveMention?: boolean }) => {
        if (options?.replaceActiveMention !== false && activeMentionRef.current) {
          if (replaceActiveMentionQuery(att)) return;
        }
        const root = editorRef.current;
        if (!root) return;
        insertChipWithCleanup(att, resolveEditableRange(root, savedRangeRef.current), true);
      },
      [insertChipWithCleanup, replaceActiveMentionQuery],
    );

    const insertQuoteChip = useCallback(
      (quotedText: string) => {
        const clean = quotedText.trim();
        if (!clean) return;
        nextQuoteSeq += 1;
        const att: TurnAttachment = {
          kind: 'quote',
          ref: `quote:${Date.now()}:${nextQuoteSeq}`,
          label: sanitizeQuoteLabel(clean) || 'Quote',
          content: clean,
          icon: 'format_quote',
        };
        const root = editorRef.current;
        if (!root) return;
        insertChipWithCleanup(att, resolveEditableRange(root, savedRangeRef.current), true);
      },
      [insertChipWithCleanup],
    );

    const insertText = useCallback(
      (text: string, options?: { ensureLeadingSpace?: boolean }) => {
        const root = editorRef.current;
        if (!root) return;
        const range = resolveEditableRange(root, savedRangeRef.current);
        range.deleteContents();
        const toInsert =
          options?.ensureLeadingSpace && needsLeadingSpaceAtRange(root, range) ? ` ${text}` : text;
        const tn = document.createTextNode(toInsert);
        range.insertNode(tn);
        root.focus();
        placeCaretAfterNode(tn, saveRange);
        syncFromDom(true);
      },
      [saveRange, syncFromDom],
    );

    const restoreDraft = useCallback(
      (text: string, draftAttachments?: TurnAttachment[]) => {
        const root = editorRef.current;
        if (!root) return;
        savedRangeRef.current = null;
        activeMentionRef.current = null;
        activeSlashRef.current = null;
        if (!draftAttachments || draftAttachments.length === 0) {
          root.textContent = text;
          lastEmittedTextRef.current = text;
          setIsEmpty(text.length === 0);
          root.focus();
          if (root.lastChild) placeCaretAfterNode(root.lastChild, saveRange);
          onMentionMatchChange?.(null);
          onAttachmentsChange?.([]);
          onChange(text);
          updateTriggers(text, text.length);
          return;
        }
        populateDraftIntoRoot(root, text, draftAttachments, createChipElement, saveRange);
        onMentionMatchChange?.(null);
        syncFromDom(false);
      },
      [
        createChipElement,
        onAttachmentsChange,
        onChange,
        onMentionMatchChange,
        saveRange,
        syncFromDom,
        updateTriggers,
      ],
    );

    const events = useInlineEditorEvents({
      value,
      sendOnEnter,
      editorRef,
      savedRangeRef,
      activeMentionRef,
      activeSlashRef,
      isComposingRef,
      lastEmittedTextRef,
      setIsEmpty,
      resolveAttachment,
      removeChipElement,
      saveRange,
      syncFromDom,
      updateTriggers,
      onChange,
      onAttachmentsChange,
      onPasteImages,
      onMentionMatchChange,
      onSlashQueryChange,
      onSlashMatchChange,
      onSubmit,
      onSpecialKeyDown,
    });

    const handleEditorMouseOver = useCallback(
      (e: ReactMouseEvent<HTMLDivElement>) => {
        const target = e.target as HTMLElement | null;
        const chipEl = target?.closest?.('[data-tobi-chip="true"][data-chip-kind="skill"]') as
          | HTMLElement
          | null;
        if (!chipEl) return;
        const att = resolveAttachment(chipEl);
        if (!att || att.kind !== 'skill') return;
        cancelHoverClose();
        const meta = att.metadata as Record<string, unknown> | undefined;
        setHoveredSkill({
          chipEl,
          anchorRect: chipEl.getBoundingClientRect(),
          name: att.label || att.ref,
          description: typeof meta?.description === 'string' ? meta.description : undefined,
          skillPath: typeof meta?.path === 'string' ? meta.path : undefined,
        });
      },
      [cancelHoverClose, resolveAttachment],
    );

    const handleEditorMouseOut = useCallback(
      (e: ReactMouseEvent<HTMLDivElement>) => {
        const target = e.target as HTMLElement | null;
        const chipEl = target?.closest?.('[data-tobi-chip="true"][data-chip-kind="skill"]') as
          | HTMLElement
          | null;
        if (!chipEl) return;
        const related = e.relatedTarget as Node | null;
        if (related && chipEl.contains(related)) return;
        scheduleHoverClose();
      },
      [scheduleHoverClose],
    );

    useImperativeHandle(
      ref,
      () => ({
        focus: () => {
          const root = editorRef.current;
          if (!root) return;
          root.focus();
          if (savedRangeRef.current && root.contains(savedRangeRef.current.commonAncestorContainer)) {
            const sel = window.getSelection();
            if (sel) {
              sel.removeAllRanges();
              sel.addRange(savedRangeRef.current);
            }
          }
        },
        clear: () => {
          cancelHoverClose();
          setHoveredSkill(null);
          events.clearEditorDom();
          onChange('');
        },
        setText: events.setText,
        insertText,
        insertChip,
        insertQuoteChip,
        restoreDraft,
        getSerialized: () => {
          const root = editorRef.current;
          return root ? serializeEditorNodes(root, resolveAttachment) : { text: '', attachments: [] };
        },
        getContentRect: () => {
          const root = editorRef.current;
          if (!root) return null;
          const rootRect = root.getBoundingClientRect();
          if (root.childNodes.length === 0) return rootRect;
          const range = document.createRange();
          range.selectNodeContents(root);
          const contentRect = range.getBoundingClientRect();
          if (contentRect.width <= 0 && contentRect.height <= 0) {
            return rootRect;
          }
          const left = Math.max(rootRect.left, contentRect.left);
          const top = Math.max(rootRect.top, contentRect.top);
          const right = Math.min(rootRect.right, contentRect.right);
          const bottom = Math.min(rootRect.bottom, contentRect.bottom);
          if (right <= left || bottom <= top) {
            return rootRect;
          }
          return new DOMRect(left, top, right - left, bottom - top);
        },
        replaceActiveMentionQuery,
        replaceActiveSlashQuery,
      }),
      [
        cancelHoverClose,
        events,
        insertChip,
        insertQuoteChip,
        insertText,
        onChange,
        replaceActiveMentionQuery,
        replaceActiveSlashQuery,
        resolveAttachment,
        restoreDraft,
      ],
    );

    return (
      <div
        className={cx('relative w-full', className)}
        onMouseOver={handleEditorMouseOver}
        onMouseOut={handleEditorMouseOut}
      >
        <div
          aria-hidden="true"
          className={cx(
            'pointer-events-none select-none absolute inset-0 font-body text-body-md text-on-surface-variant/75 leading-relaxed truncate',
            !isEmpty && 'hidden',
          )}
        >
          {placeholder}
        </div>
        <div
          ref={editorRef}
          contentEditable={!disabled}
          role="textbox"
          aria-multiline="true"
          aria-label={placeholder}
          aria-disabled={disabled}
          suppressContentEditableWarning
          spellCheck
          onInput={events.handleInput}
          onKeyDown={events.handleKeyDown}
          onKeyUp={events.handleKeyUpAndMouseUp}
          onMouseUp={events.handleKeyUpAndMouseUp}
          onBlur={events.saveSelectionIfInside}
          onPaste={events.handlePaste}
          onCompositionStart={events.handleCompositionStart}
          onCompositionUpdate={events.handleCompositionUpdate}
          onCompositionEnd={events.handleCompositionEnd}
          onScroll={wakeScrollbar}
          className={cx(
            'tobi-inline-editor tobi-scroll-viewport w-full min-h-[56px] max-h-48 overflow-y-auto bg-transparent pr-inset-md font-body text-body-md text-on-surface leading-relaxed focus:outline-none',
            disabled && 'opacity-60 cursor-not-allowed',
          )}
        />
        {scrollbarLayer}
        {hoveredSkill && (
          <SkillChipHoverCard
            name={hoveredSkill.name}
            description={hoveredSkill.description}
            skillPath={hoveredSkill.skillPath}
            anchorRect={hoveredSkill.anchorRect}
            client={client}
            threadId={threadId}
            onOpenFile={onOpenFile}
            onClose={() => {
              cancelHoverClose();
              setHoveredSkill(null);
            }}
            onMouseEnter={cancelHoverClose}
            onMouseLeave={scheduleHoverClose}
          />
        )}
      </div>
    );
  },
);
