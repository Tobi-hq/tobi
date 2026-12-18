/**
 * InspectorTabStrip — scrollable browser-style tab strip with overflow fade
 * masks, launcher `+` button, refresh/hide controls, and window chrome.
 */
import { memo, type MutableRefObject, type RefObject } from 'react';
import { useI18n } from '../../i18n';
import { Icon, IconButton, MiddleTruncate, OverflowTooltip, Tooltip, WindowControls, cx } from '../ui';
import { TOOL_CATALOG, iconForTabKind, type WorkbenchTab } from './inspectorTypes';

export interface InspectorTabStripProps {
  tabs: WorkbenchTab[];
  activeTab: WorkbenchTab | null;
  diffFileCount: number;
  tabStripRef: RefObject<HTMLDivElement>;
  tabItemRefs: MutableRefObject<Record<string, HTMLDivElement | null>>;
  tabOverflow: { left: boolean; right: boolean };
  canRefresh: boolean;
  activeTabRefreshing: boolean;
  onUpdateOverflow: () => void;
  onScrollTabsBy: (delta: number) => void;
  onSelectTab: (id: string) => void;
  onCloseTab: (id: string) => void;
  onOpenLauncher: () => void;
  onRefresh: () => void;
  onClose?: () => void;
}

/** Render the top tab bar and window controls for the Inspector workbench. */
export const InspectorTabStrip = memo(function InspectorTabStrip({
  tabs,
  activeTab,
  diffFileCount,
  tabStripRef,
  tabItemRefs,
  tabOverflow,
  canRefresh,
  activeTabRefreshing,
  onUpdateOverflow,
  onScrollTabsBy,
  onSelectTab,
  onCloseTab,
  onOpenLauncher,
  onRefresh,
  onClose,
}: InspectorTabStripProps) {
  const { t } = useI18n();

  const tabStripMask =
    tabOverflow.left && tabOverflow.right
      ? 'linear-gradient(to right, transparent 0, black 20px, black calc(100% - 20px), transparent 100%)'
      : tabOverflow.left
        ? 'linear-gradient(to right, transparent 0, black 20px, black 100%)'
        : tabOverflow.right
          ? 'linear-gradient(to right, black 0, black calc(100% - 20px), transparent 100%)'
          : undefined;

  return (
    <div className="app-drag flex h-12 shrink-0 items-center justify-between gap-1 border-b border-hairline pl-2">
      <div className="flex min-w-0 flex-1 items-center gap-1 overflow-hidden">
        {tabOverflow.left && (
          <button
            type="button"
            aria-label="Scroll tabs left"
            onClick={() => onScrollTabsBy(-160)}
            className="app-no-drag inline-flex h-7 w-6 shrink-0 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="chevron_left" size={14} />
          </button>
        )}
        <div
          ref={tabStripRef}
          role="tablist"
          aria-label="Workbench tabs"
          style={
            tabStripMask
              ? { maskImage: tabStripMask, WebkitMaskImage: tabStripMask }
              : undefined
          }
          onScroll={onUpdateOverflow}
          onWheel={(e) => {
            const el = tabStripRef.current;
            if (!el || el.scrollWidth <= el.clientWidth) return;
            if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
              el.scrollLeft += e.deltaY;
            }
          }}
          className="app-no-drag no-scrollbar flex min-w-0 items-center gap-1 overflow-x-auto py-1"
        >
          {tabs.map((tabItem) => {
            const active = tabItem.id === activeTab?.id;
            const toolMeta =
              tabItem.kind !== 'file' &&
              tabItem.kind !== 'plugin_view' &&
              tabItem.kind !== 'launcher'
                ? TOOL_CATALOG.find((x) => x.kind === tabItem.kind)
                : undefined;
            const displayTitle =
              tabItem.kind === 'launcher'
                ? t('workbench.newTab')
                : toolMeta
                  ? t(toolMeta.titleKey)
                  : tabItem.title;
            return (
              <div
                key={tabItem.id}
                ref={(el) => {
                  tabItemRefs.current[tabItem.id] = el;
                }}
                role="tab"
                aria-selected={active}
                onMouseDown={(e) => {
                  if (e.button === 1) {
                    e.preventDefault();
                    onCloseTab(tabItem.id);
                  }
                }}
                className={cx(
                  'group inline-flex h-8 flex-initial items-center gap-1 rounded-md pl-2 pr-1 transition-colors duration-state-change ease-state-change',
                  active
                    ? 'min-w-[96px] max-w-[180px] border border-hairline bg-surface-container-lowest text-on-surface shadow-sm'
                    : 'min-w-[54px] max-w-[144px] border border-transparent text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                )}
              >
                <button
                  type="button"
                  title={tabItem.filePath ?? displayTitle}
                  onClick={() => onSelectTab(tabItem.id)}
                  className="flex min-w-0 flex-1 items-center gap-1 text-left"
                >
                  <Icon
                    name={iconForTabKind(tabItem.kind, tabItem.pluginView)}
                    size={15}
                    className="shrink-0"
                  />
                  {tabItem.kind === 'file' ? (
                    <MiddleTruncate
                      text={displayTitle}
                      mode="path"
                      side="bottom"
                      className="min-w-0 font-label text-label-md"
                    />
                  ) : (
                    <OverflowTooltip
                      text={displayTitle}
                      side="bottom"
                      className="min-w-0 font-label text-label-md"
                    />
                  )}
                  {tabItem.kind === 'review' && diffFileCount > 0 && (
                    <span className="shrink-0 rounded-full bg-surface-container px-1 py-0 font-code text-code-sm text-on-surface-variant tabular-nums leading-4">
                      {diffFileCount}
                    </span>
                  )}
                </button>
                <Tooltip label={`Close ${displayTitle}`} side="bottom">
                  <button
                    type="button"
                    aria-label={`Close ${displayTitle}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      onCloseTab(tabItem.id);
                    }}
                    className={cx(
                      'h-4 w-4 shrink-0 items-center justify-center rounded transition-colors hover:bg-surface-container-high hover:text-on-surface',
                      active
                        ? 'inline-flex opacity-70 hover:opacity-100'
                        : 'hidden group-hover:inline-flex group-focus-within:inline-flex focus-visible:inline-flex tobi-touch-inline-flex opacity-70 hover:opacity-100',
                    )}
                  >
                    <Icon name="close" size={13} />
                  </button>
                </Tooltip>
              </div>
            );
          })}
        </div>

        {tabOverflow.right && (
          <button
            type="button"
            aria-label="Scroll tabs right"
            onClick={() => onScrollTabsBy(160)}
            className="app-no-drag inline-flex h-7 w-6 shrink-0 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="chevron_right" size={14} />
          </button>
        )}

        <Tooltip label={t('workbench.newTab')} side="bottom">
          <button
            type="button"
            aria-label={t('workbench.newTab')}
            onClick={onOpenLauncher}
            className="app-no-drag inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="add" size={17} />
          </button>
        </Tooltip>
      </div>

      <div className="flex shrink-0 items-center gap-1 self-stretch">
        {canRefresh && (
          <IconButton
            icon="refresh"
            label={t('workbench.refreshTab')}
            tooltipSide="bottom"
            spinning={activeTabRefreshing}
            onClick={onRefresh}
          />
        )}
        {onClose && (
          <IconButton
            icon="dock_to_left"
            label={t('workbench.hideWorkbench')}
            tooltipSide="bottom"
            onClick={onClose}
          />
        )}
        <WindowControls />
      </div>
    </div>
  );
});
