import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { ToolCallItem } from '../src/rpc/protocol';
import { WorkLogGroup } from '../src/renderer/components/stream/WorkLogGroup';
import { createMockClient, renderWithI18n, TestProviders } from './testUtils';

function tc(id: string, tool_name: string, status: ToolCallItem['status'], args?: Record<string, unknown>, ok?: boolean): ToolCallItem {
  return {
    item_id: id,
    turn_id: 'turn_1',
    kind: 'tool_call',
    tool_name,
    status,
    arguments: args ?? {},
    ok,
  };
}

describe('WorkLogGroup', () => {
  it('shows [×N] concurrency badge in live preview and expands individual rows on click', async () => {
    const user = userEvent.setup();
    const { client } = createMockClient();
    renderWithI18n(
      <WorkLogGroup
        running
        client={client}
        threadId="thr_1"
        steps={[
          {
            kind: 'tools',
            id: 's1',
            calls: [
              tc('t1', 'read_file', 'running', { path: 'a.ts' }),
              tc('t2', 'read_file', 'running', { path: 'b.ts' }),
              tc('t3', 'grep', 'running', { pattern: 'render_widget' }),
            ],
          },
        ]}
      />,
    );

    expect(screen.getByText('[×3] grep: render_widget')).toBeInTheDocument();

    const toggleBtn = screen.getByRole('button', { name: /Read 2 file\(s\), searched 1 time\(s\)/i });
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false');
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(/a\.ts/)).toBeInTheDocument();
    expect(screen.getByText(/b\.ts/)).toBeInTheDocument();
  });

  it('hides raw tool box for ask_user_question-only groups with quiet status', () => {
    const { client } = createMockClient();
    renderWithI18n(
      <WorkLogGroup
        running
        client={client}
        threadId="thr_1"
        steps={[
          {
            kind: 'tools',
            id: 's1',
            calls: [tc('q1', 'ask_user_question', 'running', { questions: [{}, {}] })],
          },
        ]}
      />,
    );

    expect(screen.getByText('Asking 2 questions')).toBeInTheDocument();
    expect(screen.getByText('Waiting for your input')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('suppresses render_widget-only box once succeeded and preserves it when failed', () => {
    const { client } = createMockClient();
    const { container, rerender } = renderWithI18n(
      <WorkLogGroup
        running={false}
        client={client}
        threadId="thr_1"
        steps={[
          {
            kind: 'tools',
            id: 's1',
            calls: [tc('w1', 'render_widget', 'completed', { title: 'Plot' }, true)],
          },
        ]}
      />,
    );
    expect(container.firstChild).toBeNull();

    rerender(
      <TestProviders>
        <WorkLogGroup
          running={false}
          client={client}
          threadId="thr_1"
          steps={[
            {
              kind: 'tools',
              id: 's1',
              calls: [tc('w1', 'render_widget', 'failed', { title: 'Plot' }, false)],
            },
          ]}
        />
      </TestProviders>,
    );
    expect(screen.getByRole('button', { name: /Called 1 tool\(s\)/i })).toBeInTheDocument();
  });

  it('deduplicates identical stdout and stderr error text on failed tool cards', async () => {
    const user = userEvent.setup();
    const { client } = createMockClient();
    const dupErr =
      "Error: Tool call 'render_widget' was NOT executed because the model response was truncated at max_tokens.";
    renderWithI18n(
      <WorkLogGroup
        running={false}
        client={client}
        threadId="thr_1"
        steps={[
          {
            kind: 'tools',
            id: 's1',
            calls: [
              {
                ...tc('w_err', 'render_widget', 'failed', { title: 'Interactive UI' }, false),
                stdout: dupErr,
                stderr: dupErr,
              },
            ],
          },
        ]}
      />,
    );

    const groupToggle = screen.getByRole('button', { name: /Called 1 tool\(s\)/i });
    await user.click(groupToggle);

    const rowToggle = screen.getByRole('button', { name: /render_widget/i });
    await user.click(rowToggle);

    expect(screen.getAllByText(/was NOT executed because the model response was truncated/)).toHaveLength(1);
  });
});
