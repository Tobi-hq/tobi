import { act, renderHook } from '@testing-library/react';
import { createRef, useState, type ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { useComposerActions } from '../src/renderer/components/composer/useComposerActions';
import { useSplitPaneThread } from '../src/renderer/components/app/useSplitPaneThread';
import { useAppTurnActions } from '../src/renderer/components/app/useAppTurnActions';
import { useAppEffects } from '../src/renderer/components/app/useAppEffects';
import { useAppWorkspace } from '../src/renderer/components/app/useAppWorkspace';
import { ThreadView } from '../src/renderer/components/ThreadView';
import { createStreamStore, initialState, type StreamState } from '../src/renderer/state/stream';
import type { TobiRpcClient, TransportStatus } from '../src/rpc/client';
import type {
  PendingApproval,
  Thread,
  ThreadAttachResult,
  ThreadEventParams,
} from '../src/rpc/protocol';
import { FeedbackProvider } from '../src/renderer/components/ui';
import { I18nProvider } from '../src/renderer/i18n';
import { renderWithI18n } from './testUtils';

function Wrapper({ children }: { children: ReactNode }) {
  try {
    window.localStorage.setItem('tobi.desktop.locale', 'en');
  } catch {
    /* ignore */
  }
  return (
    <I18nProvider>
      <FeedbackProvider>{children}</FeedbackProvider>
    </I18nProvider>
  );
}

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (err: unknown) => void;
}

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeThread(threadId: string, overrides: Partial<Thread> = {}): Thread {
  return {
    thread_id: threadId,
    workspace_root: '/ws',
    title: `Thread ${threadId}`,
    created_at: '2026-12-18T00:00:00Z',
    updated_at: '2026-12-18T00:00:00Z',
    sandbox_policy: 'workspace-write',
    approval_policy: 'on-request',
    provider: 'openai',
    model: 'gpt-4o',
    reasoning_effort: null,
    plan_mode: false,
    goal_mode: false,
    llm_auto_approve: false,
    head_seq: 0,
    ...overrides,
  };
}

function makeAttachResult(thread: Thread, replay: ThreadEventParams[] = []): ThreadAttachResult {
  return {
    thread,
    replay,
    head_seq: thread.head_seq ?? 0,
    live_events: [],
  } as ThreadAttachResult;
}

