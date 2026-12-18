import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { EventEnvelope, ToolCallItem } from '../src/rpc/protocol';
import { InlineComposerEditor } from '../src/renderer/components/InlineComposerEditor';
import { DeclarativeUiRenderer } from '../src/renderer/components/plugins/DeclarativeUiRenderer';
import { AssistantMessage } from '../src/renderer/components/stream/AssistantMessage';
import { PromptBubble } from '../src/renderer/components/stream/PromptBubble';
import { ToolRow } from '../src/renderer/components/stream/ToolRow';
import { groupDisplayBlocks } from '../src/renderer/components/stream/displayGrouping';
import type { Block } from '../src/renderer/components/stream/shareImage';
import { applyEvent, initialState } from '../src/renderer/state/stream';
import { createMockClient, renderWithI18n, TestProviders } from './testUtils';

function shellCall(
  id: string,
  status: ToolCallItem['status'],
  args: Record<string, unknown>,
): ToolCallItem {
  return {
    item_id: id,
    turn_id: 'turn_1',
    kind: 'tool_call',
    tool_name: 'shell',
    status,
    arguments: args,
    ok: status === 'completed',
  };
}

describe('Stream & Composer UX improvements', () => {
  it('keeps non-empty intermediate assistant progress outside work_log while collapsing reasoning-only blocks', () => {
    const blocks: Block[] = [
      { kind: 'prompt', text: 'Run checks', turnId: 'turn_1', id: 'p-1' },
      { kind: 'tools', calls: [shellCall('t1', 'completed', { command: 'ruff check' })], id: 'tg-1' },
      {
        kind: 'assistant',
        text: '',
        reasoning: 'Internal thinking only',
        streaming: false,
        turnId: 'turn_1',
        id: 'a-reason',
      },
      {
        kind: 'assistant',
        text: 'Lint checks passed; running tests now.',
        streaming: false,
        turnId: 'turn_1',
        id: 'a-progress',
      },
      { kind: 'tools', calls: [shellCall('t2', 'completed', { command: 'pytest' })], id: 'tg-2' },
      {
        kind: 'assistant',
        text: 'All checks and tests passed.',
        streaming: false,
        turnId: 'turn_1',
        id: 'a-final',
      },
    ];

    const grouped = groupDisplayBlocks(blocks, false);
    expect(grouped.map((b) => b.kind)).toEqual([
      'prompt',
      'work_log',
      'assistant',
      'work_log',
      'assistant',
    ]);

    const firstWorkLog = grouped[1];
    expect(firstWorkLog.kind).toBe('work_log');
    if (firstWorkLog.kind === 'work_log') {
      expect(firstWorkLog.steps.map((s) => s.kind)).toEqual(['tools', 'narration']);
    }

    const midAssistant = grouped[2];
    expect(midAssistant.kind).toBe('assistant');
    if (midAssistant.kind === 'assistant') {
      expect(midAssistant.text).toBe('Lint checks passed; running tests now.');
    }
  });

  it('renders readable shell purpose when description is provided and falls back to command', () => {
    const { client } = createMockClient();
    const { rerender } = renderWithI18n(
      <ToolRow
        call={shellCall('t1', 'completed', {
          command: 'rg "sandbox\\." packages/tobi-harness/src/tobi_harness/app_server',
          description: 'list sandbox RPC methods in app_server',
        })}
        client={client}
        threadId="thr_1"
      />,
    );
    expect(screen.getByText('Ran')).toBeInTheDocument();
    expect(screen.getByText('list sandbox RPC methods in app_server')).toBeInTheDocument();

    rerender(
      <TestProviders>
        <ToolRow
          call={shellCall('t2', 'running', {
            command: 'pytest packages/tobi-harness/tests',
            description: 'run backend pytest suite',
          })}
          client={client}
          threadId="thr_1"
        />
      </TestProviders>,
    );
    expect(screen.getByText('Running')).toBeInTheDocument();
    expect(screen.getByText('run backend pytest suite')).toBeInTheDocument();

    rerender(
      <TestProviders>
        <ToolRow
          call={shellCall('t3', 'completed', {
            command: 'git status --short',
          })}
          client={client}
          threadId="thr_1"
        />
      </TestProviders>,
    );
    expect(screen.getByText('git status --short')).toBeInTheDocument();
  });

  it('hydrates persisted draft text when InlineComposerEditor remounts after switching views', () => {
    const onChange = vi.fn();
    const props = {
      value: 'Unsent draft before switching to Instabox view',
      onChange,
      onSubmit: vi.fn(),
      attachments: [],
      onRemoveAttachment: vi.fn(),
      placeholder: 'Ask anything',
    };

    const { unmount } = renderWithI18n(<InlineComposerEditor {...props} />);
    expect(screen.getByRole('textbox').textContent).toBe(
      'Unsent draft before switching to Instabox view',
    );
    unmount();

    renderWithI18n(<InlineComposerEditor {...props} />);
    expect(screen.getByRole('textbox').textContent).toBe(
      'Unsent draft before switching to Instabox view',
    );
  });

  it('renders subagent_wakeup as a system banner and does not consume optimistic user prompts', () => {
    const base = initialState();
    const withOptimistic = {
      ...base,
      rows: [
        {
          type: 'prompt' as const,
          text: 'User queued message',
          turnId: 'opt_1',
          optimistic: true,
        },
      ],
    };

    const wakeupEvt: EventEnvelope = {
      seq_id: 10,
      thread_id: 'thr_1',
      event: 'turn.started',
      timestamp: '2026-12-18T00:00:00Z',
      payload: {
        turn_id: 'turn_wakeup',
        prompt: '[Subagents Finished] @architect, @reviewer',
        source: 'subagent_wakeup',
      },
    };

    const next = applyEvent(withOptimistic, wakeupEvt);
    expect(next.rows).toHaveLength(2);
    expect(next.rows[0]).toMatchObject({
      type: 'prompt',
      text: 'User queued message',
      optimistic: true,
    });
    expect(next.rows[1]).toMatchObject({
      type: 'prompt',
      text: '[Subagents Finished] @architect, @reviewer',
      source: 'subagent_wakeup',
    });

    const { container } = renderWithI18n(
      <PromptBubble
        text="[Subagents Finished] @architect, @reviewer"
        source="subagent_wakeup"
        turnId="turn_wakeup"
      />,
    );
    const banner = container.querySelector('[data-prompt-source="subagent_wakeup"]');
    expect(banner).not.toBeNull();
    expect(screen.getByText('Subagent update')).toBeInTheDocument();
    expect(screen.getByText('@architect, @reviewer')).toBeInTheDocument();
  });

  it('opens relative, absolute, and file:// Markdown links via onOpenLocalLink while keeping javascript: inert', async () => {
    const user = userEvent.setup();
    const onOpenLocalLink = vi.fn();
    renderWithI18n(
      <AssistantMessage
        text={[
          '- [安装与使用文档](docs/USAGE.md#L12-L30)',
          '- [绝对路径](/Users/demo/project/README.md#L5)',
          '- [File URI](file:///Users/demo/project/SPEC.md#L1)',
          '- [危险链接](javascript:alert(1))',
        ].join('\n')}
        streaming={false}
        onOpenLocalLink={onOpenLocalLink}
      />,
    );

    await user.click(screen.getByRole('button', { name: '安装与使用文档' }));
    await user.click(screen.getByRole('button', { name: '绝对路径' }));
    await user.click(screen.getByRole('button', { name: 'File URI' }));

    expect(onOpenLocalLink).toHaveBeenNthCalledWith(1, 'docs/USAGE.md');
    expect(onOpenLocalLink).toHaveBeenNthCalledWith(2, '/Users/demo/project/README.md');
    expect(onOpenLocalLink).toHaveBeenNthCalledWith(3, '/Users/demo/project/SPEC.md');
    expect(screen.queryByRole('button', { name: '危险链接' })).not.toBeInTheDocument();
  });

  it('renders DeclarativeUiRenderer for both wrapped { tree } and bare UiTree responses', async () => {
    const { client: wrappedClient } = createMockClient((method) => {
      if (method === 'plugin.ui.render') {
        return {
          plugin_id: 'acme/instabox',
          view_id: 'instabox-fleet',
          tree: {
            view_id: 'instabox-fleet',
            root: { type: 'text', text: 'Wrapped Instabox View' },
          },
        };
      }
      return {};
    });
    (wrappedClient as unknown as Record<string, unknown>).onThreadEvent = vi.fn(() => () => {});
    renderWithI18n(
      <DeclarativeUiRenderer
        client={wrappedClient}
        pluginId="acme/instabox"
        viewId="instabox-fleet"
      />,
    );
    expect(await screen.findByText('Wrapped Instabox View')).toBeInTheDocument();

    const { client: bareClient } = createMockClient((method) => {
      if (method === 'plugin.ui.render') {
        return {
          view_id: 'instabox-fleet',
          root: { type: 'text', text: 'Bare Legacy Instabox View' },
        };
      }
      return {};
    });
    (bareClient as unknown as Record<string, unknown>).onThreadEvent = vi.fn(() => () => {});
    renderWithI18n(
      <DeclarativeUiRenderer
        client={bareClient}
        pluginId="acme/instabox"
        viewId="instabox-fleet"
      />,
    );
    expect(await screen.findByText('Bare Legacy Instabox View')).toBeInTheDocument();
  });
});
