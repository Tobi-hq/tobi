/**
 * Lazy-loaded `Inspector` wrapper subscribing to `StreamStore` terminal lines
 * only while the inspector workbench is open.
 */
import { Suspense, lazy, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ProviderSummary, Thread, WidgetPayload } from '../../../rpc/protocol';
import { useStreamTerminalLines, type StreamStore } from '../../state/stream';
import type { InspectorTabRequest } from '../Inspector';
import type { PlanDocument } from '../inspector/FilesPanes';

const LazyInspector = lazy(() =>
  import('../Inspector').then((m) => ({ default: m.Inspector })),
);

export interface AppInspectorSlotProps {
  open: boolean;
  client: TobiRpcClient;
  thread: Thread;
  providers: ProviderSummary[];
  selectedProvider: string | undefined;
  selectedModel: string | undefined;
  sendShortcut: 'enter' | 'ctrl-enter';
  vimMode: boolean;
  streamStore: StreamStore;
  onClose: () => void;
  onOpenPlugins: () => void;
  onOpenThread?: (threadId: string) => void;
  refreshToken: number;
  tabRequest: InspectorTabRequest | null;
  planDoc: PlanDocument | null;
  widgetDoc?: WidgetPayload | null;
  onSendWidgetPrompt?: (text: string) => void;
}

/** Defer mounting `Inspector` until first open and isolate terminal-line updates. */
export function AppInspectorSlot({
  open,
  client,
  thread,
  providers,
  selectedProvider,
  selectedModel,
  sendShortcut,
  vimMode,
  streamStore,
  onClose,
  onOpenPlugins,
  onOpenThread,
  refreshToken,
  tabRequest,
  planDoc,
  widgetDoc = null,
  onSendWidgetPrompt,
}: AppInspectorSlotProps) {
  const [everOpened, setEverOpened] = useState(open);
  useEffect(() => {
    if (open) setEverOpened(true);
  }, [open]);

  const terminalLines = useStreamTerminalLines(streamStore, open);

  if (!everOpened) return null;
  return (
    <Suspense fallback={null}>
      <LazyInspector
        open={open}
        client={client}
        threadId={thread.thread_id}
        rootThreadId={thread.subagent_meta && thread.parent_thread_id ? thread.parent_thread_id : thread.thread_id}
        threadTitle={thread.title}
        workspaceRoot={thread.workspace_root}
        providers={providers}
        provider={thread.provider ?? selectedProvider}
        model={thread.model ?? selectedModel}
        sendShortcut={sendShortcut}
        vimMode={vimMode}
        terminalLines={terminalLines}
        onClose={onClose}
        onOpenPlugins={onOpenPlugins}
        onOpenThread={onOpenThread}
        refreshToken={refreshToken}
        tabRequest={tabRequest}
        planDoc={planDoc}
        widgetDoc={widgetDoc}
        onSendWidgetPrompt={onSendWidgetPrompt}
      />
    </Suspense>
  );
}
