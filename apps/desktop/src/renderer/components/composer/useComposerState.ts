/**
 * Local UI state, anchored popover positioning, and external draft/quote/focus
 * effects extracted from `Composer` so the main component stays concise.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { TurnAttachment } from '../../../rpc/protocol';
import type {
  ActiveMentionMatch,
  ActiveSlashMatch,
  InlineComposerEditorHandle,
} from '../InlineComposerEditor';
import type { MentionDrillState, MentionPaletteHandle } from '../MentionPalette';
import { useDismiss } from '../ui';
import { useAnchoredPopover } from './usePopoverPosition';

export interface UseComposerStateOptions {
  value: string;
  focusTrigger?: number;
  pendingQuote?: { nonce: number; text: string } | null;
  pendingDraft?: { nonce: number; text: string; attachments?: TurnAttachment[] } | null;
  telemetryOpen: boolean;
  onCloseTelemetry?: () => void;
}

/** Own popover states, DOM refs, and editor synchronization effects for `Composer`. */
export function useComposerState({
  value,
  focusTrigger,
  pendingQuote,
  pendingDraft,
  telemetryOpen,
  onCloseTelemetry,
}: UseComposerStateOptions) {
  const [tierOpen, setTierOpen] = useState(false);
  const [modeOpen, setModeOpen] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [panelProvider, setPanelProvider] = useState('');
  const [customModel, setCustomModel] = useState('');
  const [modelQuery, setModelQuery] = useState('');
  const [slashDismissed, setSlashDismissed] = useState(false);
  const [slashIndex, setSlashIndex] = useState(0);
  const [mentionDismissed, setMentionDismissed] = useState(false);
  const [mentionDrill, setMentionDrill] = useState<MentionDrillState | null>(null);
  const [mentionMatch, setMentionMatch] = useState<ActiveMentionMatch | null>(null);
  const [slashMatch, setSlashMatch] = useState<ActiveSlashMatch | null>(null);
  const slashQuery = slashMatch?.query ?? null;
  const slashAtStart = slashMatch?.atStart ?? true;
  const [attachments, setAttachments] = useState<TurnAttachment[]>([]);
  const [pendingImages, setPendingImages] = useState<TurnAttachment[]>([]);
  const [pendingFiles, setPendingFiles] = useState<TurnAttachment[]>([]);
  const [isDragOverImages, setIsDragOverImages] = useState(false);
  const [addCtxOpen, setAddCtxOpen] = useState(false);
  const [addCtxMode, setAddCtxMode] = useState<'root' | 'files' | 'folders'>('root');
  const [addCtxQuery, setAddCtxQuery] = useState('');

  const editorRef = useRef<InlineComposerEditorHandle>(null);
  const lastQuoteNonceRef = useRef(pendingQuote?.nonce ?? 0);
  const lastDraftNonceRef = useRef(pendingDraft?.nonce ?? 0);
  const slashItemRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const mentionPaletteRef = useRef<MentionPaletteHandle>(null);
  const tierRef = useDismiss(tierOpen, () => setTierOpen(false));
  const modeRef = useDismiss(modeOpen, () => setModeOpen(false));
  const telemetryRef = useDismiss(telemetryOpen, () => onCloseTelemetry?.());
  const addBtnRef = useRef<HTMLButtonElement>(null);
  const addPopoverRef = useRef<HTMLDivElement>(null);
  const modelTriggerRef = useRef<HTMLDivElement>(null);
  const modelPopoverRef = useRef<HTMLDivElement>(null);

  const dismissModelPopover = useCallback(() => {
    setModelOpen(false);
    setModelQuery('');
  }, []);
  const dismissAddCtxPopover = useCallback(() => setAddCtxOpen(false), []);

  const modelPopoverStyle = useAnchoredPopover({
    open: modelOpen,
    triggerRef: modelTriggerRef,
    popoverRef: modelPopoverRef,
    computeWidth: () => Math.min(500, Math.max(300, window.innerWidth - 24)),
    maxCapHeight: 360,
    minAboveToFlip: 260,
    minHeight: 180,
    onDismiss: dismissModelPopover,
  });

  const addPopoverStyle = useAnchoredPopover({
    open: addCtxOpen,
    triggerRef: addBtnRef,
    popoverRef: addPopoverRef,
    computeWidth: () => (addCtxMode === 'root' ? 228 : 340),
    maxCapHeight: addCtxMode === 'root' ? 280 : 340,
    minAboveToFlip: 220,
    minHeight: 160,
    onDismiss: dismissAddCtxPopover,
    extraDeps: [addCtxMode],
  });

  useEffect(() => {
    setSlashDismissed(false);
    setSlashIndex(0);
    setMentionDismissed(false);
  }, [value]);

  useEffect(() => {
    if (!pendingQuote || pendingQuote.nonce === lastQuoteNonceRef.current) return;
    lastQuoteNonceRef.current = pendingQuote.nonce;
    editorRef.current?.insertQuoteChip(pendingQuote.text);
  }, [pendingQuote]);

  useEffect(() => {
    if (!pendingDraft || pendingDraft.nonce === lastDraftNonceRef.current) return;
    lastDraftNonceRef.current = pendingDraft.nonce;
    editorRef.current?.restoreDraft(pendingDraft.text, pendingDraft.attachments);
  }, [pendingDraft]);

  useEffect(() => {
    if (focusTrigger && focusTrigger > 0) editorRef.current?.focus();
  }, [focusTrigger]);

  return {
    tierOpen,
    setTierOpen,
    modeOpen,
    setModeOpen,
    modelOpen,
    setModelOpen,
    panelProvider,
    setPanelProvider,
    customModel,
    setCustomModel,
    modelQuery,
    setModelQuery,
    slashDismissed,
    setSlashDismissed,
    slashIndex,
    setSlashIndex,
    mentionDismissed,
    setMentionDismissed,
    mentionDrill,
    setMentionDrill,
    mentionMatch,
    setMentionMatch,
    slashQuery,
    slashAtStart,
    slashMatch,
    setSlashMatch,
    attachments,
    setAttachments,
    pendingImages,
    setPendingImages,
    pendingFiles,
    setPendingFiles,
    isDragOverImages,
    setIsDragOverImages,
    addCtxOpen,
    setAddCtxOpen,
    addCtxMode,
    setAddCtxMode,
    addCtxQuery,
    setAddCtxQuery,
    editorRef,
    slashItemRefs,
    mentionPaletteRef,
    tierRef,
    modeRef,
    telemetryRef,
    addBtnRef,
    addPopoverRef,
    modelTriggerRef,
    modelPopoverRef,
    modelPopoverStyle,
    addPopoverStyle,
  };
}
