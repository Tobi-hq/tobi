/**
 * InspectorLauncher — New Tab grid of built-in workbench tools, plugin views,
 * and recent background tasks/subagents.
 */
import { memo, useMemo } from 'react';
import type {
  BackgroundTaskRecord,
  PluginUiViewDescriptor,
  SubagentRunRecord,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, ScrollArea, cx } from '../ui';
import { TOOL_CATALOG, type TabKind } from './inspectorTypes';

export interface InspectorLauncherProps {
  pluginViews: PluginUiViewDescriptor[];
  tasks: BackgroundTaskRecord[];
  runs: SubagentRunRecord[];
  onOpenTool: (kind: Exclude<TabKind, 'launcher' | 'file' | 'plugin_view'>) => void;
  onOpenPluginView: (view: PluginUiViewDescriptor) => void;
}

/** Render the Inspector New Tab launcher grid and background task summary. */
export const InspectorLauncher = memo(function InspectorLauncher({
  pluginViews,
  tasks,
  runs,
  onOpenTool,
  onOpenPluginView,
}: InspectorLauncherProps) {
  const { t } = useI18n();

  const recentBgItems = useMemo(() => {
    type LauncherBgItem = {
      id: string;
      kind: 'task' | 'subagent';
      status: string;
      label: string;
      startedAt: number;
    };
    const merged: LauncherBgItem[] = [
      ...tasks.map((tk) => ({
        id: `t:${tk.task_id}`,
        kind: 'task' as const,
        status: tk.status,
        label: tk.label || tk.command,
        startedAt: Number(tk.started_at ?? 0),
      })),
      ...runs.map((r) => ({
        id: `s:${r.run_id}`,
        kind: 'subagent' as const,
        status: r.status,
        label: r.role ? `${r.role}: ${r.goal}` : r.goal,
        startedAt: Number(r.started_at ?? 0),
      })),
    ];
    merged.sort((a, b) => {
      const aRun = a.status === 'running' ? 1 : 0;
      const bRun = b.status === 'running' ? 1 : 0;
      if (aRun !== bRun) return bRun - aRun;
      return b.startedAt - a.startedAt;
    });
    return { items: merged, total: merged.length };
  }, [runs, tasks]);

  return (
    <ScrollArea
      axis="y"
      noEndClearance
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="flex flex-1 flex-col items-center justify-center bg-surface-container-lowest p-gutter-xl"
    >
      <div className="flex w-full max-w-sm flex-col gap-5">
        <div className="grid w-full grid-cols-2 gap-2">
          {TOOL_CATALOG.map((tool) => (
            <button
              key={tool.kind}
              type="button"
              onClick={() => onOpenTool(tool.kind)}
              className="flex items-center gap-2 rounded-xl border border-hairline bg-surface-container-low/70 px-3 py-2 text-left transition-colors hover:border-outline-variant hover:bg-surface-container"
            >
              <Icon name={tool.icon} size={16} className="shrink-0 text-on-surface-variant" />
              <span className="truncate font-label text-label-md text-on-surface">
                {t(tool.titleKey)}
              </span>
            </button>
          ))}
          {pluginViews.map((pv) => (
            <button
              key={`${pv.plugin_id}:${pv.view_id}`}
              type="button"
              onClick={() => onOpenPluginView(pv)}
              className="flex items-center gap-2 rounded-xl border border-hairline bg-surface-container-low/70 px-3 py-2 text-left transition-colors hover:border-outline-variant hover:bg-surface-container"
            >
              <Icon
                name={pv.icon ?? 'widgets'}
                size={16}
                className="shrink-0 text-on-surface-variant"
              />
              <span className="truncate font-label text-label-md text-on-surface">
                {pv.title || pv.view_id}
              </span>
            </button>
          ))}
        </div>

        {recentBgItems.total > 0 && (
          <div className="rounded-xl border border-hairline bg-surface-container-low/60 p-inset-sm flex flex-col gap-rel-related">
            <div className="flex items-center justify-between gap-rel-related">
              <div className="flex items-center gap-rel-related">
                <span className="font-label text-label-md text-on-surface">
                  {t('workbench.backgroundTasks')}
                </span>
                <span className="rounded-full bg-surface-container px-inset-xs py-0 leading-4 font-code text-[11px] tabular-nums text-on-surface-variant">
                  {recentBgItems.total}
                </span>
              </div>
            </div>
            <div className="flex flex-col gap-rel-tight">
              {recentBgItems.items.slice(0, 5).map((item) => {
                const isRun = item.status === 'running';
                const isFail =
                  item.status === 'failed' ||
                  item.status === 'killed' ||
                  item.status === 'cancelled';
                const iconName = isRun
                  ? 'progress_activity'
                  : isFail
                    ? 'cancel'
                    : item.kind === 'subagent'
                      ? 'smart_toy'
                      : 'terminal';
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onOpenTool(item.kind === 'subagent' ? 'swarm' : 'tasks')}
                    className="flex w-full items-center gap-rel-related rounded-md px-inset-xs py-inset-micro text-left text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                  >
                    <Icon
                      name={iconName}
                      size={14}
                      spin={isRun}
                      className={cx(
                        'shrink-0',
                        isRun
                          ? 'text-status-running'
                          : isFail
                            ? 'text-on-surface-variant/70'
                            : 'text-on-surface-variant',
                      )}
                    />
                    <span className="min-w-0 flex-1 truncate font-body text-body-sm text-on-surface">
                      {item.label}
                    </span>
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={() =>
                onOpenTool(runs.length > 0 && tasks.length === 0 ? 'swarm' : 'tasks')
              }
              className="self-start px-inset-xs pt-rel-tight font-label text-label-sm text-on-surface-variant transition-colors hover:text-on-surface"
            >
              {t('workbench.viewAll')}
            </button>
          </div>
        )}
      </div>
    </ScrollArea>
  );
});
