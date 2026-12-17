/**
 * CommandPalette — slash command catalog (docs/COMMANDS.md §1) and
 * multi-scope desktop omnibox (`commands`, `files`, `threads`, `projects`, `settings`).
 *
 * Server-registered commands come from `command.list` and dispatch via
 * `command.execute` (or a dedicated typed RPC). The CLIENT-LOCAL boundary is
 * strictly limited to pure UI actions: /help, /copy, /theme, /vim, /exit.
 */
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { FsEntry, ThreadSummary } from '../../rpc/protocol';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import {
  DelayedSkeleton,
  Icon,
  ScrollArea,
  cx,
  getMsSinceLastKeyDown,
  useAnimatedPresence,
  useBackgroundRecede,
  useRegisterModalHost,
} from './ui';
import type { WorkspaceOption } from './NewConversationView';
import type { SettingsCategory } from './settings/model';
import { buildPaletteEntries } from './palettes/commandPaletteSearch';
import { CommandPaletteRow } from './palettes/CommandPaletteRow';
import { CommandPaletteScopeMenu } from './palettes/CommandPaletteScopeMenu';
import {
  SCOPE_META,
  type DesktopCommand,
  type OmniboxEntry,
  type PaletteScope,
} from './palettes/slashCommands';

export {
  CLIENT_LOCAL_COMMANDS,
  COMMAND_ARG_HINT,
  executeSlashCommand,
  filterDesktopSlashCommands,
  mergeCommands,
  resolveSlashCommand,
  type DesktopCommand,
  type LocalCommandContext,
  type PaletteScope,
} from './palettes/slashCommands';

interface Props {
  client: TobiRpcClient;
  open: boolean;
  initialScope?: PaletteScope;
  onClose: () => void;
  desktopCommands: DesktopCommand[];
  threads?: ThreadSummary[];
  archivedThreads?: ThreadSummary[];
  activeThreadId?: string | null;
  workspaceRoot?: string | null;
  projects?: WorkspaceOption[];
  onSelectThread?: (threadId: string) => void;
  onOpenFile?: (relPath: string) => void;
  onSelectProject?: (workspaceRoot: string, projectId?: string) => void;
  onOpenSettings?: (category: SettingsCategory) => void;
}

