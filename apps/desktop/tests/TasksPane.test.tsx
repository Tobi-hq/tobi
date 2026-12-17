import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { BackgroundTaskRecord } from '../src/rpc/protocol';
import { TasksPane } from '../src/renderer/components/TasksPane';
import { InspectorLauncher } from '../src/renderer/components/inspector/InspectorLauncher';
import { createMockClient, renderWithI18n } from './testUtils';

const SAMPLE_TASKS: BackgroundTaskRecord[] = [
  {
    task_id: 'task_c',
    thread_id: 'thr_child',
    label: '后台并发 C',
    command: 'python3 -c "print(\'C\')"',
    status: 'completed',
    pid: 63334,
    duration_s: 2.0,
    started_at: 300,
  },
  {
    task_id: 'task_b',
    thread_id: 'thr_child',
    label: '后台并发 B',
    command: 'python3 -c "print(\'B\')"',
    status: 'completed',
    pid: 63333,
    duration_s: 2.0,
    started_at: 200,
  },
];

describe('TasksPane & InspectorLauncher', () => {
  it('queries task.list by the current threadId and renders returned background tasks', async () => {
    const { call, client } = createMockClient((method, params) => {
      if (method === 'task.list' && params?.thread_id === 'thr_child') {
        return { tasks: SAMPLE_TASKS };
      }
      return { tasks: [] };
    });

    renderWithI18n(<TasksPane client={client} threadId="thr_child" />);

    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('task.list', {
        thread_id: 'thr_child',
        include_finished: true,
      });
    });

    expect(await screen.findByText('task_c')).toBeInTheDocument();
    expect(screen.getByText('task_b')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
  });

  it('shows task count badge and labels in InspectorLauncher and opens tasks pane on View all', async () => {
    const user = userEvent.setup();
    const onOpenTool = vi.fn();

    renderWithI18n(
      <InspectorLauncher
        pluginViews={[]}
        tasks={SAMPLE_TASKS}
        runs={[]}
        onOpenTool={onOpenTool}
        onOpenPluginView={vi.fn()}
      />,
    );

    expect(screen.getByText('Background tasks')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText('后台并发 C')).toBeInTheDocument();
    expect(screen.getByText('后台并发 B')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'View all' }));
    expect(onOpenTool).toHaveBeenCalledWith('tasks');
  });
});