describe('R2-P1-13: useComposerActions blocks submit while running without onQueueMessage', () => {
  it('does not call onSend or clear prompt when running and onQueueMessage is omitted', () => {
    const onSend = vi.fn();
    const onChange = vi.fn();
    const setAttachments = vi.fn();
    const setPendingImages = vi.fn();
    const setPendingFiles = vi.fn();
    const clear = vi.fn();

    const editorRef = {
      current: {
        getSerialized: () => ({ text: 'second prompt', attachments: [] }),
        getContentRect: () => null,
        clear,
        focus: vi.fn(),
        setText: vi.fn(),
        insertChip: vi.fn(),
        replaceActiveSlashQuery: vi.fn(() => false),
      },
    } as never;

    const { result } = renderHook(
      () =>
        useComposerActions({
          value: 'second prompt',
          disabled: false,
          running: true,
          commands: [],
          hasActiveThread: true,
          attachments: [],
          setAttachments,
          pendingImages: [],
          setPendingImages,
          pendingFiles: [],
          setPendingFiles,
          slashDismissed: false,
          setSlashDismissed: vi.fn(),
          slashIndex: 0,
          setSlashIndex: vi.fn(),
          slashQuery: null,
          slashAtStart: false,
          mentionDismissed: false,
          setMentionDismissed: vi.fn(),
          setMentionDrill: vi.fn(),
          mentionMatch: null,
          addCtxMode: 'root',
          addCtxQuery: '',
          setAddCtxOpen: vi.fn(),
          setAddCtxQuery: vi.fn(),
          editorRef,
          slashItemRefs: { current: [] },
          mentionPaletteRef: createRef(),
          onChange,
          onSend,
          onQueueMessage: undefined,
        }),
      { wrapper: Wrapper },
    );

    act(() => {
      result.current.submitComposer();
    });

    expect(onSend).not.toHaveBeenCalled();
    expect(clear).not.toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();
  });

  it('queues message when running and onQueueMessage is provided', () => {
    const onSend = vi.fn();
    const onQueueMessage = vi.fn();
    const onChange = vi.fn();
    const clear = vi.fn();

    const editorRef = {
      current: {
        getSerialized: () => ({ text: 'queued prompt', attachments: [] }),
        getContentRect: () => null,
        clear,
        focus: vi.fn(),
        setText: vi.fn(),
        insertChip: vi.fn(),
        replaceActiveSlashQuery: vi.fn(() => false),
      },
    } as never;

    const { result } = renderHook(
      () =>
        useComposerActions({
          value: 'queued prompt',
          disabled: false,
          running: true,
          commands: [],
          hasActiveThread: true,
          attachments: [],
          setAttachments: vi.fn(),
          pendingImages: [],
          setPendingImages: vi.fn(),
          pendingFiles: [],
          setPendingFiles: vi.fn(),
          slashDismissed: false,
          setSlashDismissed: vi.fn(),
          slashIndex: 0,
          setSlashIndex: vi.fn(),
          slashQuery: null,
          slashAtStart: false,
          mentionDismissed: false,
          setMentionDismissed: vi.fn(),
          setMentionDrill: vi.fn(),
          mentionMatch: null,
          addCtxMode: 'root',
          addCtxQuery: '',
          setAddCtxOpen: vi.fn(),
          setAddCtxQuery: vi.fn(),
          editorRef,
          slashItemRefs: { current: [] },
          mentionPaletteRef: createRef(),
          onChange,
          onSend,
          onQueueMessage,
        }),
      { wrapper: Wrapper },
    );

    act(() => {
      result.current.submitComposer();
    });

    expect(onQueueMessage).toHaveBeenCalledWith('queued prompt', undefined);
    expect(onSend).not.toHaveBeenCalled();
    expect(clear).toHaveBeenCalled();
  });
});

