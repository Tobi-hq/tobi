import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { I18nProvider } from '../src/renderer/i18n';
import { Markdown } from '../src/renderer/components/stream/MarkdownView';
import { CollapsedRailBar } from '../src/renderer/components/rail/CollapsedRailBar';

describe('Inline glossary term popover', () => {
  it('parses [Term](term:explanation) and opens popover', () => {
    render(
      <I18nProvider initialLocale="en">
        <Markdown text="Display density is 123 [PPI](term:Pixels per inch, higher means sharper text) on 2K." />
      </I18nProvider>,
    );

    const trigger = screen.getByRole('button', { name: 'Explain term: PPI' });
    expect(trigger).toBeTruthy();
    expect(trigger.getAttribute('aria-expanded')).toBe('false');

    fireEvent.click(trigger);
    expect(trigger.getAttribute('aria-expanded')).toBe('true');

    const dialog = screen.getByRole('dialog', { name: 'PPI' });
    expect(dialog.textContent).toContain('Pixels per inch, higher means sharper text');

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'PPI' })).toBeNull();
  });
});

describe('CollapsedRailBar new conversation button', () => {
  it('renders new-conversation button when onNewConversation is provided', () => {
    const onNewConversation = vi.fn();
    render(
      <I18nProvider initialLocale="en">
        <CollapsedRailBar onNewConversation={onNewConversation} />
      </I18nProvider>,
    );

    const btn = screen.getByRole('button', { name: 'New conversation' });
    fireEvent.click(btn);
    expect(onNewConversation).toHaveBeenCalledTimes(1);
  });
});
