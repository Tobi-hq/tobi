/**
 * Controlled plugin composer toolbar actions registry.
 *
 * Sandboxed plugin WebViews register declarative toolbar buttons via
 * `tobi:composer:register_action` / `tobi:composer:unregister_action` without
 * any direct host DOM access. Clicking a button sends
 * `tobi:composer:action_triggered` with the current draft text back to the
 * owning iframe.
 */

export const COMPOSER_ACTIONS_CHANGED_EVENT = 'tobi:composer-actions-changed';

export interface PluginComposerAction {
  /** Globally unique key: `${pluginId}:${actionId}`. */
  fullId: string;
  pluginId: string;
  viewId: string;
  actionId: string;
  label: string;
  icon?: string;
  tooltip?: string;
  disabled: boolean;
  onTrigger: (draft: string) => void;
}

const actionsRegistry = new Map<string, PluginComposerAction>();

function emitChanged(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(COMPOSER_ACTIONS_CHANGED_EVENT));
  }
}

/** Register or update a declarative plugin button in the composer toolbar. */
export function registerPluginComposerAction(params: {
  pluginId: string;
  viewId: string;
  id: string;
  label: string;
  icon?: string;
  tooltip?: string;
  disabled?: boolean;
  onTrigger: (draft: string) => void;
}): PluginComposerAction | null {
  const actionId = typeof params.id === 'string' ? params.id.trim() : '';
  const label = typeof params.label === 'string' ? params.label.trim() : '';
  if (!actionId || actionId.length > 128 || !label || label.length > 64) {
    return null;
  }
  const fullId = `${params.pluginId}:${actionId}`;
  const icon =
    typeof params.icon === 'string' && params.icon.trim() && params.icon.trim().length <= 64
      ? params.icon.trim()
      : undefined;
  const tooltip =
    typeof params.tooltip === 'string' && params.tooltip.trim()
      ? params.tooltip.trim().slice(0, 200)
      : undefined;

  const entry: PluginComposerAction = {
    fullId,
    pluginId: params.pluginId,
    viewId: params.viewId,
    actionId,
    label,
    icon,
    tooltip,
    disabled: Boolean(params.disabled),
    onTrigger: params.onTrigger,
  };
  actionsRegistry.set(fullId, entry);
  emitChanged();
  return entry;
}

/** Unregister a single plugin composer action by `(pluginId, actionId)`. */
export function unregisterPluginComposerAction(pluginId: string, actionId: string): boolean {
  const fullId = `${pluginId}:${actionId.trim()}`;
  const removed = actionsRegistry.delete(fullId);
  if (removed) emitChanged();
  return removed;
}

/** Unregister all composer actions owned by a plugin view (e.g. on WebView unmount). */
export function unregisterPluginComposerActionsForView(pluginId: string, viewId: string): void {
  let changed = false;
  for (const [key, entry] of actionsRegistry.entries()) {
    if (entry.pluginId === pluginId && entry.viewId === viewId) {
      actionsRegistry.delete(key);
      changed = true;
    }
  }
  if (changed) emitChanged();
}

/** Return a stable sorted snapshot of all live plugin composer actions. */
export function getPluginComposerActions(): PluginComposerAction[] {
  return Array.from(actionsRegistry.values()).sort((a, b) => a.fullId.localeCompare(b.fullId));
}

/** Clear all live plugin composer actions (intended for unit tests). */
export function clearPluginComposerActions(): void {
  actionsRegistry.clear();
}
