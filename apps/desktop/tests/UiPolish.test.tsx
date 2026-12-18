import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { BackgroundTaskRecord, PluginUiViewDescriptor } from '../src/rpc/protocol';
import { PINNED_PLUGIN_VIEWS_KEY } from '../src/renderer/components/app/storage';
import { ShellTaskCard } from '../src/renderer/components/panes/ShellTaskCard';
import { PluginRailNavSection } from '../src/renderer/components/rail/PluginRailNavSection';
import { MiddleTruncate, PropertyGrid } from '../src/renderer/components/ui';
import { renderWithI18n } from './testUtils';

function makeRailView(id: string, title: string): PluginUiViewDescriptor {
  return {
    plugin_id: `acme/${id}`,
    view_id: `${id}-main`,
    slot: 'sidebar_view',
    title,
    icon: 'widgets',
    layer: 'declarative',
  };
}

describe('UI polish & plugin rail overflow', () => {
  beforeEach(() => {
    window.localStorage?.removeItem?.(PINNED_PLUGIN_VIEWS_KEY);
  });

  it('folds extra plugin rail views into a popover with pin/unpin controls', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const views = [
      makeRailView('instabox', 'Instabox'),
      makeRailView('linear', 'Linear'),
      makeRailView('grafana', 'Grafana'),
      makeRailView('sentry', 'Sentry'),
    ];

    renderWithI18n(
      <PluginRailNavSection
        views={views}
        activeViewIsPlugin={false}
        activePluginViewKey={null}
        onSelectPluginView={onSelect}
        onOpenPlugins={vi.fn()}
      />,
    );

    // First 2 views pinned directly on the rail; remaining 2 folded under +2 trigger.
    expect(screen.getByRole('button', { name: 'Instabox' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Linear' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Grafana' })).not.toBeInTheDocument();
    expect(screen.getByText('+2')).toBeInTheDocument();

    // Open overflow popover -> all 4 views listed with pin buttons.
    await user.click(screen.getByRole('button', { name: /Plugin views/i }));
    expect(screen.getByText('Grafana')).toBeInTheDocument();
    expect(screen.getByText('Sentry')).toBeInTheDocument();

    // Pin Grafana -> +2 drops to +1 and Grafana appears directly on rail.
    const pinButtons = screen.getAllByRole('button', { name: 'Pin to sidebar' });
    await user.click(pinButtons[0]);
    expect(screen.getByText('+1')).toBeInTheDocument();
  });

  it('collapses long ShellTaskCard commands by default and expands on click', async () => {
    const user = userEvent.setup();
    const longCmd =
      'python -m pytest packages/tobi-harness/tests/test_sandbox_file_sync.py packages/tobi-harness/tests/test_plugin_rpc_e2e.py --maxfail=1 --verbose --durations=10';
    const task: BackgroundTaskRecord = {
      task_id: 'tsk_abcdef123456',
      thread_id: 'thr_1',
      command: longCmd,
      status: 'running',
      pid: 4242,
      is_daemon: false,
      total_lines: 12,
    };

    const { container } = renderWithI18n(
      <ShellTaskCard
        task={task}
        expanded={false}
        busy={false}
        logsBusy={false}
        stdinDraft=""
        onToggleLogs={vi.fn()}
        onRefreshLogs={vi.fn()}
        onKill={vi.fn()}
        onStdinChange={vi.fn()}
        onSendStdin={vi.fn()}
      />,
    );

    const codeEl = container.querySelector('[data-command-collapsed]');
    expect(codeEl).toHaveAttribute('data-command-collapsed', 'true');
    const toggleBtn = screen.getByRole('button', { name: /Show full command/i });
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false');

    await user.click(toggleBtn);
    expect(codeEl).toHaveAttribute('data-command-collapsed', 'false');
    expect(screen.getByRole('button', { name: /Collapse command/i })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('MiddleTruncate preserves filename tail and PropertyGrid renders aligned label/value pairs', () => {
    renderWithI18n(
      <div>
        <MiddleTruncate text="packages/tobi-harness/src/tobi_harness/sandbox/file_sync.py" mode="path" />
        <PropertyGrid
          columns={2}
          items={[
            { key: 'a', label: 'Backend', value: 'instabox (proxied)', mono: true },
            { key: 'b', label: 'Transferred', value: '↑3 ↓1', mono: true },
          ]}
        />
      </div>,
    );

    expect(screen.getByText('file_sync.py')).toBeInTheDocument();
    expect(screen.getByText('Backend')).toBeInTheDocument();
    expect(screen.getByText('instabox (proxied)')).toBeInTheDocument();
    expect(screen.getByText('↑3 ↓1')).toBeInTheDocument();
  });
});