/** Multi-scope desktop omnibox dialog rendered into `document.body`. */
export const CommandPalette = memo(function CommandPalette({
  client,
  open,
  initialScope = 'threads',
  onClose,
  desktopCommands,
  threads = [],
  archivedThreads = [],
  activeThreadId = null,
  workspaceRoot = null,
  projects = [],
  onSelectThread,
  onOpenFile,
  onSelectProject,
  onOpenSettings,
}: Props) {
  const { locale, t } = useI18n();
  const [scope, setScope] = useState<PaletteScope>(initialScope);
  const [scopeMenuOpen, setScopeMenuOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);

  const [files, setFiles] = useState<FsEntry[]>([]);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const loadedFilesKeyRef = useRef<string | null>(null);

  const inputRef = useRef<HTMLInputElement>(null);
  const itemRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const { mounted, state } = useAnimatedPresence(open, 150);
  const portalHostRef = useRef<HTMLDivElement>(null);
  const skipEntranceRef = useRef(false);

  useBackgroundRecede(open);
  useRegisterModalHost(mounted && open, portalHostRef);

  useEffect(() => {
    if (!open) {
      setScopeMenuOpen(false);
      return;
    }
    skipEntranceRef.current = getMsSinceLastKeyDown() > 280;
    setScope(initialScope);
    setQuery('');
    setSelectedIndex(0);
    setScopeMenuOpen(false);
    loadedFilesKeyRef.current = null;
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [initialScope, open]);

  useEffect(() => {
    if (!open || scope !== 'files') return undefined;
    if (!activeThreadId && !workspaceRoot) {
      setFiles([]);
      setFilesError(null);
      setFilesLoading(false);
      return undefined;
    }
    const fetchKey = activeThreadId ? `t:${activeThreadId}` : `w:${workspaceRoot}`;
    if (loadedFilesKeyRef.current === fetchKey) return undefined;
    let cancelled = false;
    setFilesLoading(true);
    setFilesError(null);
    client
      .call('fs.list', {
        ...(activeThreadId
          ? { thread_id: activeThreadId }
          : { workspace_root: workspaceRoot ?? undefined }),
        max_depth: 4,
        include_hidden: false,
        max_entries: 600,
      })
      .then((res) => {
        if (cancelled) return;
        loadedFilesKeyRef.current = fetchKey;
        setFiles(Array.isArray(res.entries) ? res.entries : []);
      })
      .catch((e) => {
        if (cancelled) return;
        setFilesError(e instanceof Error ? e.message : String(e));
        setFiles([]);
      })
      .finally(() => {
        if (!cancelled) setFilesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeThreadId, client, open, scope, workspaceRoot]);

  const entries = useMemo<OmniboxEntry[]>(
    () =>
      buildPaletteEntries({
        scope,
        query,
        desktopCommands,
        files,
        threads,
        archivedThreads,
        projects,
        locale,
        t,
      }),
    [archivedThreads, desktopCommands, files, locale, projects, query, scope, t, threads],
  );

  useEffect(() => {
    setSelectedIndex(0);
  }, [query, scope]);

  const clampedIndex = Math.min(selectedIndex, Math.max(0, entries.length - 1));

  useEffect(() => {
    if (!open) return;
    const active = entries[clampedIndex];
    if (active) itemRefs.current[active.key]?.scrollIntoView({ block: 'nearest' });
  }, [clampedIndex, entries, open]);

  if (!mounted || typeof document === 'undefined') return null;
  const isExiting = state === 'exiting';
  const skipEntrance = !isExiting && skipEntranceRef.current;
  const activeScopeMeta = SCOPE_META.find((s) => s.id === scope) ?? SCOPE_META[0];

  function activateEntry(entry: OmniboxEntry) {
    onClose();
    if (entry.kind === 'command') entry.cmd.run();
    else if (entry.kind === 'file') onOpenFile?.(entry.entry.rel_path);
    else if (entry.kind === 'thread') onSelectThread?.(entry.thread.thread_id);
    else if (entry.kind === 'project') onSelectProject?.(entry.project.root, entry.project.projectId);
    else onOpenSettings?.(entry.category);
  }

  function renderEmptyState() {
    if (scope === 'files') {
      if (filesLoading) return t('palette.loadingFiles');
      if (filesError) return filesError;
      if (!activeThreadId && !workspaceRoot) return t('palette.emptyFilesNoWorkspace');
      return t('palette.emptyFiles');
    }
    if (scope === 'commands') return t('palette.emptyCommands');
    if (scope === 'threads') return t('palette.emptyThreads');
    if (scope === 'projects') return t('palette.emptyProjects');
    return t('palette.emptySettings');
  }

  return createPortal(
    <div
      ref={portalHostRef}
      className={cx(
        'fixed inset-0 z-50 flex items-start justify-center bg-inverse-surface/35 p-4 pt-20 backdrop-blur-[2px] app-no-drag',
        isExiting ? 'tobi-backdrop-out' : !skipEntrance && 'tobi-backdrop-in',
      )}
      onClick={() => {
        if (!isExiting) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t(activeScopeMeta.labelKey)}
        className={cx(
          'flex max-h-[calc(100vh-112px)] w-full max-w-[640px] flex-col overflow-hidden rounded-2xl border border-hairline bg-surface-container-lowest shadow-popover',
          isExiting ? 'tobi-dialog-out' : !skipEntrance && 'tobi-dialog-in',
        )}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-hairline px-4 py-3">
          <CommandPaletteScopeMenu
            scope={scope}
            open={scopeMenuOpen}
            onToggle={() => setScopeMenuOpen((v) => !v)}
            onClose={() => setScopeMenuOpen(false)}
            onSelectScope={(nextScope) => {
              setScope(nextScope);
              setScopeMenuOpen(false);
              setQuery('');
              requestAnimationFrame(() => inputRef.current?.focus());
            }}
          />

          <div className="flex min-w-0 flex-1 items-center gap-2 rounded-md border border-outline-variant/80 bg-surface-container-low/70 px-3 py-1 focus-within:border-primary/70 focus-within:bg-surface-container-lowest">
            <input
              ref={inputRef}
              autoFocus
              value={query}
              onChange={(e) => {
                const next = e.target.value;
                if (scope !== 'commands' && query === '' && next === '>') {
                  setScope('commands');
                  setQuery('');
                  return;
                }
                setQuery(next);
              }}
              placeholder={t(activeScopeMeta.placeholderKey)}
              className="min-w-0 flex-1 bg-transparent font-body text-body-md text-on-surface outline-none placeholder:text-on-surface-variant"
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing) return;
                if (e.key === 'ArrowDown') {
                  e.preventDefault();
                  if (entries.length > 0) setSelectedIndex((i) => (i + 1) % entries.length);
                } else if (e.key === 'ArrowUp') {
                  e.preventDefault();
                  if (entries.length > 0) {
                    setSelectedIndex((i) => (i - 1 + entries.length) % entries.length);
                  }
                } else if (e.key === 'Enter' && entries[clampedIndex]) {
                  e.preventDefault();
                  activateEntry(entries[clampedIndex]);
                } else if (e.key === 'Escape') {
                  e.preventDefault();
                  if (scopeMenuOpen) setScopeMenuOpen(false);
                  else onClose();
                }
              }}
            />
            {query && (
              <button
                type="button"
                aria-label="Clear"
                onClick={() => {
                  setQuery('');
                  inputRef.current?.focus();
                }}
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
              >
                <Icon name="close" size={14} />
              </button>
            )}
          </div>
        </div>

        <ScrollArea
          axis="y"
          variant="menu"
          className="flex min-h-0 flex-1 flex-col"
          viewportClassName="min-h-0 max-h-[400px] flex-1 p-4 pt-2"
        >
          <ul>
            {entries.map((entry, idx) => (
              <CommandPaletteRow
                key={entry.key}
                entry={entry}
                active={idx === clampedIndex}
                activeThreadId={activeThreadId}
                buttonRef={(el) => {
                  itemRefs.current[entry.key] = el;
                }}
                onHover={() => setSelectedIndex(idx)}
                onActivate={() => activateEntry(entry)}
              />
            ))}
            {entries.length === 0 &&
              (scope === 'files' && filesLoading ? (
                <li>
                  <DelayedSkeleton loading rows={5} variant="mini" />
                </li>
              ) : (
                <li className="px-3 py-6 text-center font-body text-body-sm text-on-surface-variant">
                  {renderEmptyState()}
                </li>
              ))}
          </ul>
        </ScrollArea>

        <div className="flex items-center justify-between border-t border-hairline px-4 py-2 font-label text-label-sm text-on-surface-variant">
          <span>{t('palette.hintNavigate')}</span>
          {scope !== 'commands' && <span>{t('palette.hintSwitchCommands')}</span>}
        </div>
      </div>
    </div>,
    document.body,
  );
});
