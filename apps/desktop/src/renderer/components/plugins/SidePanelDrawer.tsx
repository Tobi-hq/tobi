/**
 * SidePanelDrawer — right-edge activity rail + pinnable drawer hosting
 * `workbench.side_panel` / `workbench.right_rail` plugin views.
 */
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ActivityEvent, PluginUiViewDescriptor } from '../../../rpc/protocol';
import { Icon, IconButton, ResizeOverlay, ScrollArea, Tooltip, cx, usePanelResize } from '../ui';
import { useI18n } from '../../i18n';
import { DeclarativeUiRenderer } from './DeclarativeUiRenderer';
import { SandboxedWebview } from './SandboxedWebview';
import { entryLayer, normalizeSlotPath } from './PluginSlotHost';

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
  const [initializedDefaultPin, setInitializedDefaultPin] = useState(false);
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

  // Auto-open on first discovery if any entry declares `default_pinned: true`.
  useEffect(() => {
    if (initializedDefaultPin || sideEntries.length === 0) return;
    const pinnedEntry = sideEntries.find((e) => e.default_pinned);
    if (pinnedEntry) {
      setSelectedKey(`${pinnedEntry.plugin_id}:${pinnedEntry.view_id}`);
      setPinned(true);
      setOpen(true);
    }
    setInitializedDefaultPin(true);
  }, [initializedDefaultPin, sideEntries]);

  const activeEntry = useMemo(() => {
    if (sideEntries.length === 0) return null;
    if (selectedKey) {
      const hit = sideEntries.find((e) => `${e.plugin_id}:${e.view_id}` === selectedKey);
      if (hit) return hit;
    }
    return sideEntries[0];
  }, [selectedKey, sideEntries]);

  useEffect(() => {
    if (drawerShellRef.current) {
      drawerShellRef.current.inert = !open || !activeEntry;
    }
  }, [open, activeEntry]);

  if (sideEntries.length === 0) return null;

  return (
    <div className="flex h-full shrink-0">
      <div
        ref={drawerShellRef}
        aria-hidden={!open || !activeEntry}
        style={{ width: open && activeEntry ? width : 0 }}
        className={cx(
          'relative flex h-full shrink-0 overflow-hidden',
          !resizing &&
            'transition-[width] duration-[240ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
        )}
      >
        <aside
          aria-label={activeEntry?.title || t('pluginUi.sidePanelTitle')}
          style={{ width }}
          className={cx(
            'relative flex h-full shrink-0 flex-col border-l border-hairline bg-surface-container-low min-w-0',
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
                  <Icon name={activeEntry.icon ?? 'widgets'} size={16} className="text-on-surface-variant shrink-0" />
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
                    onClick={() => setPinned((p) => !p)}
                  />
                  <IconButton
                    icon="close"
                    label={t('pluginUi.closeSidePanel')}
                    size={15}
                    onClick={() => {
                      setPinned(false);
                      setOpen(false);
                    }}
                  />
                </div>
              </div>

              {entryLayer(activeEntry) === 'webview' ? (
                <div className="flex min-h-0 flex-1 flex-col bg-surface-container-lowest p-2">
                  <SandboxedWebview
                    key={`${activeEntry.plugin_id}:${activeEntry.view_id}`}
                    client={client}
                    pluginId={activeEntry.plugin_id}
                    viewId={activeEntry.view_id}
                    slot="workbench.side_panel"
                    threadId={threadId}
                    title={activeEntry.title}
                    activity={activity}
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
                    key={`${activeEntry.plugin_id}:${activeEntry.view_id}`}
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

      {/* Compact right-edge activity rail */}
      <nav
        aria-label={t('pluginUi.sidePanelsNav')}
        className="flex w-10 shrink-0 flex-col items-center gap-1 border-l border-hairline bg-surface-container-low py-2"
      >
        {sideEntries.map((entry) => {
          const key = `${entry.plugin_id}:${entry.view_id}`;
          const active = open && activeEntry && `${activeEntry.plugin_id}:${activeEntry.view_id}` === key;
          return (
            <Tooltip key={key} label={entry.title || entry.view_id} side="bottom">
              <button
                type="button"
                aria-label={entry.title || entry.view_id}
                aria-pressed={Boolean(active)}
                onClick={() => {
                  if (active && !pinned) {
                    setOpen(false);
                  } else {
                    setSelectedKey(key);
                    setOpen(true);
                  }
                }}
                className={cx(
                  'inline-flex h-8 w-8 items-center justify-center rounded-md transition-colors',
                  active
                    ? 'bg-surface-container text-on-surface border border-hairline'
                    : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                )}
              >
                <Icon name={entry.icon ?? 'widgets'} size={17} />
              </button>
            </Tooltip>
          );
        })}
      </nav>
    </div>
  );
});
