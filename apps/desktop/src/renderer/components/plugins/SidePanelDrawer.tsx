/**
 * SidePanelDrawer — right-edge multi-plugin activity rail + resizable pinnable
 * drawer hosting `workbench.side_panel` / `workbench.right_rail` plugin views,
 * with per-thread open/selection memory and `tobi:side_panel:open` deep-link support.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ActivityEvent, PluginUiViewDescriptor } from '../../../rpc/protocol';
import { Icon, IconButton, ResizeOverlay, ScrollArea, Tooltip, cx, isMacDesktop, usePanelResize } from '../ui';
import { useI18n } from '../../i18n';
import { DeclarativeUiRenderer } from './DeclarativeUiRenderer';
import { SandboxedWebview } from './SandboxedWebview';
import { entryLayer, normalizeSlotPath } from './PluginSlotHost';
import { SIDE_PANEL_OPEN_EVENT, type SidePanelOpenDetail } from './sandboxedWebviewHelpers';

const SIDE_PANEL_MEMORY_KEY = 'tobi.desktop.sidePanelByThread.v1';
const SIDE_PANEL_MEMORY_MAX_THREADS = 64;

interface ThreadSidePanelState {
  open: boolean;
  selectedKey: string | null;
  pinned: boolean;
  updatedAt: number;
}

let memoryCache: Record<string, ThreadSidePanelState> | null = null;

function loadSidePanelMemory(): Record<string, ThreadSidePanelState> {
  try {
    const raw = window.localStorage.getItem(SIDE_PANEL_MEMORY_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        memoryCache = parsed as Record<string, ThreadSidePanelState>;
        return { ...memoryCache };
      }
    }
  } catch {
    /* ignore storage errors */
  }
  return memoryCache ? { ...memoryCache } : {};
}

function saveThreadSidePanelState(threadKey: string, state: Omit<ThreadSidePanelState, 'updatedAt'>): void {
  const all = loadSidePanelMemory();
  all[threadKey] = { ...state, updatedAt: Date.now() };
  const keys = Object.keys(all);
  if (keys.length > SIDE_PANEL_MEMORY_MAX_THREADS) {
    keys
      .sort((a, b) => (all[a]?.updatedAt ?? 0) - (all[b]?.updatedAt ?? 0))
      .slice(0, keys.length - SIDE_PANEL_MEMORY_MAX_THREADS)
      .forEach((k) => delete all[k]);
  }
  memoryCache = all;
  try {
    window.localStorage.setItem(SIDE_PANEL_MEMORY_KEY, JSON.stringify(all));
  } catch {
    /* ignore storage errors */
  }
}

function renderPluginHeaderIcon(entry: PluginUiViewDescriptor) {
  const raw = (entry.plugin_icon ?? '').trim();
  if (raw.startsWith('data:image/')) {
    return (
      <img
        src={raw}
        alt=""
        draggable={false}
        className="h-5 w-5 shrink-0 rounded object-contain"
      />
    );
  }
  if (raw && !raw.includes('/') && !raw.includes(':')) {
    return <Icon name={raw} size={16} className="text-on-surface-variant shrink-0" />;
  }
  return <Icon name="extension" size={16} className="text-on-surface-variant shrink-0" />;
}

interface Props {
  client: TobiRpcClient;
  entries: PluginUiViewDescriptor[];
  threadId?: string | null;
  activity?: ActivityEvent | null;
  onNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
}

