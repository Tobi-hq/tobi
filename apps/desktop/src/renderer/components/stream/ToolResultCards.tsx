/**
 * ToolResultCards — native clickable file/result cards declared by plugin
 * `ToolResult.cards` in the conversation stream.
 *
 * Clicking a card with `action.type === 'open_side_panel'` opens the target
 * plugin view in `SidePanelDrawer` and forwards `action.params` via
 * `tobi:side_panel:open`.
 */
import { memo, useMemo } from 'react';
import type { ToolCallItem } from '../../../rpc/protocol';
import { dispatchOpenSidePanel } from '../plugins/sandboxedWebviewHelpers';
import { Icon, Tag } from '../ui';

export interface ToolResultCardActionData {
  type: 'open_side_panel';
  plugin_id: string;
  view_id?: string;
  params?: Record<string, unknown>;
}

export interface ToolResultCardData {
  key: string;
  kind: string;
  title: string;
  subtitle?: string;
  path?: string;
  icon?: string;
  badge?: string;
  action?: ToolResultCardActionData;
}

function inferCardIcon(card: { icon?: string; path?: string; kind?: string }): string {
  if (card.icon && card.icon.trim()) return card.icon.trim();
  const p = (card.path ?? '').toLowerCase();
  if (p.endsWith('.xlsx') || p.endsWith('.xls') || p.endsWith('.csv') || p.endsWith('.univer')) {
    return 'table_chart';
  }
  if (p.endsWith('.pptx') || p.endsWith('.ppt')) return 'slideshow';
  if (p.endsWith('.docx') || p.endsWith('.doc') || p.endsWith('.md') || p.endsWith('.pdf')) {
    return 'description';
  }
  if (card.kind === 'canvas_card' || card.kind === 'preview_card') return 'dashboard';
  return 'insert_drive_file';
}

/** Extract and sanitize pure-data `cards` from completed tool call results. */
export function extractToolResultCards(calls: readonly ToolCallItem[]): ToolResultCardData[] {
  const out: ToolResultCardData[] = [];
  for (const call of calls) {
    const res =
      call.result && typeof call.result === 'object' && !Array.isArray(call.result)
        ? (call.result as Record<string, unknown>)
        : null;
    const rawCards = res && Array.isArray(res.cards) ? res.cards : null;
    if (!rawCards || rawCards.length === 0) continue;

    rawCards.forEach((raw, idx) => {
      if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return;
      const rec = raw as Record<string, unknown>;
      const title = typeof rec.title === 'string' ? rec.title.trim() : '';
      if (!title) return;
      const kind = typeof rec.kind === 'string' && rec.kind.trim() ? rec.kind.trim() : 'file_card';
      const subtitle = typeof rec.subtitle === 'string' ? rec.subtitle.trim() : undefined;
      const path = typeof rec.path === 'string' ? rec.path.trim() : undefined;
      const icon = typeof rec.icon === 'string' ? rec.icon.trim() : undefined;
      const badge = typeof rec.badge === 'string' ? rec.badge.trim() : undefined;

      let action: ToolResultCardActionData | undefined;
      if (rec.action && typeof rec.action === 'object' && !Array.isArray(rec.action)) {
        const act = rec.action as Record<string, unknown>;
        const pluginId = typeof act.plugin_id === 'string' ? act.plugin_id.trim() : '';
        if (act.type === 'open_side_panel' && pluginId) {
          action = {
            type: 'open_side_panel',
            plugin_id: pluginId,
            view_id: typeof act.view_id === 'string' && act.view_id.trim() ? act.view_id.trim() : undefined,
            params:
              act.params && typeof act.params === 'object' && !Array.isArray(act.params)
                ? (act.params as Record<string, unknown>)
                : undefined,
          };
        }
      }

      out.push({
        key: `${call.item_id}:card:${idx}`,
        kind,
        title,
        subtitle,
        path,
        icon,
        badge,
        action,
      });
    });
  }
  return out;
}

export const ToolResultCards = memo(function ToolResultCards({
  calls,
  onOpenFile,
}: {
  calls: readonly ToolCallItem[];
  onOpenFile?: (relPath: string) => void;
}) {
  const cards = useMemo(() => extractToolResultCards(calls), [calls]);
  if (cards.length === 0) return null;

  return (
    <div className="mt-2 flex flex-col gap-2">
      {cards.map((card) => {
        const clickable = Boolean(card.action || (card.path && onOpenFile));
        const iconName = inferCardIcon(card);
        const handleClick = () => {
          if (card.action?.type === 'open_side_panel') {
            dispatchOpenSidePanel({
              pluginId: card.action.plugin_id,
              viewId: card.action.view_id,
              params: card.action.params,
            });
            return;
          }
          if (card.path && onOpenFile) {
            onOpenFile(card.path);
          }
        };

        return (
          <button
            key={card.key}
            type="button"
            disabled={!clickable}
            onClick={clickable ? handleClick : undefined}
            className="group flex w-full items-center justify-between gap-3 rounded-xl border border-hairline bg-surface-container-low px-3 py-2 text-left transition-colors duration-state-change ease-state-change hover:border-outline-variant hover:bg-surface-container disabled:cursor-default disabled:hover:border-hairline disabled:hover:bg-surface-container-low"
          >
            <div className="flex min-w-0 items-center gap-3">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-hairline bg-surface-container-lowest text-primary">
                <Icon name={iconName} size={17} />
              </span>
              <div className="flex min-w-0 flex-col">
                <div className="flex items-center gap-2">
                  <span className="truncate font-label text-label-md text-on-surface">
                    {card.title}
                  </span>
                  {card.badge && <Tag tone="neutral">{card.badge}</Tag>}
                </div>
                {(card.subtitle || card.path) && (
                  <span className="truncate font-code text-code-sm text-on-surface-variant">
                    {card.subtitle || card.path}
                  </span>
                )}
              </div>
            </div>
            {clickable && (
              <Icon
                name="open_in_new"
                size={15}
                className="shrink-0 text-on-surface-variant transition-transform group-hover:translate-x-0.5 group-hover:text-on-surface"
              />
            )}
          </button>
        );
      })}
    </div>
  );
});
