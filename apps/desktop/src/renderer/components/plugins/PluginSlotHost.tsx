/**
 * PluginSlotHost — Hierarchical Slot Tree renderer supporting the 4 safe
 * composition modes (`list`, `keyed`, `single`, `chain`) and Protected Core
 * Slot guards (`core.*`).
 *
 * Pure RPC component: consumes normalized `PluginUiEntry` / `PluginUiViewDescriptor`
 * arrays from `plugin.ui.list` and mounts `DeclarativeUiRenderer` or
 * `SandboxedWebview` (`<iframe sandbox="allow-scripts">`).
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ActivityEvent,
  PluginUiLayer,
  PluginUiSlot,
  PluginUiViewDescriptor,
  SlotConflict,
  SlotCompositionMode,
} from '../../../rpc/protocol';
import { Icon, Tooltip, cx } from '../ui';
import { useI18n } from '../../i18n';
import { DeclarativeUiRenderer } from './DeclarativeUiRenderer';
import { SandboxedWebview } from './SandboxedWebview';

export const SLOT_ALIASES: Record<string, string> = {
  left_rail_view: 'workbench.left_rail',
  side_panel: 'workbench.side_panel',
  inspector_tab: 'inspector.tabs',
  thread_item: 'conversation.item',
  status_hud: 'status_bar.right',
  settings_panel: 'settings.sections',
  settings_section: 'settings.section',
  composer_companion: 'conversation.composer.above',
  floating_widget: 'workbench.overlay',
  companion_window: 'workbench.companion_window',
};

export function isProtectedCoreSlot(slot: string): boolean {
  const s = slot.trim().toLowerCase();
  return s === 'core' || s.startsWith('core.');
}

export function normalizeSlotPath(slot: string): string {
  const trimmed = slot.trim();
  return SLOT_ALIASES[trimmed] ?? trimmed;
}

export function entryLayer(entry: PluginUiViewDescriptor): PluginUiLayer {
  const raw = entry.layer ?? entry.kind;
  return raw === 'webview' ? 'webview' : 'declarative';
}

export function resolveSlotEntries(
  entries: PluginUiViewDescriptor[],
  slot: string,
  mode: SlotCompositionMode = 'list',
  slotKey?: string | null,
): PluginUiViewDescriptor[] {
  const target = normalizeSlotPath(slot);
  if (isProtectedCoreSlot(target)) return [];

  const matched = entries.filter((e) => {
    const canonical = normalizeSlotPath(e.canonical_slot ?? e.slot);
    if (isProtectedCoreSlot(canonical)) return false;
    if (canonical !== target) return false;
    if (mode === 'keyed') {
      return Boolean(slotKey && e.slot_key === slotKey);
    }
    return true;
  });

  const sorted = [...matched].sort((a, b) => {
    const oa = a.order ?? 100;
    const ob = b.order ?? 100;
    if (oa !== ob) return oa - ob;
    const pa = a.plugin_id.localeCompare(b.plugin_id);
    if (pa !== 0) return pa;
    return a.view_id.localeCompare(b.view_id);
  });

  if (mode === 'single' || mode === 'keyed') {
    return sorted.slice(0, 1);
  }
  return sorted;
}

interface Props {
  client: TobiRpcClient;
  entries: PluginUiViewDescriptor[];
  conflicts?: SlotConflict[];
  slot: string;
  mode?: SlotCompositionMode;
  slotKey?: string | null;
  threadId?: string | null;
  compact?: boolean;
  /** Optional sanitized activity stream pushed to webview companions. */
  activity?: ActivityEvent | null;
  /** Extra params forwarded to `plugin.ui.render` (e.g. tool_call metadata). */
  renderParams?: Record<string, unknown>;
  /** Min height for webview slots in this mount point. */
  webviewMinHeight?: number;
  /** Fallback ReactNode rendered when slot is empty or a `chain` handler returns `handled=false`. */
  fallback?: ReactNode;
  onNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
  className?: string;
  itemClassName?: string;
}

