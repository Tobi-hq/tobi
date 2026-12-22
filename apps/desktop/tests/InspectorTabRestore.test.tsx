/**
 * Regression test: switching from a parent thread (with Swarm tab active) to a
 * subagent thread and returning MUST preserve the parent's active Inspector tab
 * and MUST NOT replay stale tabRequests across thread switches.
 */
import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';
import type { TobiRpcClient } from '../src/rpc/client';
import type { InspectorTabRequest } from '../src/renderer/components/inspector/inspectorTypes';
import { useInspectorState } from '../src/renderer/components/inspector/useInspectorState';
import { FeedbackProvider } from '../src/renderer/components/ui';
import { I18nProvider } from '../src/renderer/i18n';

function makeClient(): TobiRpcClient {
  return {
    call: vi.fn(async (method: string) => {
      if (method === 'fs.list') return { entries: [] };
      if (method === 'git.diff') return { diff: '' };
      if (method === 'plugin.list') return { plugins: [] };
      return {};
    }),
    on: vi.fn(() => () => {}),
    notify: vi.fn(),
  } as unknown as TobiRpcClient;
}

function wrapper({ children }: { children: ReactNode }) {
  return (
    <I18nProvider>
      <FeedbackProvider>{children}</FeedbackProvider>
    </I18nProvider>
  );
}

describe('useInspectorState tabRequest nonce deduplication', () => {
  it('preserves active tab when tabRequest toggles to null on subagent switch and back', () => {
    const client = makeClient();
    const { result, rerender } = renderHook(
      ({ open, tabRequest }: { open: boolean; tabRequest: InspectorTabRequest | null }) =>
        useInspectorState({
          open,
          client,
          threadId: 'thr_parent',
          tabRequest,
        }),
      {
        wrapper,
        initialProps: {
          open: true,
          tabRequest: { kind: 'files', threadId: 'thr_parent', nonce: 1 } as InspectorTabRequest | null,
        },
      },
    );

    expect(result.current.activeTab?.kind).toBe('files');

    // User manually opens Swarm tab in parent Inspector
    act(() => {
      result.current.openOrFocusTool('swarm');
    });
    expect(result.current.activeTab?.kind).toBe('swarm');

    // Switch to subagent: parent Inspector becomes hidden and receives tabRequest=null
    rerender({ open: false, tabRequest: null });

    // Return to parent: parent Inspector becomes active and receives the same stale nonce=1
    rerender({
      open: true,
      tabRequest: { kind: 'files', threadId: 'thr_parent', nonce: 1 },
    });

    // Active tab MUST remain 'swarm' instead of replaying stale 'files' tabRequest
    expect(result.current.activeTab?.kind).toBe('swarm');

    // A genuinely new nonce=2 still switches tabs normally
    rerender({
      open: true,
      tabRequest: { kind: 'sandbox', threadId: 'thr_parent', nonce: 2 },
    });
    expect(result.current.activeTab?.kind).toBe('sandbox');
  });
});
