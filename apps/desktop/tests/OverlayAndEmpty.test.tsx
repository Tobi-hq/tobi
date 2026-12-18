import { useRef, useState } from 'react';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import {
  AnchoredPopover,
  Button,
  EmptyState,
  PluginsWireframe,
  SearchNoResultsWireframe,
  friendlyErrorMessage,
} from '../src/renderer/components/ui';
import { renderWithI18n } from './testUtils';

function PopoverHarness() {
  const [open, setOpen] = useState(false);
  const btnRef = useRef<HTMLButtonElement>(null);
  return (
    <div>
      <button ref={btnRef} type="button" onClick={() => setOpen((v) => !v)}>
        Open menu
      </button>
      <AnchoredPopover
        open={open}
        anchorRef={btnRef}
        onClose={() => setOpen(false)}
        ariaLabel="Sample popover"
      >
        <div role="menuitem">Item A</div>
      </AnchoredPopover>
    </div>
  );
}

describe('Overlay positioning & EmptyState system', () => {
  it('renders AnchoredPopover in a portal and closes on Escape', async () => {
    const user = userEvent.setup();
    renderWithI18n(<PopoverHarness />);

    await user.click(screen.getByRole('button', { name: 'Open menu' }));
    const menu = screen.getByRole('menu', { name: 'Sample popover' });
    expect(menu).toBeInTheDocument();
    expect(menu.parentElement).toBe(document.body);

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu', { name: 'Sample popover' })).not.toBeInTheDocument();
  });

  it('supports page, card, row, and menu EmptyState sizes with live announcements and error details', async () => {
    const user = userEvent.setup();
    renderWithI18n(
      <div>
        <EmptyState
          size="page"
          illustration={<PluginsWireframe />}
          title="No plugins yet"
          description="Install a plugin to extend tools."
          details="ECONNRESET: socket hang up"
          detailsLabel="Details"
          action={<Button variant="primary">Browse</Button>}
        />
        <EmptyState size="card" icon="folder_open" title="No projects" />
        <EmptyState size="row" title="No forwarded ports" />
        <EmptyState size="menu" live title='No matches for "xyz"' />
        <EmptyState
          size="page"
          live
          illustration={<SearchNoResultsWireframe />}
          title="No search results"
        />
      </div>,
    );

    expect(screen.getByText('No plugins yet')).toBeInTheDocument();
    expect(screen.getByText('No projects')).toBeInTheDocument();
    expect(screen.getByText('No forwarded ports')).toBeInTheDocument();
    const liveRegions = screen.getAllByRole('status');
    expect(liveRegions.length).toBeGreaterThanOrEqual(2);

    expect(screen.queryByText('ECONNRESET: socket hang up')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Details' }));
    expect(screen.getByText('ECONNRESET: socket hang up')).toBeInTheDocument();
  });

  it('maps raw technical errors into calm human-readable copy', () => {
    const labels = {
      loadFailedTitle: "Couldn't load this section",
      connectionLostDesc: 'The connection dropped. Nothing was lost.',
      timeoutDesc: 'The request timed out. Try again in a moment.',
      genericDesc: 'Something interrupted loading. Nothing was lost.',
    };
    const netErr = friendlyErrorMessage('TypeError: Failed to fetch (ECONNRESET)', labels);
    expect(netErr.title).toBe(labels.loadFailedTitle);
    expect(netErr.description).toBe(labels.connectionLostDesc);
    expect(netErr.details).toContain('ECONNRESET');

    const timeoutErr = friendlyErrorMessage('RPC request timed out after 30000ms', labels);
    expect(timeoutErr.description).toBe(labels.timeoutDesc);
  });
});
