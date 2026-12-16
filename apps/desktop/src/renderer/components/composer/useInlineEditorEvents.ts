/**
 * DOM event handlers, IME composition tracking, and value synchronization hooks
 * for `InlineComposerEditor`.
 */
import {
  useCallback,
  useEffect,
  type ClipboardEvent,
  type CompositionEvent,
  type KeyboardEvent,
  type MutableRefObject,
} from 'react';
import type { TurnAttachment } from '../../../rpc/protocol';
import {
  findAdjacentChipNode,
  serializeEditorNodes,
  type ActiveMentionMatch,
  type ActiveSlashMatch,
  type SavedMentionSpan,
} from './inlineChipDom';
import {
  detectEditorTriggers,
  insertNewlineIntoRoot,
  pastePlainTextIntoRoot,
  placeCaretAfterNode,
} from './inlineChipRestore';
import { extractClipboardImages } from './imagePaste';

export interface UseInlineEditorEventsOptions {
  value: string;
  sendOnEnter: boolean;
  editorRef: MutableRefObject<HTMLDivElement | null>;
  savedRangeRef: MutableRefObject<Range | null>;
  activeMentionRef: MutableRefObject<SavedMentionSpan | null>;
  activeSlashRef: MutableRefObject<SavedMentionSpan | null>;
  isComposingRef: MutableRefObject<boolean>;
  lastEmittedTextRef: MutableRefObject<string>;
  setIsEmpty: (empty: boolean) => void;
  resolveAttachment: (el: HTMLElement) => TurnAttachment | undefined;
  removeChipElement: (chipEl: HTMLElement) => void;
  saveRange: (range: Range) => void;
  syncFromDom: (detectTriggers?: boolean) => void;
  updateTriggers: (serializedText: string, attachmentCount: number) => void;
  onChange: (text: string) => void;
  onAttachmentsChange?: (attachments: TurnAttachment[]) => void;
  onPasteImages?: (files: File[]) => void;
  onMentionMatchChange?: (match: ActiveMentionMatch | null) => void;
  onSlashQueryChange?: (query: string | null) => void;
  onSlashMatchChange?: (match: ActiveSlashMatch | null) => void;
  onSubmit?: () => void;
  onSpecialKeyDown?: (e: KeyboardEvent<HTMLDivElement>) => boolean;
}

