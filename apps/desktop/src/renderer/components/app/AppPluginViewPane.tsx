/**
 * Full-page plugin view pane (`view === 'plugin_view'`) with lazy-loaded
 * declarative and sandboxed-webview renderers.
 */
import { Suspense, lazy, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { PluginUiViewDescriptor } from '../../../rpc/protocol';
import { Icon, ScrollArea, WindowControls } from '../ui';

const LazySandboxedWebview = lazy(() =>
  import('../plugins/SandboxedWebview').then((m) => ({ default: m.SandboxedWebview })),
);
const LazyDeclarativeUiRenderer = lazy(() =>
  import('../plugins/DeclarativeUiRenderer').then((m) => ({ default: m.DeclarativeUiRenderer })),
);

export interface AppPluginViewPaneProps {
  client: TobiRpcClient;
  activePluginView: PluginUiViewDescriptor;
  threadId?: string;
  railControls: ReactNode;
  onPluginNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
}

/** Render a standalone left-rail plugin view with lazy UI layer loading. */
export function AppPluginViewPane({
  client,
  activePluginView,
  threadId,
  railControls,
  onPluginNotify,
}: AppPluginViewPaneProps) {
  return (
    <main
      key={`view:plugin:${activePluginView.plugin_id}:${activePluginView.view_id}`}
      className="tobi-view-in flex min-w-0 flex-1 flex-col bg-surface-container-lowest"
    >
      <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-gutter-md border-b border-hairline px-gutter-md">
        <div className="flex items-center gap-gutter-xs">
          {railControls}
          <Icon name={activePluginView.icon ?? 'widgets'} size={16} className="text-on-surface-variant" />
          <span className="font-title text-title-sm text-on-surface">{activePluginView.title}</span>
          <span className="font-code text-code-sm text-on-surface-variant">{activePluginView.plugin_id}</span>
        </div>
        <WindowControls />
      </header>
      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex min-h-0 flex-1 flex-col p-gutter-lg"
      >
        <Suspense fallback={null}>
          {(activePluginView.layer ?? activePluginView.kind) === 'webview' ? (
            <LazySandboxedWebview
              key={`${activePluginView.plugin_id}:${activePluginView.view_id}`}
              client={client}
              pluginId={activePluginView.plugin_id}
              viewId={activePluginView.view_id}
              slot="left_rail_view"
              threadId={threadId}
              title={activePluginView.title}
              onNotify={(msg) => onPluginNotify(msg, 'info')}
              className="flex-1"
              minHeight={420}
            />
          ) : (
            <div className="mx-auto w-full max-w-5xl">
              <LazyDeclarativeUiRenderer
                key={`${activePluginView.plugin_id}:${activePluginView.view_id}`}
                client={client}
                pluginId={activePluginView.plugin_id}
                viewId={activePluginView.view_id}
                threadId={threadId}
                onNotify={(msg, lvl) => onPluginNotify(msg, lvl)}
              />
            </div>
          )}
        </Suspense>
      </ScrollArea>
    </main>
  );
}
