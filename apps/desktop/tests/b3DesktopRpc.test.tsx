import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { InspectorBrowserTab, resolvePreviewSandbox } from '../src/renderer/components/inspector/InspectorBrowserTab';
import { DeclarativeUiRenderer } from '../src/renderer/components/plugins/DeclarativeUiRenderer';
import { MarketplaceTab } from '../src/renderer/components/plugins/MarketplaceTab';
import {
  DEFAULT_TOKEN_REFRESH_MS,
  SandboxedWebview,
  WEBVIEW_RPC_TIMEOUT_MS,
  computeTokenRefreshDelayMs,
} from '../src/renderer/components/plugins/SandboxedWebview';
import { FeedbackProvider } from '../src/renderer/components/ui';
import type { TobiRpcClient } from '../src/rpc/client';
import type {
  MarketplacePluginDetail,
  MarketplacePluginSummary,
  RpcMethods,
} from '../src/rpc/protocol';
import { TestProviders, createMockClient } from './testUtils';

function renderWithProviders(ui: React.ReactNode) {
  return render(
    <TestProviders>
      <FeedbackProvider>{ui}</FeedbackProvider>
    </TestProviders>,
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('P2-2: Marketplace source_alias / source fallback & versions typing', () => {
  it('renders source_alias or falls back to source before default marketplace label', () => {
    const plugins: MarketplacePluginSummary[] = [
      {
        id: 'acme/alpha',
        name: 'Alpha',
        publisher: 'acme',
        summary: 'Has source_alias',
        trust_tier: 'official',
        capabilities: ['backend'],
        latest: '1.0.0',
        source: 'legacy-src',
        source_alias: 'official-hub',
      },
      {
        id: 'acme/beta',
        name: 'Beta',
        publisher: 'acme',
        summary: 'Has only source',
        trust_tier: 'community',
        capabilities: ['frontend'],
        latest: '2.0.0',
        source: 'community-mirror',
      },
    ];

    const { getByText } = renderWithProviders(
      <MarketplaceTab
        query=""
        onQueryChange={vi.fn()}
        capabilityFilter="all"
        onCapabilityFilterChange={vi.fn()}
        sources={[]}
        marketPlugins={plugins}
        marketLoading={false}
        marketError={null}
        syncing={false}
        installedById={new Map()}
        onOpenSourcesModal={vi.fn()}
        onSyncMarketplace={vi.fn()}
        onInstallLocal={vi.fn()}
        onOpenDetail={vi.fn()}
        onBeginInstall={vi.fn()}
        onConfigureInstalled={vi.fn()}
      />,
    );

    expect(getByText('official-hub')).toBeInTheDocument();
    expect(getByText('community-mirror')).toBeInTheDocument();
  });
});

describe('P2-5: SandboxedWebview & DeclarativeUiRenderer async robustness', () => {
  it('computes token refresh delay with safety margin before 300s TTL', () => {
    const nowMs = 1_700_000_000_000;
    const nowSec = nowMs / 1000;
    vi.spyOn(Date, 'now').mockReturnValue(nowMs);
    expect(computeTokenRefreshDelayMs(undefined)).toBe(DEFAULT_TOKEN_REFRESH_MS);
    // 120s remaining (ms) -> 90s delay (minus 30s buffer)
    expect(computeTokenRefreshDelayMs(nowMs + 120_000)).toBe(90_000);
    // Unix seconds format: +200s -> 170s delay
    expect(computeTokenRefreshDelayMs(nowSec + 200)).toBe(170_000);
    // Very short remaining clamps to 10s minimum
    expect(computeTokenRefreshDelayMs(nowMs + 5_000)).toBe(10_000);
  });

  it('discards stale mintToken responses on threadId switch and preserves sandbox="allow-scripts"', async () => {
    const first = deferred<{ token: string; url: string; permissions: Record<string, never> }>();
    const second = deferred<{ token: string; url: string; permissions: Record<string, never> }>();
    let callCount = 0;
    const call = vi.fn(() => {
      callCount += 1;
      return callCount === 1 ? first.promise : second.promise;
    });
    const client = {
      call,
      onNotification: vi.fn(() => () => {}),
      onStatus: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const { container, rerender } = renderWithProviders(
      <SandboxedWebview
        client={client}
        pluginId="acme/demo"
        viewId="panel"
        slot="inspector_tab"
        threadId="thr-1"
      />,
    );

    // Switch viewId before first mintToken resolves
    rerender(
      <TestProviders>
        <FeedbackProvider>
          <SandboxedWebview
            client={client}
            pluginId="acme/demo"
            viewId="panel-2"
            slot="inspector_tab"
            threadId="thr-2"
          />
        </FeedbackProvider>
      </TestProviders>,
    );

    await act(async () => {
      second.resolve({
        token: 'tok-2',
        url: 'http://127.0.0.1:43210/plugin-ui/tok-2/acme/demo/panel/index.html',
        permissions: {},
      });
      await Promise.resolve();
    });

    await waitFor(() => {
      const iframe = container.querySelector('iframe');
      expect(iframe).not.toBeNull();
      expect(iframe?.getAttribute('src')).toContain('tok-2');
      expect(iframe?.getAttribute('sandbox')).toBe('allow-scripts');
    });

    // Now resolve stale first mintToken — must NOT overwrite iframe src
    await act(async () => {
      first.resolve({
        token: 'tok-1',
        url: 'http://127.0.0.1:43210/plugin-ui/tok-1/acme/demo/panel/index.html',
        permissions: {},
      });
      await Promise.resolve();
    });

    const iframe = container.querySelector('iframe');
    expect(iframe?.getAttribute('src')).toContain('tok-2');
    expect(iframe?.getAttribute('sandbox')).toBe('allow-scripts');
  });

  it('times out hanging tobi:rpc calls and refreshes token before TTL expiry (cleaning up on unmount)', async () => {
    vi.useFakeTimers();
    const hangingRpc = new Promise(() => {});
    const call = vi.fn((method: string) => {
      if (method === 'plugin.ui.token') {
        return Promise.resolve({
          token: `tok-${call.mock.calls.length}`,
          url: `http://127.0.0.1:43210/plugin-ui/tok-${call.mock.calls.length}/acme/demo/panel/index.html`,
          expires_at: Date.now() + 90_000,
          permissions: {},
        });
      }
      return hangingRpc;
    });
    const client = {
      call,
      onNotification: vi.fn(() => () => {}),
      onStatus: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const { container, unmount } = renderWithProviders(
      <SandboxedWebview
        client={client}
        pluginId="acme/demo"
        viewId="panel"
        slot="inspector_tab"
        threadId="thr-1"
      />,
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const iframe = container.querySelector('iframe') as HTMLIFrameElement;
    expect(iframe).not.toBeNull();

    const posted: unknown[] = [];
    const fakeWin = {
      postMessage: (msg: unknown) => posted.push(msg),
    };
    Object.defineProperty(iframe, 'contentWindow', { value: fakeWin, configurable: true });

    // Send a tobi:rpc message from the iframe
    act(() => {
      fireEvent(
        window,
        new MessageEvent('message', {
          source: fakeWin as unknown as MessageEventSource,
          data: { type: 'tobi:rpc', id: 'req-1', method: 'ext.acme.demo.slow', params: {} },
        }),
      );
    });

    // Advance past WEBVIEW_RPC_TIMEOUT_MS -> timeout error posted back
    await act(async () => {
      vi.advanceTimersByTime(WEBVIEW_RPC_TIMEOUT_MS + 10);
      await Promise.resolve();
    });

    expect(posted).toContainEqual({
      type: 'tobi:rpc:response',
      id: 'req-1',
      error: {
        code: -32000,
        message: `RPC request 'ext.acme.demo.slow' timed out after ${WEBVIEW_RPC_TIMEOUT_MS}ms`,
      },
    });

    // Advance to proactive token refresh (90s - 30s buffer = 60s total; already advanced 30.01s)
    const initialSrc = iframe.getAttribute('src');
    const tokenCallsBefore = call.mock.calls.filter(([m]) => m === 'plugin.ui.token').length;
    await act(async () => {
      vi.advanceTimersByTime(35_000);
      await Promise.resolve();
      await Promise.resolve();
    });
    const tokenCallsAfter = call.mock.calls.filter(([m]) => m === 'plugin.ui.token').length;
    expect(tokenCallsAfter).toBe(tokenCallsBefore + 1);
    // Silent background token refresh must NOT reload iframe src, and must post `tobi:token_refreshed`.
    expect(iframe.getAttribute('src')).toBe(initialSrc);
    expect(posted).toContainEqual(
      expect.objectContaining({
        type: 'tobi:token_refreshed',
        url: expect.stringContaining('tok-'),
      }),
    );

    // Unmount and verify no further refresh timers fire
    unmount();
    await act(async () => {
      vi.advanceTimersByTime(300_000);
      await Promise.resolve();
    });
    expect(call.mock.calls.filter(([m]) => m === 'plugin.ui.token').length).toBe(tokenCallsAfter);
  });

  it('reloads only the matching SandboxedWebview on tobi:plugin_reloaded', async () => {
    let seq = 0;
    const call = vi.fn((method: string, params?: Record<string, unknown>) => {
      if (method === 'plugin.ui.token') {
        seq += 1;
        const pid = String(params?.plugin_id ?? 'acme/demo');
        return Promise.resolve({
          token: `pui_${seq}`,
          url: `http://127.0.0.1:43210/plugin-ui/pui_${seq}/${pid}/panel/index.html`,
          expires_at: Date.now() + 300_000,
          permissions: {},
        });
      }
      return Promise.resolve({});
    });
    const client = {
      call,
      onNotification: vi.fn(() => () => {}),
      onStatus: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const { container } = renderWithProviders(
      <>
        <SandboxedWebview
          client={client}
          pluginId="acme/target"
          viewId="panel"
          slot="workbench.side_panel"
        />
        <SandboxedWebview
          client={client}
          pluginId="acme/other"
          viewId="panel"
          slot="workbench.side_panel"
        />
      </>,
    );

    await waitFor(() => {
      expect(container.querySelectorAll('iframe')).toHaveLength(2);
    });
    const [targetIframe, otherIframe] = Array.from(container.querySelectorAll('iframe'));
    const targetInitialSrc = targetIframe.getAttribute('src');
    const otherInitialSrc = otherIframe.getAttribute('src');

    // Dispatch reload specifically for acme/target
    await act(async () => {
      window.dispatchEvent(
        new CustomEvent('tobi:plugin_reloaded', { detail: { pluginId: 'acme/target' } }),
      );
      await Promise.resolve();
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(targetIframe.getAttribute('src')).not.toBe(targetInitialSrc);
    });
    // Unrelated plugin webview must stay untouched
    expect(otherIframe.getAttribute('src')).toBe(otherInitialSrc);
  });

  it('discards stale DeclarativeUiRenderer loadTree responses on thread switch', async () => {
    const first = deferred<{ tree: { root: { type: 'text'; text: string } } }>();
    const second = deferred<{ tree: { root: { type: 'text'; text: string } } }>();
    let n = 0;
    const call = vi.fn(() => {
      n += 1;
      return n === 1 ? first.promise : second.promise;
    });
    const client = {
      call,
      onThreadEvent: vi.fn(() => () => {}),
      onNotification: vi.fn(() => () => {}),
      onStatus: vi.fn(() => () => {}),
    } as unknown as TobiRpcClient;

    const { queryByText, rerender } = renderWithProviders(
      <DeclarativeUiRenderer client={client} pluginId="acme/ui" viewId="status" threadId="thr-1" />,
    );

    rerender(
      <TestProviders>
        <FeedbackProvider>
          <DeclarativeUiRenderer
            client={client}
            pluginId="acme/ui"
            viewId="status"
            threadId="thr-2"
          />
        </FeedbackProvider>
      </TestProviders>,
    );

    await act(async () => {
      second.resolve({ tree: { root: { type: 'text', text: 'Fresh Thread 2' } } });
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(queryByText('Fresh Thread 2')).toBeInTheDocument();
    });

    await act(async () => {
      first.resolve({ tree: { root: { type: 'text', text: 'Stale Thread 1' } } });
      await Promise.resolve();
    });

    expect(queryByText('Fresh Thread 2')).toBeInTheDocument();
    expect(queryByText('Stale Thread 1')).toBeNull();
  });
});

describe('P2-17: InspectorBrowserTab same-origin sandbox hardening', () => {
  it('omits allow-same-origin when target URL matches host origin', () => {
    expect(resolvePreviewSandbox('http://localhost:5173/app', 'http://localhost:5173')).toBe(
      'allow-scripts allow-forms',
    );
    expect(resolvePreviewSandbox('http://localhost:3000/app', 'http://localhost:5173')).toBe(
      'allow-scripts allow-forms allow-same-origin',
    );
    expect(resolvePreviewSandbox('http://localhost:5173/app', 'file://')).toBe(
      'allow-scripts allow-forms allow-same-origin',
    );
    expect(resolvePreviewSandbox('not-a-url', 'http://localhost:5173')).toBe(
      'allow-scripts allow-forms',
    );
  });

  it('renders iframe without allow-same-origin when browserUrl matches window.location.origin', () => {
    const sameOriginUrl = `${window.location.origin}/preview`;
    // jsdom defaults window.location.origin to http://localhost:3000 (or http://localhost)
    const { container } = renderWithProviders(
      <InspectorBrowserTab
        browserDraft={sameOriginUrl}
        browserUrl={sameOriginUrl}
        browserNonce={1}
        resizing={false}
        onChangeDraft={vi.fn()}
        onNavigate={vi.fn()}
      />,
    );
    const iframe = container.querySelector('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('sandbox')).toBe('allow-scripts allow-forms');
  });
});

describe('P3-2: Aligned TS RPC protocol contracts', () => {
  it('matches backend shapes for plugin.secrets, worktree, context.pin/fold, and marketplace.detail', () => {
    const { client } = createMockClient();
    expect(client).toBeDefined();

    const secretsSetRes: RpcMethods['plugin.secrets.set']['result'] = {
      plugin_id: 'acme/p',
      updated_keys: ['API_KEY'],
    };
    const secretsDelRes: RpcMethods['plugin.secrets.delete']['result'] = {
      plugin_id: 'acme/p',
      removed_keys: ['API_KEY'],
    };
    const wtApplyParams: RpcMethods['worktree.apply']['params'] = {
      worktree_id: 'wt-1',
      workspace_root: '/repo',
      dry_run: true,
    };
    const wtApplyRes: RpcMethods['worktree.apply']['result'] = {
      applied: false,
      dry_run: true,
      clean: true,
      worktree_id: 'wt-1',
      patch_bytes: 128,
    };
    const wtRemoveRes: RpcMethods['worktree.remove']['result'] = {
      removed: true,
      worktree_id: 'wt-1',
    };
    const pinRes: RpcMethods['context.pin']['result'] = {
      pinned: true,
      count: 1,
      seq_id: 42,
    };
    const foldRes: RpcMethods['context.fold']['result'] = {
      action: 'FOLD',
      reason: 'manual',
      segments: ['seg_1'],
      horizon_step: 4,
      before_tokens: 1000,
      after_tokens: 400,
      saved_tokens: 600,
      telemetry: {},
    };
    const detail: Pick<MarketplacePluginDetail, 'versions' | 'version_info' | 'source' | 'source_alias'> = {
      versions: ['1.0.0', '1.1.0'],
      version_info: { plugin_api: '1', tier: 'stable' },
      source: 'official',
      source_alias: 'official',
    };

    expect(secretsSetRes.updated_keys).toEqual(['API_KEY']);
    expect(secretsDelRes.removed_keys).toEqual(['API_KEY']);
    expect(wtApplyParams.dry_run).toBe(true);
    expect(wtApplyRes.patch_bytes).toBe(128);
    expect(wtRemoveRes.removed).toBe(true);
    expect(pinRes.seq_id).toBe(42);
    expect(foldRes.saved_tokens).toBe(600);
    expect(detail.versions).toEqual(['1.0.0', '1.1.0']);
  });
});
