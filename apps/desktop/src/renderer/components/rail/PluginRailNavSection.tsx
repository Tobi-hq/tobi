/**
 * PluginRailNavSection — renders pinned plugin sidebar views directly on the
 * LeftRail and folds extra/unpinned views into an Edge-Extensions-style popover
 * with per-view pin toggles and a quick link to Plugins Management.
 */
import { memo, useRef, useState } from 'react';
import type { PluginUiViewDescriptor } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { AnchoredPopover, Icon, IconButton, OverflowTooltip, cx } from '../ui';
import { NavItem } from './ProjectGroupRow';
import { pluginRailViewKey, usePinnedPluginViews } from './usePinnedPluginViews';

export interface PluginRailNavSectionProps {
  views: PluginUiViewDescriptor[];
  activeViewIsPlugin: boolean;
  activePluginViewKey: string | null;
  onSelectPluginView?: (view: PluginUiViewDescriptor) => void;
  onOpenPlugins?: () => void;
}

/** Left-rail plugin views list with overflow popover and per-view pin toggles. */
export const PluginRailNavSection = memo(function PluginRailNavSection({
  views,
  activeViewIsPlugin,
  activePluginViewKey,
  onSelectPluginView,
  onOpenPlugins,
}: PluginRailNavSectionProps) {
  const { t } = useI18n();
  const [menuOpen, setMenuOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const { pinnedViews, overflowViews, pinnedKeySet, togglePin } = usePinnedPluginViews(views);

  if (views.length === 0) return null;

  const activeIsOverflow =
    activeViewIsPlugin &&
    Boolean(activePluginViewKey) &&
    overflowViews.some((v) => pluginRailViewKey(v) === activePluginViewKey);
  const showOverflowTrigger = overflowViews.length > 0 || views.length > 2;

  return (
    <div className="flex flex-col gap-rel-tight">
      {pinnedViews.map((pv) => {
        const key = pluginRailViewKey(pv);
        return (
          <NavItem
            key={key}
            icon={pv.icon ?? 'widgets'}
            label={pv.title}
            active={activeViewIsPlugin && activePluginViewKey === key}
            onClick={() => onSelectPluginView?.(pv)}
          />
        );
      })}

      {showOverflowTrigger && (
        <button
          ref={triggerRef}
          type="button"
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          onClick={() => setMenuOpen((o) => !o)}
          className={cx(
            'flex w-full items-center gap-2 rounded-md px-2 py-2 text-left',
            'transition-colors duration-state-change ease-state-change',
            menuOpen || activeIsOverflow
              ? 'bg-surface-container text-on-surface'
              : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
          )}
        >
          <Icon name="apps" size={16} className="shrink-0 text-on-surface-variant" />
          <span className="min-w-0 flex-1 truncate font-label text-label-md text-on-surface">
            {t('nav.pluginViewsMore')}
          </span>
          {overflowViews.length > 0 && (
            <span className="shrink-0 rounded-full bg-surface-container-high px-2 py-0 font-code text-[11px] text-on-surface-variant tabular-nums">
              +{overflowViews.length}
            </span>
          )}
          <Icon
            name={menuOpen ? 'expand_less' : 'expand_more'}
            size={14}
            className="shrink-0 text-on-surface-variant"
          />
        </button>
      )}

      <AnchoredPopover
        open={menuOpen}
        anchorRef={triggerRef}
        onClose={() => setMenuOpen(false)}
        preferredSide="bottom"
        align="start"
        role="menu"
        ariaLabel={t('nav.pluginViewsMenuTitle')}
        className="w-[264px] p-1"
      >
        <div className="flex items-center justify-between px-2 py-1">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('nav.pluginViewsMenuTitle')}
          </span>
          <span className="font-code text-[11px] text-on-surface-variant tabular-nums">
            {views.length}
          </span>
        </div>

        <div className="flex flex-col divide-y divide-hairline/60">
          {views.map((pv) => {
            const key = pluginRailViewKey(pv);
            const pinned = pinnedKeySet.has(key);
            const active = activeViewIsPlugin && activePluginViewKey === key;
            return (
              <div
                key={key}
                className={cx(
                  'flex min-w-0 items-center gap-1 rounded-lg px-2 py-1 transition-colors',
                  active ? 'bg-surface-container' : 'hover:bg-surface-container-low',
                )}
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    onSelectPluginView?.(pv);
                    setMenuOpen(false);
                  }}
                  className="flex min-w-0 flex-1 items-center gap-2 py-1 text-left"
                >
                  <Icon
                    name={pv.icon ?? 'widgets'}
                    size={16}
                    className="shrink-0 text-on-surface-variant"
                  />
                  <div className="flex min-w-0 flex-1 flex-col">
                    <OverflowTooltip
                      text={pv.title}
                      className="font-label text-label-md text-on-surface"
                    />
                    <OverflowTooltip
                      text={pv.plugin_id}
                      className="font-code text-[11px] text-on-surface-variant"
                    />
                  </div>
                </button>
                <IconButton
                  icon="push_pin"
                  size={15}
                  label={pinned ? t('nav.unpinPluginView') : t('nav.pinPluginView')}
                  className={cx(
                    'shrink-0',
                    pinned ? 'text-primary' : 'text-on-surface-variant opacity-60 hover:opacity-100',
                  )}
                  onClick={(e) => {
                    e.stopPropagation();
                    togglePin(key);
                  }}
                />
              </div>
            );
          })}
        </div>

        {onOpenPlugins && (
          <div className="mt-1 border-t border-hairline pt-1">
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                onOpenPlugins();
              }}
              className="flex w-full items-center gap-2 rounded-lg px-2 py-1 text-left font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="extension" size={14} className="shrink-0" />
              <span className="truncate">{t('nav.managePlugins')}</span>
            </button>
          </div>
        )}
      </AnchoredPopover>
    </div>
  );
});
