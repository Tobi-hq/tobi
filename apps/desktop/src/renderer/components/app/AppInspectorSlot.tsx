/**
 * Lazy-loaded `Inspector` wrapper keeping per-thread inspector workbenches
 * (tabs, terminals, opened files, side questions) independently alive across
 * thread switches via a bounded LRU pool while isolating terminal-line updates.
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

const MAX_KEPT_INSPECTORS = 6;
const EMPTY_TERMINAL_LINES: never[] = [];

interface MountedInspectorEntry {
  thread: Thread;
  planDoc: PlanDocument | null;
  widgetDoc: WidgetPayload | null;
}

export interface AppInspectorSlotProps {
  open: boolean;
  client: TobiRpcClient;
  thread: Thread;
  providers: ProviderSummary[];
  selectedProvider: string | undefined;
  selectedModel: string | undefined;
  sendShortcut: 'enter' | 'ctrl-enter';
  maxKept?: number;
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

/** Keep up to 6 per-thread `Inspector` instances alive and isolate active terminal-line updates. */
export function AppInspectorSlot({
  open,
  client,
  thread,
  providers,
  selectedProvider,
  selectedModel,
  sendShortcut,
  maxKept = MAX_KEPT_INSPECTORS,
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
  const [entries, setEntries] = useState<MountedInspectorEntry[]>(() =>
    open ? [{ thread, planDoc, widgetDoc }] : [],
  );

  const limit = Math.min(24, Math.max(1, Math.round(maxKept || MAX_KEPT_INSPECTORS)));

  useEffect(() => {
    setEntries((prev) => {
      const idx = prev.findIndex((e) => e.thread.thread_id === thread.thread_id);
      if (idx === -1) {
        if (!open) {
          return prev.length > limit ? prev.slice(prev.length - limit) : prev;
        }
        const next = [...prev, { thread, planDoc, widgetDoc }];
        return next.length > limit ? next.slice(next.length - limit) : next;
      }
      const existing = prev[idx];
      const updated: MountedInspectorEntry = {
        thread,
        planDoc: open ? planDoc : existing.planDoc,
        widgetDoc: open ? widgetDoc : existing.widgetDoc,
      };
      if (
        idx === prev.length - 1 &&
        prev.length <= limit &&
        existing.thread === updated.thread &&
        existing.planDoc === updated.planDoc &&
        existing.widgetDoc === updated.widgetDoc
      ) {
        return prev;
      }
      const rest = prev.filter((_, i) => i !== idx);
      const next = [...rest, updated];
      return next.length > limit ? next.slice(next.length - limit) : next;
    });
  }, [limit, open, planDoc, thread, widgetDoc]);

  const terminalLines = useStreamTerminalLines(streamStore, open);

  if (entries.length === 0) return null;
  return (
    <Suspense fallback={null}>
      {entries.map((entry) => {
        const isActiveThread = entry.thread.thread_id === thread.thread_id;
        const t = isActiveThread ? thread : entry.thread;
        return (
          <LazyInspector
            key={t.thread_id}
            open={open && isActiveThread}
            client={client}
            threadId={t.thread_id}
            rootThreadId={
              t.subagent_meta && t.parent_thread_id ? t.parent_thread_id : t.thread_id
            }
            threadTitle={t.title}
            workspaceRoot={t.workspace_root}
            providers={providers}
            provider={t.provider ?? selectedProvider}
            model={t.model ?? selectedModel}
            sendShortcut={sendShortcut}
            vimMode={vimMode}
            terminalLines={isActiveThread ? terminalLines : EMPTY_TERMINAL_LINES}
            onClose={onClose}
            onOpenPlugins={onOpenPlugins}
            onOpenThread={onOpenThread}
            refreshToken={isActiveThread ? refreshToken : 0}
            tabRequest={
              isActiveThread && (!tabRequest?.threadId || tabRequest.threadId === t.thread_id)
                ? tabRequest
                : null
            }
            planDoc={isActiveThread ? planDoc : entry.planDoc}
            widgetDoc={isActiveThread ? widgetDoc : entry.widgetDoc}
            onSendWidgetPrompt={onSendWidgetPrompt}
          />
        );
      })}
    </Suspense>
  );
}