export function PluginSlotHost({
  client,
  entries,
  conflicts = [],
  slot,
  mode = 'list',
  slotKey,
  threadId,
  compact = false,
  activity,
  renderParams,
  webviewMinHeight = 140,
  fallback = null,
  onNotify,
  className,
  itemClassName,
}: Props) {
  const { t } = useI18n();
  const canonicalSlot = useMemo(() => normalizeSlotPath(slot), [slot]);
  const resolved = useMemo(
    () => resolveSlotEntries(entries, canonicalSlot, mode, slotKey),
    [canonicalSlot, entries, mode, slotKey],
  );
  const [chainIndex, setChainIndex] = useState(0);

  const signature = resolved.map((e) => `${e.plugin_id}:${e.view_id}`).join('|');
  useEffect(() => {
    setChainIndex(0);
  }, [signature, slotKey]);

  const activeConflict = useMemo(() => {
    if (mode !== 'single' && mode !== 'keyed') return null;
    return (
      conflicts.find((c) => {
        if (normalizeSlotPath(c.slot) !== canonicalSlot) return false;
        if (mode === 'keyed') return c.slot_key === slotKey;
        return true;
      }) ?? null
    );
  }, [canonicalSlot, conflicts, mode, slotKey]);

  if (resolved.length === 0) {
    return <>{fallback}</>;
  }

  if (mode === 'chain') {
    const candidate = resolved[chainIndex];
    if (!candidate) {
      return <>{fallback}</>;
    }
    const layer = entryLayer(candidate);
    if (layer === 'webview') {
      return (
        <div className={className}>
          <SandboxedWebview
            key={`${candidate.plugin_id}:${candidate.view_id}`}
            client={client}
            pluginId={candidate.plugin_id}
            viewId={candidate.view_id}
            slot={canonicalSlot as PluginUiSlot}
            threadId={threadId}
            title={candidate.title}
            activity={activity}
            onNotify={onNotify}
            minHeight={webviewMinHeight}
          />
        </div>
      );
    }
    return (
      <div className={className}>
        <DeclarativeUiRenderer
          key={`${candidate.plugin_id}:${candidate.view_id}`}
          client={client}
          pluginId={candidate.plugin_id}
          viewId={candidate.view_id}
          threadId={threadId}
          compact={compact}
          renderParams={renderParams}
          onUnhandled={() => setChainIndex((i) => i + 1)}
          onNotify={onNotify}
        />
      </div>
    );
  }

  return (
    <div className={cx('flex flex-col gap-2', className)}>
      {activeConflict && (
        <Tooltip
          label={
            activeConflict.message ??
            t('pluginUi.slotConflictDesc', {
              slot: canonicalSlot,
              count: activeConflict.shadowed?.length ?? 1,
            })
          }
        >
          <span className="inline-flex items-center gap-1 self-start rounded-full border border-hairline bg-surface-container-low px-2 py-0 font-label text-label-sm text-on-surface-variant">
            <Icon name="warning" size={12} />
            <span>{t('pluginUi.slotConflict')}</span>
          </span>
        </Tooltip>
      )}
      {resolved.map((entry) => {
        const layer = entryLayer(entry);
        return (
          <div key={`${entry.plugin_id}:${entry.view_id}`} className={itemClassName}>
            {layer === 'webview' ? (
              <SandboxedWebview
                client={client}
                pluginId={entry.plugin_id}
                viewId={entry.view_id}
                slot={canonicalSlot as PluginUiSlot}
                threadId={threadId}
                title={entry.title}
                activity={activity}
                onNotify={onNotify}
                minHeight={webviewMinHeight}
              />
            ) : (
              <DeclarativeUiRenderer
                client={client}
                pluginId={entry.plugin_id}
                viewId={entry.view_id}
                threadId={threadId}
                compact={compact}
                renderParams={renderParams}
                onNotify={onNotify}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