/** Right-edge activity rail and pinnable drawer for plugin side panels. */
export const SidePanelDrawer = memo(function SidePanelDrawer({
  client,
  entries,
  threadId,
  activity,
  onNotify,
}: Props) {
  const { t } = useI18n();
  const threadKey = threadId?.trim() || '__global__';
  const sideEntries = useMemo(
    () =>
      entries
        .filter((e) => {
          const canon = normalizeSlotPath(e.canonical_slot ?? e.slot ?? '');
          return canon === 'workbench.side_panel' || canon === 'workbench.right_rail';
        })
        .sort((a, b) => (a.order ?? 100) - (b.order ?? 100)),
    [entries],
  );

  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [openPayloads, setOpenPayloads] = useState<
    Record<string, { nonce: number; params?: Record<string, unknown> }>
  >({});
  const openNonceRef = useRef(0);
  const initializedThreadRef = useRef<string | null>(null);
  const drawerShellRef = useRef<HTMLDivElement>(null);

  const {
    width,
    resizing,
    handleProps: resizeHandleProps,
    resetWidth,
  } = usePanelResize({
    storageKey: 'tobi.desktop.pluginSidePanelWidth.v1',
    defaultWidth: 360,
    minWidth: 260,
    maxWidth: 800,
    edge: 'left',
    minRemainingCenter: 380,
  });

  const commitState = useCallback(
    (next: { open: boolean; selectedKey: string | null; pinned: boolean }) => {
      setOpen(next.open);
      setSelectedKey(next.selectedKey);
      setPinned(next.pinned);
      saveThreadSidePanelState(threadKey, next);
    },
    [threadKey],
  );

  // Restore saved per-thread side-panel state when switching threads (or apply `default_pinned` on first discovery).
  useEffect(() => {
    if (sideEntries.length === 0) return;
    if (initializedThreadRef.current === threadKey) return;
    initializedThreadRef.current = threadKey;

    const saved = loadSidePanelMemory()[threadKey];
    if (saved) {
      const validKey =
        saved.selectedKey &&
        sideEntries.some((e) => `${e.plugin_id}:${e.view_id}` === saved.selectedKey)
          ? saved.selectedKey
          : `${sideEntries[0].plugin_id}:${sideEntries[0].view_id}`;
      setSelectedKey(validKey);
      setOpen(Boolean(saved.open));
      setPinned(Boolean(saved.pinned));
      return;
    }

    const pinnedEntry = sideEntries.find((e) => e.default_pinned);
    if (pinnedEntry) {
      setSelectedKey(`${pinnedEntry.plugin_id}:${pinnedEntry.view_id}`);
      setPinned(true);
      setOpen(true);
    } else {
      setSelectedKey(`${sideEntries[0].plugin_id}:${sideEntries[0].view_id}`);
      setPinned(false);
      setOpen(false);
    }
  }, [sideEntries, threadKey]);

  // Listen to `tobi:side_panel:open` (e.g., from clicking a ToolResult file/result card).
  useEffect(() => {
    const onOpenPanel = (event: Event) => {
      const detail = (event as CustomEvent<SidePanelOpenDetail>).detail;
      if (!detail?.pluginId || sideEntries.length === 0) return;
      const target =
        (detail.viewId
          ? sideEntries.find(
              (e) => e.plugin_id === detail.pluginId && e.view_id === detail.viewId,
            )
          : undefined) ?? sideEntries.find((e) => e.plugin_id === detail.pluginId);
      if (!target) return;
      const key = `${target.plugin_id}:${target.view_id}`;
      const nonce = ++openNonceRef.current;
      setOpenPayloads((prev) => ({
        ...prev,
        [key]: { nonce, params: detail.params },
      }));
      commitState({ open: true, selectedKey: key, pinned });
    };
    window.addEventListener(SIDE_PANEL_OPEN_EVENT, onOpenPanel);
    return () => window.removeEventListener(SIDE_PANEL_OPEN_EVENT, onOpenPanel);
  }, [commitState, pinned, sideEntries]);

  const activeEntry = useMemo(() => {
    if (sideEntries.length === 0) return null;
    if (selectedKey) {
      const hit = sideEntries.find((e) => `${e.plugin_id}:${e.view_id}` === selectedKey);
      if (hit) return hit;
    }
    return sideEntries[0];
  }, [selectedKey, sideEntries]);

  const activeKey = activeEntry ? `${activeEntry.plugin_id}:${activeEntry.view_id}` : null;

  useEffect(() => {
    if (drawerShellRef.current) {
      drawerShellRef.current.inert = !open || !activeEntry;
    }
  }, [open, activeEntry]);

  if (sideEntries.length === 0) return null;

  const belowTitlebar = !isMacDesktop();

  return (
    <div className="flex h-full shrink-0">
      <div
        ref={drawerShellRef}
        aria-hidden={!open || !activeEntry}
        style={{ width: open && activeEntry ? width : 0 }}
        className={cx(
          'flex shrink-0 overflow-hidden',
          belowTitlebar ? 'fixed top-12 right-10 bottom-0 z-20' : 'relative h-full',
          !resizing &&
            'transition-[width] duration-[240ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
        )}
      >
        <aside
          aria-label={activeEntry?.title || t('pluginUi.sidePanelTitle')}
          style={{ width }}
          className={cx(
            'relative flex h-full shrink-0 flex-col border-l border-hairline bg-surface-container-low min-w-0',
            belowTitlebar && open && activeEntry && 'shadow-xl',
            !resizing &&
              'transition-[opacity,transform] duration-[160ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
            open && activeEntry ? 'opacity-100 translate-x-0' : 'pointer-events-none opacity-0 translate-x-3',
          )}
        >
          {open && activeEntry && (
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize plugin side panel"
              onDoubleClick={resetWidth}
              {...resizeHandleProps}
              className={cx(
                'app-no-drag absolute inset-y-0 -left-1 z-20 w-2 cursor-col-resize transition-colors',
                resizing ? 'bg-primary/35' : 'hover:bg-primary/25',
              )}
            />
          )}
          <ResizeOverlay active={resizing} />
          {activeEntry && (
            <>
              <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-hairline px-3">
                <div className="flex min-w-0 items-center gap-2">
                  {renderPluginHeaderIcon(activeEntry)}
                  <div className="min-w-0">
                    <div className="truncate font-title text-title-sm text-on-surface">
                      {activeEntry.title || activeEntry.view_id}
                    </div>
                    <div className="truncate font-code text-[11px] text-on-surface-variant">
                      {activeEntry.plugin_id}
                    </div>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <IconButton
                    icon="push_pin"
                    label={pinned ? t('pluginUi.unpinSidePanel') : t('pluginUi.pinSidePanel')}
                    size={15}
                    active={pinned}
                    onClick={() =>
                      commitState({ open, selectedKey: activeKey, pinned: !pinned })
                    }
                  />
                  <IconButton
                    icon="close"
                    label={t('pluginUi.closeSidePanel')}
                    size={15}
                    onClick={() =>
                      commitState({ open: false, selectedKey: activeKey, pinned: false })
                    }
                  />
                </div>
              </div>

              {entryLayer(activeEntry) === 'webview' ? (
                <div className="flex min-h-0 flex-1 flex-col bg-surface-container-lowest p-2">
                  <SandboxedWebview
                    key={activeKey}
                    client={client}
                    pluginId={activeEntry.plugin_id}
                    viewId={activeEntry.view_id}
                    slot="workbench.side_panel"
                    threadId={threadId}
                    title={activeEntry.title}
                    activity={activity}
                    openPayload={activeKey ? (openPayloads[activeKey] ?? null) : null}
                    onNotify={onNotify}
                    className="min-h-0 flex-1"
                    minHeight={240}
                  />
                </div>
              ) : (
                <ScrollArea
                  axis="y"
                  className="flex min-h-0 flex-1 flex-col"
                  viewportClassName="min-h-0 flex-1 bg-surface-container-lowest p-3"
                >
                  <DeclarativeUiRenderer
                    key={activeKey}
                    client={client}
                    pluginId={activeEntry.plugin_id}
                    viewId={activeEntry.view_id}
                    threadId={threadId}
                    onNotify={onNotify}
                  />
                </ScrollArea>
              )}
            </>
          )}
        </aside>
      </div>

      {/* Compact right-edge multi-plugin activity rail */}
      <div className="flex h-full w-10 shrink-0 flex-col">
        {belowTitlebar && (
          <div
            aria-hidden="true"
            className="app-drag h-12 shrink-0 border-b border-hairline bg-surface-container-lowest"
          />
        )}
        <nav
          aria-label={t('pluginUi.sidePanelsNav')}
          className="flex min-h-0 w-10 flex-1 flex-col items-center gap-1 border-l border-hairline bg-surface-container-low py-2"
        >
          {sideEntries.map((entry) => {
            const key = `${entry.plugin_id}:${entry.view_id}`;
            const active = open && activeKey === key;
            const rawPluginIcon = (entry.plugin_icon ?? '').trim();
            const showImg = !entry.icon && rawPluginIcon.startsWith('data:image/');
            return (
              <Tooltip key={key} label={entry.title || entry.view_id} side="bottom">
                <button
                  type="button"
                  aria-label={entry.title || entry.view_id}
                  aria-pressed={Boolean(active)}
                  onClick={() => {
                    if (active && !pinned) {
                      commitState({ open: false, selectedKey: key, pinned: false });
                    } else {
                      commitState({ open: true, selectedKey: key, pinned });
                    }
                  }}
                  className={cx(
                    'inline-flex h-8 w-8 items-center justify-center rounded-md transition-colors',
                    active
                      ? 'bg-surface-container text-on-surface border border-hairline'
                      : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                  )}
                >
                  {showImg ? (
                    <img
                      src={rawPluginIcon}
                      alt=""
                      draggable={false}
                      className="h-4 w-4 rounded object-contain"
                    />
                  ) : (
                    <Icon name={entry.icon ?? 'widgets'} size={17} />
                  )}
                </button>
              </Tooltip>
            );
          })}
        </nav>
      </div>
    </div>
  );
});
