/**
 * SettingsRail — resizable left navigation rail for SettingsView containing
 * back-to-app action, search field, category links, managed project entries,
 * and Doctor Check shortcut.
 */
import { useI18n, type MsgKey } from '../../i18n';
import {
  Icon,
  IconButton,
  LEFT_RAIL_RESIZE_CONFIG,
  ResizeOverlay,
  ScrollArea,
  SearchField,
  cx,
  isMacDesktop,
  usePanelResize,
} from '../ui';
import { CATEGORY_META, SETTINGS_CATEGORY_ORDER, type SettingsCategory } from './model';
import type { ProjectSettingsItem } from './projectSettingsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SettingsRailProps {
  onBack: () => void;
  query: string;
  onQueryChange: (next: string) => void;
  category: SettingsCategory;
  selectedProjectKey: string | null;
  sidebarProjects: (ProjectSettingsItem & { subtitle?: string })[];
  archivedCount?: number;
  onSelectCategory: (cat: SettingsCategory) => void;
  onSelectProject: (key: string) => void;
  onCreateProject: () => void;
  onRunDoctor: () => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Left navigation rail for switching Settings categories and project configs. */
export function SettingsRail({
  onBack,
  query,
  onQueryChange,
  category,
  selectedProjectKey,
  sidebarProjects,
  archivedCount = 0,
  onSelectCategory,
  onSelectProject,
  onCreateProject,
  onRunDoctor,
}: SettingsRailProps) {
  const { t } = useI18n();
  const macDesktop = isMacDesktop();
  const {
    width: railWidth,
    resizing: railResizing,
    handleProps: railResizeHandleProps,
    resetWidth: resetRailWidth,
  } = usePanelResize(
    macDesktop
      ? { ...LEFT_RAIL_RESIZE_CONFIG, defaultWidth: 280, minWidth: 276 }
      : LEFT_RAIL_RESIZE_CONFIG,
  );

  return (
    <aside
      style={{ width: railWidth }}
      className="relative flex h-full min-w-0 shrink-0 flex-col justify-between border-r border-hairline bg-surface-container-low"
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize settings sidebar"
        onDoubleClick={resetRailWidth}
        {...railResizeHandleProps}
        className={cx(
          'app-no-drag absolute inset-y-0 -right-1 z-20 w-2 cursor-col-resize transition-colors',
          railResizing ? 'bg-primary/35' : 'hover:bg-primary/25',
        )}
      />
      <ResizeOverlay active={railResizing} />

      <div className="flex min-h-0 flex-1 flex-col">
        <div
          className={cx(
            'app-drag flex h-12 shrink-0 items-center border-b border-hairline',
            macDesktop ? 'pl-[84px] pr-3' : 'px-3',
          )}
        >
          <button
            type="button"
            onClick={onBack}
            className="app-no-drag inline-flex h-8 items-center gap-2 rounded-md px-2 text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
          >
            <Icon name="arrow_back" size={16} className="text-on-surface-variant" />
            <span className="font-label text-label-md">{t('settings.backToApp')}</span>
          </button>
        </div>

        <div className="px-2 pt-2 pb-1">
          <SearchField
            size="sm"
            label={t('settings.searchPlaceholder')}
            placeholder={t('settings.searchPlaceholder')}
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
          />
        </div>

        <ScrollArea
          axis="y"
          variant="menu"
          className="flex min-h-0 flex-1 flex-col"
          viewportClassName="flex min-h-0 flex-1 flex-col gap-1 px-2 py-1"
        >
          <nav aria-label="Settings categories" className="flex flex-col gap-1">
            {SETTINGS_CATEGORY_ORDER.map((c) => {
            const meta = CATEGORY_META[c];
            const active = !query && !selectedProjectKey && c === category;
            const catLabel = t(`settings.cat.${c}` as MsgKey);
            return (
              <button
                key={c}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => onSelectCategory(c)}
                className={cx(
                  'flex w-full items-center gap-2 rounded-md px-2 py-2 text-left',
                  'transition-colors duration-state-change ease-state-change',
                  active ? 'bg-surface-container' : 'hover:bg-surface-container',
                )}
              >
                <Icon
                  name={meta.icon}
                  size={16}
                  className={active ? 'text-on-surface' : 'text-on-surface-variant'}
                />
                <span className="flex-1 truncate font-label text-label-md text-on-surface">
                  {catLabel}
                </span>
                {c === 'archived' && archivedCount > 0 && (
                  <span className="shrink-0 rounded-full bg-surface-container-high px-2 py-0 font-code text-[11px] text-on-surface-variant tabular-nums">
                    {archivedCount}
                  </span>
                )}
              </button>
            );
          })}

          <div className="mt-3 flex items-center justify-between border-t border-hairline/70 px-2 pt-2">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('projectSettings.railTitle')}
            </span>
            {typeof window.tobi?.pickWorkspaceDir === 'function' && (
              <IconButton
                icon="add"
                label={t('projectSettings.newProject')}
                size={15}
                className="h-6 w-6"
                onClick={onCreateProject}
              />
            )}
          </div>

          {sidebarProjects.map((proj) => {
            const active = !query && selectedProjectKey === proj.key;
            return (
              <button
                key={proj.key}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => onSelectProject(proj.key)}
                className={cx(
                  'flex w-full items-center justify-between gap-2 rounded-md px-2 py-2 text-left',
                  'transition-colors duration-state-change ease-state-change',
                  active ? 'bg-surface-container' : 'hover:bg-surface-container',
                )}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <Icon
                    name="folder"
                    size={16}
                    className={
                      active
                        ? 'shrink-0 text-on-surface'
                        : 'shrink-0 text-on-surface-variant'
                    }
                  />
                  <span className="truncate font-label text-label-md text-on-surface">
                    {proj.name}
                  </span>
                  {proj.subtitle && (
                    <span className="truncate font-body text-body-sm text-on-surface-variant/75">
                      {proj.subtitle}
                    </span>
                  )}
                </span>
                {proj.folders.length > 1 && (
                  <span className="shrink-0 font-code text-[11px] text-on-surface-variant tabular-nums">
                    {proj.folders.length}
                  </span>
                )}
              </button>
            );
          })}
          </nav>
        </ScrollArea>
      </div>

      <div className="border-t border-hairline p-gutter-xs">
        <button
          type="button"
          onClick={onRunDoctor}
          className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
        >
          <span className="flex items-center gap-2">
            <Icon name="health_and_safety" size={16} className="text-on-surface-variant" />
            <span className="font-label text-label-md text-on-surface">
              {t('settings.runDoctor')}
            </span>
          </span>
          <Icon name="north_east" size={14} className="text-on-surface-variant" />
        </button>
      </div>
    </aside>
  );
}
