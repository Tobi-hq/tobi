import { fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { WidgetPayload } from '../src/rpc/protocol';
import { IntelligentWidgetCard } from '../src/renderer/components/stream/IntelligentWidgetCard';
import { renderWithI18n } from './testUtils';

const SAMPLE_WIDGET: WidgetPayload = {
  widget_id: 'wid_demo',
  title: 'KV Cache Visualizer',
  html: '<div>Interactive Widget</div>',
  summary: 'Compaction simulator',
  height: 360,
};

describe('IntelligentWidgetCard', () => {
  it('enforces sandbox="allow-scripts" and no-referrer on iframe and supports collapse/expand & inspector', async () => {
    const user = userEvent.setup();
    const onOpenInInspector = vi.fn();

    renderWithI18n(
      <IntelligentWidgetCard widget={SAMPLE_WIDGET} onOpenInInspector={onOpenInInspector} />,
    );

    const iframe = screen.getByTitle('KV Cache Visualizer') as HTMLIFrameElement;
    expect(iframe).toHaveAttribute('sandbox', 'allow-scripts');
    expect(iframe.getAttribute('sandbox')).not.toContain('allow-same-origin');
    expect(iframe.getAttribute('sandbox')).not.toContain('allow-top-navigation');
    expect(iframe).toHaveAttribute('referrerpolicy', 'no-referrer');

    await user.click(screen.getByRole('button', { name: 'Open in Inspector' }));
    expect(onOpenInInspector).toHaveBeenCalledWith(SAMPLE_WIDGET);

    await user.click(screen.getByRole('button', { name: 'Collapse widget' }));
    expect(screen.queryByTitle('KV Cache Visualizer')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Expand widget' }));
    expect(screen.getByTitle('KV Cache Visualizer')).toBeInTheDocument();
  });

  it('forwards window.tobi.sendPrompt messages only when source & widgetId match', () => {
    const onSendWidgetPrompt = vi.fn();
    renderWithI18n(
      <IntelligentWidgetCard widget={SAMPLE_WIDGET} onSendWidgetPrompt={onSendWidgetPrompt} />,
    );

    const iframe = screen.getByTitle('KV Cache Visualizer') as HTMLIFrameElement;
    const mockIframeWin = { postMessage: vi.fn() } as unknown as Window;
    Object.defineProperty(iframe, 'contentWindow', {
      configurable: true,
      value: mockIframeWin,
    });

    // Wrong source should be ignored.
    fireEvent(
      window,
      new MessageEvent('message', {
        source: window,
        data: { type: 'tobi:widget:send_prompt', widgetId: 'wid_demo', text: 'spoofed' },
      }),
    );
    expect(onSendWidgetPrompt).not.toHaveBeenCalled();

    // Wrong widgetId should be ignored.
    fireEvent(
      window,
      new MessageEvent('message', {
        source: mockIframeWin,
        data: { type: 'tobi:widget:send_prompt', widgetId: 'other_id', text: 'wrong widget' },
      }),
    );
    expect(onSendWidgetPrompt).not.toHaveBeenCalled();

    // Valid source & widgetId forwards cleanly.
    fireEvent(
      window,
      new MessageEvent('message', {
        source: mockIframeWin,
        data: { type: 'tobi:widget:send_prompt', widgetId: 'wid_demo', text: 'Explain step 4' },
      }),
    );
    expect(onSendWidgetPrompt).toHaveBeenCalledWith('Explain step 4');
  });

  it('uses tobi-widget:// protocol in Electron and posts widget HTML on ready without relaxing sandbox', () => {
    const winAny = window as unknown as { tobi?: unknown };
    const prevTobi = winAny.tobi;
    winAny.tobi = {};
    try {
      renderWithI18n(<IntelligentWidgetCard widget={SAMPLE_WIDGET} />);

      const iframe = screen.getByTitle('KV Cache Visualizer') as HTMLIFrameElement;
      expect(iframe).toHaveAttribute('src', 'tobi-widget://sandbox/wid_demo');
      expect(iframe).not.toHaveAttribute('srcdoc');
      expect(iframe).toHaveAttribute('sandbox', 'allow-scripts');
      expect(iframe.getAttribute('sandbox')).not.toContain('allow-same-origin');
      expect(iframe).toHaveAttribute('referrerpolicy', 'no-referrer');

      const postMessage = vi.fn();
      const mockIframeWin = { postMessage } as unknown as Window;
      Object.defineProperty(iframe, 'contentWindow', {
        configurable: true,
        value: mockIframeWin,
      });

      fireEvent(
        window,
        new MessageEvent('message', {
          source: mockIframeWin,
          data: { type: 'tobi:widget:ready' },
        }),
      );

      expect(postMessage).toHaveBeenCalledWith(
        {
          type: 'tobi:widget:render',
          widgetId: 'wid_demo',
          html: expect.stringContaining('Interactive Widget'),
        },
        '*',
      );
    } finally {
      if (prevTobi === undefined) delete winAny.tobi;
      else winAny.tobi = prevTobi;
    }
  });

  it('renders native declarative spec seamlessly without iframe and updates live expressions locally', async () => {
    const user = userEvent.setup();
    const onSendWidgetPrompt = vi.fn();
    const nativeWidget: WidgetPayload = {
      widget_id: 'wid_native',
      title: 'KV Cache Estimator',
      mode: 'native',
      html: '',
      spec: {
        state: { turns: 20, hitRate: 80 },
        body: [
          {
            type: 'slider',
            bind: 'hitRate',
            label: 'Hit Rate',
            min: 0,
            max: 100,
            step: 5,
            unit: '%',
          },
          {
            type: 'metric',
            label: 'Cached Turns',
            value: '{{round(turns * hitRate / 100)}} / {{turns}}',
            tone: 'positive',
          },
          {
            type: 'button',
            label: 'Apply config',
            action: 'send_prompt',
            prompt: 'Target {{hitRate}}% hit rate',
          },
        ],
      },
    };

    renderWithI18n(
      <IntelligentWidgetCard
        widget={nativeWidget}
        onSendWidgetPrompt={onSendWidgetPrompt}
      />,
    );

    expect(screen.queryByTitle('KV Cache Estimator')).not.toBeInTheDocument();
    expect(screen.getByText('16 / 20')).toBeInTheDocument();

    const slider = screen.getByRole('slider', { name: 'Hit Rate' });
    fireEvent.change(slider, { target: { value: '50' } });
    expect(screen.getByText('10 / 20')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Apply config' }));
    expect(onSendWidgetPrompt).toHaveBeenCalledWith('Target 50% hit rate');
  });

  it('renders native line_chart and filters unsafe URLs in image_grid', () => {
    const galleryWidget: WidgetPayload = {
      widget_id: 'wid_gallery',
      title: 'Weather & Sizing',
      mode: 'native',
      html: '',
      spec: {
        body: [
          {
            type: 'line_chart',
            label: 'Temperature',
            items: [
              { label: 'Sat', value: 45, display: '45°' },
              { label: 'Sun', value: 53, display: '53°' },
              { label: 'Mon', value: 48, display: '48°' },
            ],
          },
          {
            type: 'image_grid',
            columns: 2,
            items: [
              { url: 'https://example.com/36mm.jpg', title: '36 mm', subtitle: 'Classic' },
              { url: 'javascript:alert(1)', title: 'Blocked', subtitle: 'Unsafe' },
            ],
          },
        ],
      },
    };

    renderWithI18n(<IntelligentWidgetCard widget={galleryWidget} />);

    expect(screen.getByRole('img', { name: 'Temperature' })).toBeInTheDocument();
    expect(screen.getByText('53°')).toBeInTheDocument();
    expect(screen.getByAltText('36 mm')).toHaveAttribute('src', 'https://example.com/36mm.jpg');
    expect(screen.queryByText('Blocked')).not.toBeInTheDocument();
  });
});
