/**
 * Shared types and catalog metadata for the Inspector right-hand workbench.
 */
import type { PluginUiViewDescriptor } from '../../../rpc/protocol';
import type { MsgKey } from '../../i18n';

export type TabKind =
  | 'launcher'
  | 'review'
  | 'context'
  | 'sandbox'
  | 'files'
  | 'file'
  | 'terminal'
  | 'browser'
  | 'btw'
  | 'swarm'
  | 'tasks'
  | 'plugins'
  | 'widget'
  | 'plugin_view';

export interface WorkbenchTab {
  id: string;
  kind: TabKind;
  title: string;
  filePath?: string;
  url?: string;
  pluginView?: PluginUiViewDescriptor;
}

export interface InspectorCachedFile {
  content: string;
  total_lines: number;
  truncated: boolean;
}

export interface InspectorReviewTurnRequest {
  turnId: string;
  turnPrompt: string;
  files: string[];
  focusFile?: string;
}

export interface InspectorTabRequest {
  kind:
    | 'launcher'
    | 'review'
    | 'context'
    | 'sandbox'
    | 'browser'
    | 'btw'
    | 'terminal'
    | 'swarm'
    | 'tasks'
    | 'file'
    | 'files'
    | 'plan'
    | 'widget'
    | 'next_tab'
    | 'prev_tab';
  prefill?: string;
  filePath?: string;
  autoSubmit?: boolean;
  reviewTurn?: InspectorReviewTurnRequest;
  threadId?: string;
  nonce: number;
}

export const TOOL_CATALOG: {
  kind: Exclude<TabKind, 'launcher' | 'file' | 'plugin_view'>;
  titleKey: MsgKey;
  descKey: MsgKey;
  icon: string;
}[] = [
  { kind: 'review', titleKey: 'workbench.review', descKey: 'workbench.reviewDesc', icon: 'difference' },
  { kind: 'context', titleKey: 'workbench.context', descKey: 'workbench.contextDesc', icon: 'donut_small' },
  { kind: 'sandbox', titleKey: 'workbench.sandbox', descKey: 'workbench.sandboxDesc', icon: 'deployed_code' },
  { kind: 'widget', titleKey: 'workbench.widget', descKey: 'workbench.widgetDesc', icon: 'auto_awesome' },
  { kind: 'files', titleKey: 'workbench.openFile', descKey: 'workbench.openFileDesc', icon: 'description' },
  { kind: 'terminal', titleKey: 'workbench.terminal', descKey: 'workbench.terminalDesc', icon: 'terminal' },
  { kind: 'browser', titleKey: 'workbench.browser', descKey: 'workbench.browserDesc', icon: 'public' },
  { kind: 'btw', titleKey: 'workbench.sideQuestion', descKey: 'workbench.sideQuestionDesc', icon: 'chat_add_on' },
  { kind: 'swarm', titleKey: 'workbench.swarm', descKey: 'workbench.swarmDesc', icon: 'hub' },
  { kind: 'tasks', titleKey: 'workbench.tasks', descKey: 'workbench.tasksDesc', icon: 'playlist_play' },
  { kind: 'plugins', titleKey: 'workbench.plugins', descKey: 'workbench.pluginsDesc', icon: 'extension' },
];

/** Resolve the Material icon name for a workbench tab. */
export function iconForTabKind(kind: TabKind, pluginView?: PluginUiViewDescriptor): string {
  if (kind === 'launcher') return 'tab';
  if (kind === 'file') return 'description';
  if (kind === 'plugin_view') return pluginView?.icon ?? 'widgets';
  return TOOL_CATALOG.find((t) => t.kind === kind)?.icon ?? 'tab';
}