/** Manage DOM input, IME composition, paste, keyboard navigation, and sync effects. */
export function useInlineEditorEvents({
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
}: UseInlineEditorEventsOptions) {
  const saveSelectionIfInside = useCallback(() => {
    const root = editorRef.current;
    if (!root) return;
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0);
    if (root.contains(range.commonAncestorContainer)) {
      savedRangeRef.current = range.cloneRange();
    }
  }, [editorRef, savedRangeRef]);

  const clearEditorDom = useCallback(() => {
    const root = editorRef.current;
    if (!root) return;
    root.textContent = '';
    savedRangeRef.current = null;
    activeMentionRef.current = null;
    activeSlashRef.current = null;
    lastEmittedTextRef.current = '';
    setIsEmpty(true);
    onMentionMatchChange?.(null);
    onSlashQueryChange?.(null);
    onSlashMatchChange?.(null);
    onAttachmentsChange?.([]);
  }, [
    activeMentionRef,
    activeSlashRef,
    editorRef,
    lastEmittedTextRef,
    onAttachmentsChange,
    onMentionMatchChange,
    onSlashMatchChange,
    onSlashQueryChange,
    savedRangeRef,
    setIsEmpty,
  ]);

  const setPlainTextDom = useCallback(
    (text: string) => {
      const root = editorRef.current;
      if (!root) return;
      root.textContent = text;
      lastEmittedTextRef.current = text;
      setIsEmpty(text.length === 0);
      if (text.length > 0 && root.firstChild) placeCaretAfterNode(root.firstChild, saveRange);
      updateTriggers(text, 0);
    },
    [editorRef, lastEmittedTextRef, saveRange, setIsEmpty, updateTriggers],
  );

  useEffect(() => {
    if (isComposingRef.current || value === lastEmittedTextRef.current) return;
    if (value === '') clearEditorDom();
    else setPlainTextDom(value);
  }, [clearEditorDom, isComposingRef, lastEmittedTextRef, setPlainTextDom, value]);

  useEffect(() => {
    document.addEventListener('selectionchange', saveSelectionIfInside);
    return () => document.removeEventListener('selectionchange', saveSelectionIfInside);
  }, [saveSelectionIfInside]);

  const updateEmptyFromDom = useCallback(() => {
    const root = editorRef.current;
    if (!root) return;
    const { text, attachments } = serializeEditorNodes(root, resolveAttachment);
    setIsEmpty(text.length === 0 && attachments.length === 0);
  }, [editorRef, resolveAttachment, setIsEmpty]);

  const handleInput = useCallback(() => {
    if (isComposingRef.current) {
      updateEmptyFromDom();
      return;
    }
    saveSelectionIfInside();
    syncFromDom(true);
  }, [isComposingRef, saveSelectionIfInside, syncFromDom, updateEmptyFromDom]);

  const handleCompositionStart = useCallback(
    (e: CompositionEvent<HTMLDivElement>) => {
      isComposingRef.current = true;
      if (e.data && e.data.length > 0) setIsEmpty(false);
      else updateEmptyFromDom();
    },
    [isComposingRef, setIsEmpty, updateEmptyFromDom],
  );

  const handleCompositionUpdate = useCallback(
    (e: CompositionEvent<HTMLDivElement>) => {
      if (e.data && e.data.length > 0) setIsEmpty(false);
      else updateEmptyFromDom();
    },
    [setIsEmpty, updateEmptyFromDom],
  );

  const handleCompositionEnd = useCallback(() => {
    isComposingRef.current = false;
    saveSelectionIfInside();
    syncFromDom(true);
  }, [isComposingRef, saveSelectionIfInside, syncFromDom]);

  const handlePaste = useCallback(
    (e: ClipboardEvent<HTMLDivElement>) => {
      const images = extractClipboardImages(e.clipboardData);
      const plain = e.clipboardData.getData('text/plain');
      if (images.length > 0 || plain) {
        e.preventDefault();
      }
      if (images.length > 0) {
        e.stopPropagation();
        onPasteImages?.(images);
      }
      const root = editorRef.current;
      if (plain && root) {
        pastePlainTextIntoRoot(root, plain, saveRange);
        saveSelectionIfInside();
        syncFromDom(true);
      }
    },
    [editorRef, onPasteImages, saveRange, saveSelectionIfInside, syncFromDom],
  );

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLDivElement>) => {
      if (isComposingRef.current || e.nativeEvent.isComposing || e.keyCode === 229) return;
      if (onSpecialKeyDown?.(e)) return;

      const root = editorRef.current;
      if (root && (e.key === 'Backspace' || e.key === 'Delete')) {
        const chip = findAdjacentChipNode(root, e.key === 'Backspace' ? 'backward' : 'forward');
        if (chip) {
          e.preventDefault();
          removeChipElement(chip);
          return;
        }
      }

      if (e.key === 'Enter') {
        e.preventDefault();
        const submit = sendOnEnter
          ? !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey
          : e.ctrlKey || e.metaKey;
        if (submit) {
          onSubmit?.();
        } else if (root) {
          insertNewlineIntoRoot(root, saveRange);
          syncFromDom(true);
        }
      }
    },
    [
      editorRef,
      isComposingRef,
      onSpecialKeyDown,
      onSubmit,
      removeChipElement,
      saveRange,
      sendOnEnter,
      syncFromDom,
    ],
  );

  const handleKeyUpAndMouseUp = useCallback(() => {
    if (isComposingRef.current) return;
    const root = editorRef.current;
    if (!root) return;
    saveSelectionIfInside();
    const { text, attachments } = serializeEditorNodes(root, resolveAttachment);
    const detected = detectEditorTriggers(root, text, attachments.length);
    activeMentionRef.current = detected.mentionSpan;
    activeSlashRef.current = detected.slashSpan;
    onSlashQueryChange?.(detected.slashQuery);
    onSlashMatchChange?.(
      detected.slashQuery !== null
        ? { query: detected.slashQuery, atStart: detected.slashAtStart }
        : null,
    );
    onMentionMatchChange?.(detected.mentionMatch);
  }, [
    activeMentionRef,
    activeSlashRef,
    editorRef,
    isComposingRef,
    onMentionMatchChange,
    onSlashMatchChange,
    onSlashQueryChange,
    resolveAttachment,
    saveSelectionIfInside,
  ]);

  const setText = useCallback(
    (text: string) => {
      setPlainTextDom(text);
      onChange(text);
      onAttachmentsChange?.([]);
    },
    [onAttachmentsChange, onChange, setPlainTextDom],
  );

  return {
    clearEditorDom,
    setText,
    saveSelectionIfInside,
    handleInput,
    handleCompositionStart,
    handleCompositionUpdate,
    handleCompositionEnd,
    handlePaste,
    handleKeyDown,
    handleKeyUpAndMouseUp,
  };
}
