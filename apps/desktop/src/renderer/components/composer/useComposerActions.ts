/**
 * useComposerActions — workspace context entry loading, slash/mention filtering,
 * and keyboard/submit handlers for `Composer`.
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type KeyboardEvent,
  type MutableRefObject,
  type RefObject,
  type SetStateAction,
} from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { CommandDescriptor, FsEntry, TurnAttachment } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { COMMAND_ARG_HINT, filterDesktopSlashCommands } from '../CommandPalette';
import type { ActiveMentionMatch, InlineComposerEditorHandle } from '../InlineComposerEditor';
import type { MentionDrillState, MentionPaletteHandle } from '../MentionPalette';
import { launchMessageFlight, useFeedback } from '../ui';
import {
  FileValidationError,
  MAX_PENDING_FILES,
  fileToTurnAttachment,
} from './fileDrop';
import {
  ImageValidationError,
  MAX_PENDING_IMAGES,
  fileToImageAttachment,
} from './imagePaste';

export interface UseComposerActionsParams {
  client?: TobiRpcClient;
  threadId?: string | null;
  workspaceRoot?: string | null;
  value: string;
  disabled: boolean;
  running: boolean;
  commands: CommandDescriptor[];
  hasActiveThread: boolean;
  attachments: TurnAttachment[];
  setAttachments: Dispatch<SetStateAction<TurnAttachment[]>>;
  pendingImages: TurnAttachment[];
  setPendingImages: Dispatch<SetStateAction<TurnAttachment[]>>;
  pendingFiles: TurnAttachment[];
  setPendingFiles: Dispatch<SetStateAction<TurnAttachment[]>>;
  slashDismissed: boolean;
  setSlashDismissed: Dispatch<SetStateAction<boolean>>;
  slashIndex: number;
  setSlashIndex: Dispatch<SetStateAction<number>>;
  slashQuery: string | null;
  slashAtStart: boolean;
  mentionDismissed: boolean;
  setMentionDismissed: Dispatch<SetStateAction<boolean>>;
  setMentionDrill: Dispatch<SetStateAction<MentionDrillState | null>>;
  mentionMatch: ActiveMentionMatch | null;
  addCtxMode: 'root' | 'files' | 'folders';
  addCtxQuery: string;
  setAddCtxOpen: Dispatch<SetStateAction<boolean>>;
  setAddCtxQuery: Dispatch<SetStateAction<string>>;
  editorRef: RefObject<InlineComposerEditorHandle | null>;
  slashItemRefs: MutableRefObject<(HTMLButtonElement | null)[]>;
  mentionPaletteRef: RefObject<MentionPaletteHandle | null>;
  onChange: (next: string) => void;
  onSend: (attachments?: TurnAttachment[], promptText?: string) => void;
  onQueueMessage?: (text: string, attachments?: TurnAttachment[]) => void;
  onRunSlashCommand?: (rawInput: string) => void;
}

/** Manage Composer context picker queries, slash commands, mentions, and submission. */
export function useComposerActions({
  client,
  threadId,
  workspaceRoot,
  value,
  disabled,
  running,
  commands,
  hasActiveThread,
  attachments,
  setAttachments,
  pendingImages,
  setPendingImages,
  pendingFiles,
  setPendingFiles,
  slashDismissed,
  setSlashDismissed,
  slashIndex,
  setSlashIndex,
  slashQuery,
  slashAtStart,
  mentionDismissed,
  setMentionDismissed,
  setMentionDrill,
  mentionMatch,
  addCtxMode,
  addCtxQuery,
  setAddCtxOpen,
  setAddCtxQuery,
  editorRef,
  slashItemRefs,
  mentionPaletteRef,
  onChange,
  onSend,
  onQueueMessage,
  onRunSlashCommand,
}: UseComposerActionsParams) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [ctxEntries, setCtxEntries] = useState<FsEntry[]>([]);
  const [ctxLoading, setCtxLoading] = useState(false);
  const [ctxError, setCtxError] = useState<string | null>(null);
  const ctxLoadedKeyRef = useRef<string | null>(null);

  const ctxScopeKey = `${threadId ?? ''}::${workspaceRoot ?? ''}`;

  const loadCtxEntries = useCallback(
    async (force = false) => {
      if (!client || (!threadId && !workspaceRoot)) {
        setCtxEntries([]);
        return;
      }
      if (!force && ctxLoadedKeyRef.current === ctxScopeKey && ctxEntries.length > 0) {
        return;
      }
      setCtxLoading(true);
      setCtxError(null);
      try {
        const res = await client.call('fs.list', {
          thread_id: threadId || undefined,
          workspace_root: !threadId ? workspaceRoot || undefined : undefined,
          max_depth: 4,
          include_hidden: false,
          max_entries: 600,
        });
        const list = Array.isArray(res.entries) ? res.entries : [];
        setCtxEntries(list);
        ctxLoadedKeyRef.current = ctxScopeKey;
      } catch (e) {
        setCtxError(e instanceof Error ? e.message : String(e));
        setCtxEntries([]);
      } finally {
        setCtxLoading(false);
      }
    },
    [client, ctxEntries.length, ctxScopeKey, threadId, workspaceRoot],
  );

  useEffect(() => {
    ctxLoadedKeyRef.current = null;
    setCtxEntries([]);
  }, [ctxScopeKey]);

  const visibleCommands = useMemo(() => filterDesktopSlashCommands(commands), [commands]);
  const filteredCommands = useMemo(() => {
    if (disabled || slashDismissed || slashQuery === null) return [];
    const pool = slashAtStart
      ? visibleCommands
      : visibleCommands.filter((c) => c.category === 'skill');
    const q = slashQuery.toLowerCase();
    const matches = !q
      ? pool
      : pool.filter(
          (c) =>
            c.name.toLowerCase().includes(q) ||
            c.aliases.some((a) => a.toLowerCase().includes(q)) ||
            c.description.toLowerCase().includes(q),
        );
    return [...matches].sort((a, b) => {
      const aSkill = a.category === 'skill';
      const bSkill = b.category === 'skill';
      if (aSkill !== bSkill) return aSkill ? 1 : -1;
      if (!hasActiveThread && a.scope !== b.scope) {
        return a.scope === 'global' ? -1 : 1;
      }
      if (q) {
        const aPrefix =
          a.name.toLowerCase().startsWith(q) ||
          a.aliases.some((al) => al.toLowerCase().startsWith(q));
        const bPrefix =
          b.name.toLowerCase().startsWith(q) ||
          b.aliases.some((al) => al.toLowerCase().startsWith(q));
        if (aPrefix !== bPrefix) return aPrefix ? -1 : 1;
      }
      return 0;
    });
  }, [disabled, hasActiveThread, slashAtStart, slashDismissed, slashQuery, visibleCommands]);
  const slashOpen =
    !disabled &&
    !slashDismissed &&
    slashQuery !== null &&
    (slashAtStart ? visibleCommands.length > 0 : filteredCommands.length > 0);
  const mentionOpen = Boolean(!disabled && !slashOpen && !mentionDismissed && mentionMatch && client);
  const mentionQuery = mentionMatch?.query ?? '';

  useEffect(() => {
    if (!mentionOpen) {
      setMentionDrill(null);
      return;
    }
    if (client && (threadId || workspaceRoot)) {
      void loadCtxEntries(false);
    }
  }, [client, loadCtxEntries, mentionOpen, setMentionDrill, threadId, workspaceRoot]);

  const handleSelectMentionAttachment = useCallback(
    (att: TurnAttachment) => {
      setMentionDrill(null);
      setMentionDismissed(true);
      editorRef.current?.insertChip(att, { replaceActiveMention: true });
      requestAnimationFrame(() => editorRef.current?.focus());
    },
    [editorRef, setMentionDismissed, setMentionDrill],
  );

  const insertMention = useCallback(
    (relPath: string, isDir = false) => {
      const refVal = `${relPath}${isDir ? '/' : ''}`;
      setAddCtxOpen(false);
      setAddCtxQuery('');
      setMentionDrill(null);
      setMentionDismissed(true);
      editorRef.current?.insertChip(
        {
          kind: 'file',
          ref: refVal,
          label: refVal,
          icon: isDir ? 'folder' : 'description',
        },
        { replaceActiveMention: true },
      );
      requestAnimationFrame(() => editorRef.current?.focus());
    },
    [editorRef, setAddCtxOpen, setAddCtxQuery, setMentionDismissed, setMentionDrill],
  );

  const filteredPickerEntries = useMemo(() => {
    if (addCtxMode === 'root') return [];
    const wantKind = addCtxMode === 'folders' ? 'dir' : 'file';
    const q = addCtxQuery.trim().toLowerCase();
    return ctxEntries
      .filter((e) => e.kind === wantKind)
      .filter(
        (e) =>
          !q ||
          e.rel_path.toLowerCase().includes(q) ||
          e.name.toLowerCase().includes(q),
      )
      .slice(0, 120);
  }, [addCtxMode, addCtxQuery, ctxEntries]);

  const clampedSlashIndex =
    filteredCommands.length > 0 ? Math.min(slashIndex, filteredCommands.length - 1) : 0;

  useEffect(() => {
    if (!slashOpen) return;
    slashItemRefs.current[clampedSlashIndex]?.scrollIntoView({ block: 'nearest' });
  }, [clampedSlashIndex, slashItemRefs, slashOpen]);

  const selectSlashCommand = useCallback(
    (cmd: CommandDescriptor) => {
      if (cmd.category === 'skill') {
        const skillAtt: TurnAttachment = {
          kind: 'skill',
          ref: cmd.name,
          label: cmd.name,
          icon: 'auto_stories',
          metadata: {
            ...(cmd.skill_path ? { path: cmd.skill_path } : {}),
            ...(cmd.description ? { description: cmd.description } : {}),
          },
        };
        const replaced = editorRef.current?.replaceActiveSlashQuery(skillAtt) ?? false;
        if (!replaced) {
          editorRef.current?.clear();
          editorRef.current?.insertChip(skillAtt, { replaceActiveMention: false });
        }
        setSlashDismissed(false);
        requestAnimationFrame(() => editorRef.current?.focus());
        return;
      }
      if (Object.prototype.hasOwnProperty.call(COMMAND_ARG_HINT, cmd.name)) {
        const next = `/${cmd.name} `;
        editorRef.current?.setText(next);
        onChange(next);
        editorRef.current?.focus();
        return;
      }
      editorRef.current?.clear();
      onChange('');
      if (onRunSlashCommand) onRunSlashCommand(`/${cmd.name}`);
      else onSend();
    },
    [editorRef, onChange, onRunSlashCommand, onSend, setSlashDismissed],
  );

  const handleAddImages = useCallback(
    async (files: File[]) => {
      if (files.length === 0 || disabled) return;
      const remaining = Math.max(0, MAX_PENDING_IMAGES - pendingImages.length);
      if (remaining === 0) {
        toast(t('composer.imageLimitReached'), { tone: 'error' });
        return;
      }
      if (files.length > remaining) {
        toast(t('composer.imageLimitReached'), { tone: 'error' });
      }
      const nextSlice = files.slice(0, remaining);
      const added: TurnAttachment[] = [];
      for (const file of nextSlice) {
        try {
          added.push(await fileToImageAttachment(file));
        } catch (err) {
          if (err instanceof ImageValidationError) {
            toast(
              t(err.code === 'too_large' ? 'composer.imageTooLarge' : 'composer.imageUnsupported', {
                name: err.fileName,
              }),
              { tone: 'error' },
            );
          } else {
            toast(
              t('composer.imageReadFailed', { name: file.name || 'image' }),
              { tone: 'error' },
            );
          }
        }
      }
      if (added.length > 0) {
        setPendingImages((prev) => [...prev, ...added].slice(0, MAX_PENDING_IMAGES));
      }
    },
    [disabled, pendingImages.length, setPendingImages, t, toast],
  );

  const handleRemoveImage = useCallback(
    (ref: string) => {
      setPendingImages((prev) => prev.filter((item) => item.ref !== ref));
    },
    [setPendingImages],
  );

  const handleAddFiles = useCallback(
    async (files: File[]) => {
      if (files.length === 0 || disabled) return;
      const remaining = Math.max(0, MAX_PENDING_FILES - pendingFiles.length);
      if (remaining === 0) {
        toast(t('composer.fileLimitReached'), { tone: 'error' });
        return;
      }
      if (files.length > remaining) {
        toast(t('composer.fileLimitReached'), { tone: 'error' });
      }
      const nextSlice = files.slice(0, remaining);
      const added: TurnAttachment[] = [];
      for (const file of nextSlice) {
        try {
          added.push(await fileToTurnAttachment(file, workspaceRoot));
        } catch (err) {
          if (err instanceof FileValidationError && err.code === 'too_large') {
            toast(t('composer.fileTooLarge', { name: err.fileName }), { tone: 'error' });
          } else {
            toast(
              t('composer.fileReadFailed', { name: file.name || 'file' }),
              { tone: 'error' },
            );
          }
        }
      }
      if (added.length > 0) {
        setPendingFiles((prev) => {
          const existingRefs = new Set(prev.map((item) => item.ref));
          const deduped = added.filter((item) => {
            if (existingRefs.has(item.ref)) return false;
            existingRefs.add(item.ref);
            return true;
          });
          return [...prev, ...deduped].slice(0, MAX_PENDING_FILES);
        });
      }
    },
    [disabled, pendingFiles.length, setPendingFiles, t, toast, workspaceRoot],
  );

  const handleRemoveFile = useCallback(
    (ref: string) => {
      setPendingFiles((prev) => prev.filter((item) => item.ref !== ref));
    },
    [setPendingFiles],
  );

  const submitComposer = useCallback(() => {
    const serialized = editorRef.current?.getSerialized();
    const promptText = serialized ? serialized.text : value;
    const inlineAtts =
      serialized && serialized.attachments.length > 0
        ? serialized.attachments
        : attachments.length > 0
          ? [...attachments]
          : [];
    const mergedAtts = [...inlineAtts, ...pendingFiles, ...pendingImages];
    const nextAtts = mergedAtts.length > 0 ? mergedAtts : undefined;
    const trimmed = promptText.trim();
    if ((!trimmed && !nextAtts) || disabled) return;
    if (trimmed.startsWith('/') && onRunSlashCommand) {
      editorRef.current?.clear();
      setPendingImages([]);
      setPendingFiles([]);
      onChange('');
      onRunSlashCommand(trimmed);
      return;
    }
    if (running && !onQueueMessage) return;
    if (!(running && onQueueMessage)) {
      const fromRect = editorRef.current?.getContentRect() ?? null;
      launchMessageFlight({ text: trimmed, attachments: nextAtts, fromRect });
    }
    editorRef.current?.clear();
    setAttachments([]);
    setPendingImages([]);
    setPendingFiles([]);
    onChange('');
    if (running && onQueueMessage) {
      onQueueMessage(promptText, nextAtts);
      return;
    }
    onSend(nextAtts, promptText);
  }, [
    attachments,
    disabled,
    editorRef,
    onChange,
    onQueueMessage,
    onRunSlashCommand,
    onSend,
    pendingFiles,
    pendingImages,
    running,
    setAttachments,
    setPendingFiles,
    setPendingImages,
    value,
  ]);

  const handleSpecialKeyDown = useCallback(
    (e: KeyboardEvent<HTMLDivElement>): boolean => {
      if (slashOpen) {
        if (e.key === 'Escape') {
          e.preventDefault();
          setSlashDismissed(true);
          return true;
        }
        if (filteredCommands.length > 0) {
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            setSlashIndex((i) => (i + 1) % filteredCommands.length);
            return true;
          }
          if (e.key === 'ArrowUp') {
            e.preventDefault();
            setSlashIndex((i) => (i - 1 + filteredCommands.length) % filteredCommands.length);
            return true;
          }
          if (e.key === 'Tab') {
            e.preventDefault();
            const chosen = filteredCommands[clampedSlashIndex];
            if (chosen.category === 'skill') {
              selectSlashCommand(chosen);
              return true;
            }
            const next = `/${chosen.name} `;
            editorRef.current?.setText(next);
            onChange(next);
            return true;
          }
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            selectSlashCommand(filteredCommands[clampedSlashIndex]);
            return true;
          }
        }
      }
      if (mentionOpen) {
        if (e.key === 'Escape') {
          e.preventDefault();
          setMentionDrill(null);
          setMentionDismissed(true);
          return true;
        }
        if (e.key === 'Backspace' && mentionQuery === '' && mentionPaletteRef.current?.exitDrill()) {
          e.preventDefault();
          return true;
        }
        if (mentionPaletteRef.current?.hasItems()) {
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            mentionPaletteRef.current.move(1);
            return true;
          }
          if (e.key === 'ArrowUp') {
            e.preventDefault();
            mentionPaletteRef.current.move(-1);
            return true;
          }
          if ((e.key === 'Tab' || e.key === 'Enter') && !e.shiftKey) {
            if (mentionPaletteRef.current.activate()) {
              e.preventDefault();
              return true;
            }
          }
        }
      }
      return false;
    },
    [
      clampedSlashIndex,
      editorRef,
      filteredCommands,
      mentionOpen,
      mentionPaletteRef,
      mentionQuery,
      onChange,
      selectSlashCommand,
      setMentionDismissed,
      setMentionDrill,
      setSlashDismissed,
      setSlashIndex,
      slashOpen,
    ],
  );

  return {
    ctxEntries,
    ctxLoading,
    ctxError,
    loadCtxEntries,
    slashOpen,
    mentionOpen,
    mentionQuery,
    filteredPickerEntries,
    filteredCommands,
    clampedSlashIndex,
    handleSelectMentionAttachment,
    handleAddImages,
    handleRemoveImage,
    handleAddFiles,
    handleRemoveFile,
    insertMention,
    selectSlashCommand,
    submitComposer,
    handleSpecialKeyDown,
  };
}
