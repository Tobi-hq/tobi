/**
 * usePinnedPluginViews — shared persisted pin state for plugin left-rail
 * views (`sidebar_view`), synchronized across `LeftRail` and `PluginsView`.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { PluginUiViewDescriptor } from '../../../rpc/protocol';
import { loadPinnedPluginViews, persistPinnedPluginViews } from '../app/storage';

const SYNC_EVENT = 'tobi:pinned-plugin-views-changed';
export const DEFAULT_VISIBLE_PLUGIN_RAIL_VIEWS = 2;

export function pluginRailViewKey(view: Pick<PluginUiViewDescriptor, 'plugin_id' | 'view_id'>): string {
  return `${view.plugin_id}:${view.view_id}`;
}

/**
 * Partition plugin rail views into directly visible pinned views and overflow
 * views folded into the popover menu.
 */
export function resolvePinnedRailViews(
  views: PluginUiViewDescriptor[],
  pinnedKeys: string[] | null,
  defaultVisible = DEFAULT_VISIBLE_PLUGIN_RAIL_VIEWS,
): {
  pinnedViews: PluginUiViewDescriptor[];
  overflowViews: PluginUiViewDescriptor[];
  pinnedKeySet: Set<string>;
} {
  if (views.length === 0) {
    return { pinnedViews: [], overflowViews: [], pinnedKeySet: new Set() };
  }
  const effectiveKeys =
    pinnedKeys === null
      ? views.slice(0, defaultVisible).map(pluginRailViewKey)
      : pinnedKeys;
  const pinnedKeySet = new Set(effectiveKeys);
  const pinnedViews: PluginUiViewDescriptor[] = [];
  const overflowViews: PluginUiViewDescriptor[] = [];
  for (const v of views) {
    if (pinnedKeySet.has(pluginRailViewKey(v))) pinnedViews.push(v);
    else overflowViews.push(v);
  }
  return { pinnedViews, overflowViews, pinnedKeySet };
}

/** Manage pinned left-rail plugin views with cross-view `localStorage` sync. */
export function usePinnedPluginViews(views: PluginUiViewDescriptor[]) {
  const [pinnedKeys, setPinnedKeys] = useState<string[] | null>(() => loadPinnedPluginViews());

  useEffect(() => {
    const onSync = (ev: Event) => {
      const detail = (ev as CustomEvent<string[] | undefined>).detail;
      if (Array.isArray(detail)) {
        setPinnedKeys(detail);
        return;
      }
      setPinnedKeys(loadPinnedPluginViews());
    };
    window.addEventListener(SYNC_EVENT, onSync);
    return () => window.removeEventListener(SYNC_EVENT, onSync);
  }, []);

  const resolved = useMemo(() => resolvePinnedRailViews(views, pinnedKeys), [views, pinnedKeys]);

  const togglePin = useCallback(
    (key: string) => {
      const baseKeys =
        pinnedKeys === null
          ? views.slice(0, DEFAULT_VISIBLE_PLUGIN_RAIL_VIEWS).map(pluginRailViewKey)
          : pinnedKeys;
      const next = baseKeys.includes(key)
        ? baseKeys.filter((k) => k !== key)
        : [...baseKeys, key];
      persistPinnedPluginViews(next);
      setPinnedKeys(next);
      window.dispatchEvent(new CustomEvent(SYNC_EVENT, { detail: next }));
    },
    [pinnedKeys, views],
  );

  return {
    ...resolved,
    togglePin,
  };
}