describe('R2-P1-12, R2-P2-13, R2-P2-18: useSplitPaneThread lifecycle and thread.configured sync', () => {
  function createSplitMockClient(
    attachImpl: (tid: string, sinceSeq: number) => Promise<ThreadAttachResult>,
  ) {
    let batchListener: ((events: ThreadEventParams[]) => void) | null = null;
    const call = vi.fn(async () => ({}));
    const attachThread = vi.fn(attachImpl);
    const advanceSeq = vi.fn();
    const client = {
      call,
      attachThread,
      advanceSeq,
      onThreadEventBatch: vi.fn((cb: (events: ThreadEventParams[]) => void) => {
        batchListener = cb;
        return () => {
          batchListener = null;
        };
      }),
    } as unknown as TobiRpcClient;
    return {
      client,
      call,
      attachThread,
      emitBatch: (events: ThreadEventParams[]) => batchListener?.(events),
    };
  }

  it('re-attaches when serverReloadSeq increments (R2-P1-12)', async () => {
    const tA = makeThread('t-reload');
    const { client, attachThread } = createSplitMockClient(async () => makeAttachResult(tA));

    const { rerender } = renderHook(
      ({ seq }) =>
        useSplitPaneThread({
          client,
          threadId: 't-reload',
          serverReloadSeq: seq,
          allCommands: [],
          isThreadOpenElsewhere: () => false,
          onSelectThread: vi.fn(),
          onThreadLoaded: vi.fn(),
          onPendingApprovalChange: vi.fn(),
          openInspectorTab: vi.fn(),
          refreshRecentThreads: vi.fn(async () => undefined),
          refreshExtensions: vi.fn(async () => undefined),
          onServerReloadNeeded: vi.fn(),
          onDiffRefreshNeeded: vi.fn(),
          onTasksRefreshNeeded: vi.fn(),
        }),
      { initialProps: { seq: 1 }, wrapper: Wrapper },
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(attachThread).toHaveBeenCalledTimes(1);

    rerender({ seq: 2 });
    await act(async () => {
      await Promise.resolve();
    });
    expect(attachThread).toHaveBeenCalledTimes(2);
  });

  it('ignores stale attach A when rapidly switching A->B, resets prompt, and clears approval on unmount (R2-P2-13)', async () => {
    const defA = createDeferred<ThreadAttachResult>();
    const defB = createDeferred<ThreadAttachResult>();
    const tA = makeThread('t-A', { title: 'Thread A' });
    const tB = makeThread('t-B', { title: 'Thread B' });
    const onThreadLoaded = vi.fn();
    const onPendingApprovalChange = vi.fn();

    const { client } = createSplitMockClient((tid) => (tid === 't-A' ? defA.promise : defB.promise));

    const { result, rerender, unmount } = renderHook(
      ({ tid }) =>
        useSplitPaneThread({
          client,
          threadId: tid,
          serverReloadSeq: 1,
          allCommands: [],
          isThreadOpenElsewhere: () => false,
          onSelectThread: vi.fn(),
          onThreadLoaded,
          onPendingApprovalChange,
          openInspectorTab: vi.fn(),
          refreshRecentThreads: vi.fn(async () => undefined),
          refreshExtensions: vi.fn(async () => undefined),
          onServerReloadNeeded: vi.fn(),
          onDiffRefreshNeeded: vi.fn(),
          onTasksRefreshNeeded: vi.fn(),
        }),
      { initialProps: { tid: 't-A' }, wrapper: Wrapper },
    );

    act(() => {
      result.current.setPrompt('draft for A');
    });
    expect(result.current.prompt).toBe('draft for A');

    // Switch to B before A resolves
    rerender({ tid: 't-B' });
    expect(result.current.prompt).toBe('');

    // B resolves first
    await act(async () => {
      defB.resolve(makeAttachResult(tB));
      await defB.promise;
    });
    expect(result.current.thread?.thread_id).toBe('t-B');

    // Stale A resolves later — must be ignored!
    await act(async () => {
      defA.resolve(makeAttachResult(tA));
      await defA.promise;
    });
    expect(result.current.thread?.thread_id).toBe('t-B');
    expect(onThreadLoaded).toHaveBeenCalledTimes(1);
    expect(onThreadLoaded).toHaveBeenCalledWith(tB);

    onPendingApprovalChange.mockClear();
    unmount();
    expect(onPendingApprovalChange).toHaveBeenCalledWith(null);
  });

  it('syncs provider, model, sandbox_policy, approval_policy, and reasoning_effort on thread.configured (R2-P2-18)', async () => {
    const t1 = makeThread('t-cfg');
    const { client, emitBatch } = createSplitMockClient(async () => makeAttachResult(t1));

    const { result } = renderHook(
      () =>
        useSplitPaneThread({
          client,
          threadId: 't-cfg',
          serverReloadSeq: 1,
          allCommands: [],
          isThreadOpenElsewhere: () => false,
          onSelectThread: vi.fn(),
          onThreadLoaded: vi.fn(),
          onPendingApprovalChange: vi.fn(),
          openInspectorTab: vi.fn(),
          refreshRecentThreads: vi.fn(async () => undefined),
          refreshExtensions: vi.fn(async () => undefined),
          onServerReloadNeeded: vi.fn(),
          onDiffRefreshNeeded: vi.fn(),
          onTasksRefreshNeeded: vi.fn(),
        }),
      { wrapper: Wrapper },
    );

    await act(async () => {
      await Promise.resolve();
    });

    act(() => {
      emitBatch([
        {
          thread_id: 't-cfg',
          seq_id: 2,
          replay: false,
          timestamp: '2026-12-18T00:00:01Z',
          event: 'thread.configured',
          payload: {
            settings: {
              provider: 'anthropic',
              model: 'claude-sonnet-4-5',
              sandbox_policy: 'read-only',
              approval_policy: 'untrusted',
              reasoning_effort: 'high',
            },
          },
        },
      ]);
    });

    expect(result.current.thread?.provider).toBe('anthropic');
    expect(result.current.thread?.model).toBe('claude-sonnet-4-5');
    expect(result.current.thread?.sandbox_policy).toBe('read-only');
    expect(result.current.thread?.approval_policy).toBe('untrusted');
    expect(result.current.thread?.reasoning_effort).toBe('high');
    expect(result.current.tier).toBe('readonly');
    expect(result.current.reasoningEffort).toBe('high');
  });
});

describe('R2-P2-18: useAppTurnActions rollback & stale thread guard', () => {
  it('rolls back selectedProvider and selectedModel when selectModel RPC fails', async () => {
    const t1 = makeThread('t-1', { provider: 'openai', model: 'gpt-4o' });
    const call = vi.fn(async () => {
      throw new Error('backend rejected model');
    });
    const client = { call } as unknown as TobiRpcClient;
    const setComposerError = vi.fn();

    const { result } = renderHook(
      () => {
        const [thread, setThread] = useState<Thread | null>(t1);
        const [selectedProvider, setSelectedProvider] = useState<string | undefined>('openai');
        const [selectedModel, setSelectedModel] = useState<string | undefined>('gpt-4o');
        const actions = useAppTurnActions({
          client,
          streamRef: { current: initialState() },
          resolvedWorkspaceRootRef: { current: '/ws' },
          thread,
          setThread,
          view: 'conversation',
          setView: vi.fn(),
          getPrompt: () => '',
          setPrompt: vi.fn(),
          tier: 'sandbox',
          setTier: vi.fn(),
          llmAutoApprove: false,
          setLlmAutoApprove: vi.fn(),
          serverCommands: [],
          setTheme: vi.fn(),
          setVimMode: vi.fn(),
          setBanner: vi.fn(),
          setComposerError,
          pickFolder: vi.fn(async () => null),
          openWorkspace: vi.fn(async () => undefined),
          openThread: vi.fn(async () => undefined),
          refreshExtensions: vi.fn(async () => undefined),
          refreshRecentThreads: vi.fn(async () => undefined),
          setServerReloadSeq: vi.fn(),
          openInspectorTab: vi.fn(),
          setStream: vi.fn(),
          setPluginsFocus: vi.fn(),
          setSettingsScope: vi.fn(),
          setSettingsProjectKey: vi.fn(),
          setSettingsInitialCategory: vi.fn(),
          setTelemetry: vi.fn(),
          setTelemetryOpen: vi.fn(),
          setRemoteError: vi.fn(),
          setRemoteModalOpen: vi.fn(),
          openPalette: vi.fn(),
          setDiffRefresh: vi.fn(),
          setCommandOutputModal: vi.fn(),
          setPendingQuote: vi.fn(),
          setThreadComposerFocusSeq: vi.fn(),
          selectedProvider,
          setSelectedProvider,
          selectedModel,
          setSelectedModel,
          reasoningEffort: 'default',
          setReasoningEffort: vi.fn(),
          agentMode: 'normal',
          setAgentMode: vi.fn(),
          refreshActiveThreadMetadata: vi.fn(async () => undefined),
          archiveThread: vi.fn(),
          setPinnedThreads: vi.fn(),
        });
        return { actions, selectedProvider, selectedModel, thread, setThread };
      },
      { wrapper: Wrapper },
    );

    await act(async () => {
      await result.current.actions.selectModel('anthropic', 'claude-opus-4-6');
    });

    expect(result.current.selectedProvider).toBe('openai');
    expect(result.current.selectedModel).toBe('gpt-4o');
    expect(setComposerError).toHaveBeenCalledWith(expect.stringContaining('Model switch failed'));
  });

  it('guards setThread against overwriting a newly switched thread when thread.configure resolves late', async () => {
    const tA = makeThread('t-A', { provider: 'openai', model: 'gpt-4o' });
    const tB = makeThread('t-B', { provider: 'google', model: 'gemini-2.5-pro' });
    const cfgDeferred = createDeferred<Record<string, unknown>>();
    const client = {
      call: vi.fn(() => cfgDeferred.promise),
    } as unknown as TobiRpcClient;

    const { result } = renderHook(
      () => {
        const [thread, setThread] = useState<Thread | null>(tA);
        const actions = useAppTurnActions({
          client,
          streamRef: { current: initialState() },
          resolvedWorkspaceRootRef: { current: '/ws' },
          thread,
          setThread,
          view: 'conversation',
          setView: vi.fn(),
          getPrompt: () => '',
          setPrompt: vi.fn(),
          tier: 'sandbox',
          setTier: vi.fn(),
          llmAutoApprove: false,
          setLlmAutoApprove: vi.fn(),
          serverCommands: [],
          setTheme: vi.fn(),
          setVimMode: vi.fn(),
          setBanner: vi.fn(),
          setComposerError: vi.fn(),
          pickFolder: vi.fn(async () => null),
          openWorkspace: vi.fn(async () => undefined),
          openThread: vi.fn(async () => undefined),
          refreshExtensions: vi.fn(async () => undefined),
          refreshRecentThreads: vi.fn(async () => undefined),
          setServerReloadSeq: vi.fn(),
          openInspectorTab: vi.fn(),
          setStream: vi.fn(),
          setPluginsFocus: vi.fn(),
          setSettingsScope: vi.fn(),
          setSettingsProjectKey: vi.fn(),
          setSettingsInitialCategory: vi.fn(),
          setTelemetry: vi.fn(),
          setTelemetryOpen: vi.fn(),
          setRemoteError: vi.fn(),
          setRemoteModalOpen: vi.fn(),
          openPalette: vi.fn(),
          setDiffRefresh: vi.fn(),
          setCommandOutputModal: vi.fn(),
          setPendingQuote: vi.fn(),
          setThreadComposerFocusSeq: vi.fn(),
          selectedProvider: 'openai',
          setSelectedProvider: vi.fn(),
          selectedModel: 'gpt-4o',
          setSelectedModel: vi.fn(),
          reasoningEffort: 'default',
          setReasoningEffort: vi.fn(),
          agentMode: 'normal',
          setAgentMode: vi.fn(),
          refreshActiveThreadMetadata: vi.fn(async () => undefined),
          archiveThread: vi.fn(),
          setPinnedThreads: vi.fn(),
        });
        return { actions, thread, setThread };
      },
      { wrapper: Wrapper },
    );

    let pendingPromise!: Promise<void>;
    act(() => {
      pendingPromise = result.current.actions.selectModel('anthropic', 'claude-sonnet-4-5');
    });

    // Switch to thread B before configure resolves
    act(() => {
      result.current.setThread(tB);
    });

    await act(async () => {
      cfgDeferred.resolve({ provider: 'anthropic', model: 'claude-sonnet-4-5' });
      await pendingPromise;
    });

    // Thread B must NOT be overwritten by Thread A's late response
    expect(result.current.thread?.thread_id).toBe('t-B');
    expect(result.current.thread?.provider).toBe('google');
    expect(result.current.thread?.model).toBe('gemini-2.5-pro');
  });
});

describe('R2-P2-18: useAppEffects handles full thread.configured fields', () => {
  it('updates provider, model, tier, and reasoningEffort from thread.configured events', () => {
    let batchListener: ((events: ThreadEventParams[]) => void) | null = null;
    const origTobi = (window as unknown as { tobi?: unknown }).tobi;
    (window as unknown as { tobi: unknown }).tobi = {
      getStatus: vi.fn(async () => ({ connected: true, mode: 'spawn' })),
      connect: vi.fn(async () => ({ connected: true, mode: 'spawn' })),
      onServerReloaded: vi.fn(() => () => {}),
    };

    const client = {
      start: vi.fn(),
      stop: vi.fn(),
      call: vi.fn(async () => ({ commands: [], values: {} })),
      onThreadEventBatch: vi.fn((cb: (events: ThreadEventParams[]) => void) => {
        batchListener = cb;
        return () => {
          batchListener = null;
        };
      }),
      onNotification: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const streamStore = createStreamStore();
    const t1 = makeThread('t-eff');
    const setTier = vi.fn();
    const setSelectedProvider = vi.fn();
    const setSelectedModel = vi.fn();
    const setReasoningEffort = vi.fn();

    try {
      const { result } = renderHook(
        () => {
          const [thread, setThread] = useState<Thread | null>(t1);
          useAppEffects({
            client,
            streamStore,
            activeThreadIdRef: { current: 't-eff' },
            openThreadRef: { current: vi.fn(async () => undefined) },
            thread,
            transportStatus: { connected: true, mode: 'spawn' } as TransportStatus,
            serverReloadSeq: 0,
            applySettingsValues: vi.fn(),
            setTheme: vi.fn(),
            setTelemetry: vi.fn(),
            setThread,
            setTier,
            setSelectedProvider,
            setSelectedModel,
            setReasoningEffort,
            setAgentMode: vi.fn(),
            setLlmAutoApprove: vi.fn(),
            setDiffRefresh: vi.fn(),
            setTasksRefreshToken: vi.fn(),
            setTransportStatus: vi.fn(),
            setBanner: vi.fn(),
            setConnectionError: vi.fn(),
            setConnecting: vi.fn(),
            setServerReloadSeq: vi.fn(),
            setRestartingServer: vi.fn(),
            setServerCommands: vi.fn(),
            refreshRecentThreads: vi.fn(async () => undefined),
            refreshProjects: vi.fn(async () => undefined),
            refreshProviders: vi.fn(async () => undefined),
            refreshExtensions: vi.fn(async () => undefined),
            refreshBackgroundCount: vi.fn(async () => undefined),
          });
          return { thread };
        },
        { wrapper: Wrapper },
      );

      act(() => {
        batchListener?.([
          {
            thread_id: 't-eff',
            seq_id: 5,
            replay: false,
            timestamp: '2026-12-18T00:00:05Z',
            event: 'thread.configured',
            payload: {
              settings: {
                provider: 'anthropic',
                model: 'claude-opus-4-6',
                sandbox_policy: 'danger-full-access',
                approval_policy: 'never',
                reasoning_effort: 'medium',
              },
            },
          },
        ]);
      });

      expect(setSelectedProvider).toHaveBeenCalledWith('anthropic');
      expect(setSelectedModel).toHaveBeenCalledWith('claude-opus-4-6');
      expect(setTier).toHaveBeenCalledWith('full');
      expect(setReasoningEffort).toHaveBeenCalledWith('medium');
      expect(result.current.thread?.provider).toBe('anthropic');
      expect(result.current.thread?.model).toBe('claude-opus-4-6');
      expect(result.current.thread?.sandbox_policy).toBe('danger-full-access');
      expect(result.current.thread?.approval_policy).toBe('never');
      expect(result.current.thread?.reasoning_effort).toBe('medium');
    } finally {
      (window as unknown as { tobi?: unknown }).tobi = origTobi;
    }
  });
});

describe('R2-P2-18: ThreadView passes disabled prop to Composer when offline', () => {
  it('marks the composer editor as non-editable / disabled when disabled={true}', () => {
    const client = {
      call: vi.fn(async () => ({})),
      onNotification: vi.fn(() => () => {}),
      onStatus: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const { container } = renderWithI18n(
      <FeedbackProvider>
        <ThreadView
          project="demo"
          title="Demo Thread"
          rows={[]}
          client={client}
          threadId="t-offline"
          running={false}
          disabled={true}
          prompt="hello"
          onPromptChange={vi.fn()}
          onSend={vi.fn()}
          onCancel={vi.fn()}
          tier="sandbox"
          onTierChange={vi.fn()}
          env="local"
          onEnvChange={vi.fn()}
          onPin={vi.fn()}
          onOpenTelemetry={vi.fn()}
          onFork={vi.fn()}
        />
      </FeedbackProvider>,
    );

    const textbox = container.querySelector('[role="textbox"]');
    expect(textbox).not.toBeNull();
    expect(textbox?.getAttribute('aria-disabled')).toBe('true');
  });
});

describe('R2-P3-2: useAppWorkspace.openWorkspace tracks llmAutoApprove in deps', () => {
  it('passes the updated llmAutoApprove value to thread.create', async () => {
    const call = vi.fn(async (method: string) => {
      if (method === 'thread.create') return makeThread('t-created');
      if (method === 'thread.attach') return makeAttachResult(makeThread('t-created'));
      return {};
    });
    const client = {
      call,
      attachThread: vi.fn(async () => makeAttachResult(makeThread('t-created'))),
      advanceSeq: vi.fn(),
    } as unknown as TobiRpcClient;

    const { result, rerender } = renderHook(
      ({ llmAutoApprove }) =>
        useAppWorkspace({
          client,
          activeThreadIdRef: { current: null },
          openThreadRef: { current: vi.fn(async () => undefined) },
          transportStatus: { connected: true, mode: 'spawn' } as TransportStatus,
          ensureConnected: vi.fn(async () => true),
          managedProjects: [],
          activeProjectId: null,
          setActiveProjectId: vi.fn(),
          activeWorkspaceRoot: '/ws',
          setActiveWorkspaceRoot: vi.fn(),
          tier: 'sandbox',
          setTier: vi.fn(),
          llmAutoApprove,
          setLlmAutoApprove: vi.fn(),
          selectedProvider: 'openai',
          selectedModel: 'gpt-4o',
          reasoningEffort: 'default',
          setReasoningEffort: vi.fn(),
          agentMode: 'normal',
          setAgentMode: vi.fn(),
          selectedSandboxBackend: undefined,
          navHistory: { items: [null], index: 0 },
          setNavHistory: vi.fn(),
          remoteEndpoint: '',
          remoteToken: '',
          setOpening: vi.fn(),
          setBanner: vi.fn(),
          setRunningBackgroundCount: vi.fn(),
          setRunningSubagents: vi.fn(),
          setTelemetry: vi.fn(),
          setStream: vi.fn() as unknown as React.Dispatch<React.SetStateAction<StreamState>>,
          setThread: vi.fn(),
          setUnreadThreads: vi.fn(),
          setRecentWorkspaces: vi.fn(),
          setHiddenWorkspaces: vi.fn(),
          setView: vi.fn(),
          setDiffRefresh: vi.fn(),
          setTasksRefreshToken: vi.fn(),
          setNewConvFocusSeq: vi.fn(),
          setSettingsProjectKey: vi.fn(),
          setSettingsScope: vi.fn(),
          setSettingsInitialCategory: vi.fn(),
          setRemoteBusy: vi.fn(),
          setRemoteError: vi.fn(),
          setRemoteModalOpen: vi.fn(),
          setEnv: vi.fn(),
          refreshRecentThreads: vi.fn(async () => undefined),
          refreshProjects: vi.fn(async () => undefined),
        }),
      { initialProps: { llmAutoApprove: false }, wrapper: Wrapper },
    );

    rerender({ llmAutoApprove: true });

    await act(async () => {
      await result.current.openWorkspace('/ws');
    });

    expect(call).toHaveBeenCalledWith(
      'thread.create',
      expect.objectContaining({ llm_auto_approve: true }),
    );
  });
});

// Keep type import referenced for PendingApproval sanity
export type _ApprovalCheck = PendingApproval;
