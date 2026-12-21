import { act, fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef } from 'react';
import { describe, expect, it, vi } from 'vitest';
import type { PendingPlanApproval, PendingQuestion, ToolCallItem, WidgetPayload } from '../src/rpc/protocol';
import { ThreadStreamPane } from '../src/renderer/components/app/ThreadStreamPane';
import { IntelligentWidgetCard } from '../src/renderer/components/stream/IntelligentWidgetCard';
import { QuestionCard } from '../src/renderer/components/stream/QuestionCard';
import { WorkLogGroup } from '../src/renderer/components/stream/WorkLogGroup';
import type { DisplayBlock } from '../src/renderer/components/stream/shareImage';
import { useStreamVirtualization } from '../src/renderer/components/stream/useStreamVirtualization';
import type { StreamRow } from '../src/renderer/state/stream';
import { createMockClient, renderWithI18n, TestProviders } from './testUtils';

function makeQuestion(overrides?: Partial<PendingQuestion>): PendingQuestion {
  return {
    question_id: 'qst_r2',
    thread_id: 'thr_1',
    turn_id: 'turn_1',
    title: 'Choose Approach',
    questions: [
      {
        id: 'q1',
        header: 'Client',
        question: 'Which client should we use?',
        options: [
          { label: 'httpx' },
          { label: 'urllib' },
        ],
        multi_select: false,
        allow_other: true,
      },
    ],
    ...overrides,
  };
}

function makePlanApproval(overrides?: Partial<PendingPlanApproval>): PendingPlanApproval {
  return {
    approval_id: 'plan_1',
    thread_id: 'thr_1',
    turn_id: 'turn_1',
    title: 'Plan Alpha',
    summary: 'First plan summary',
    plan_file: 'plan.md',
    ...overrides,
  };
}

function makeBlocks(count: number, suffix = ''): DisplayBlock[] {
  return Array.from({ length: count }, (_, i) => ({
    kind: 'prompt' as const,
    id: `blk-${i}`,
    text: `Prompt message ${i}${suffix}`,
    turnId: `turn_${i}`,
  }));
}

describe('R2-P1-16: QuestionCard global keydown scoping', () => {
  it('ignores keyboard shortcuts while a modal dialog is open in the DOM', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();

    renderWithI18n(
      <>
        <QuestionCard question={makeQuestion()} client={client} threadId="thr_1" />
        <div role="dialog" aria-modal="true">
          <button type="button">Modal Action</button>
        </div>
      </>,
    );

    await user.keyboard('1');
    await user.keyboard('{Enter}');
    await user.keyboard('{Escape}');

    expect(call).not.toHaveBeenCalled();
  });

  it('ignores keyboard shortcuts when keyboardEnabled is false', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();

    renderWithI18n(
      <QuestionCard
        question={makeQuestion()}
        client={client}
        threadId="thr_1"
        keyboardEnabled={false}
      />,
    );

    await user.keyboard('2');
    await user.keyboard('{Enter}');
    await user.keyboard('{Escape}');

    expect(call).not.toHaveBeenCalled();
  });

  it('ignores keydown events originating from another split pane <main>', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();

    renderWithI18n(
      <div>
        <main data-testid="pane-primary">
          <QuestionCard question={makeQuestion()} client={client} threadId="thr_1" />
        </main>
        <main data-testid="pane-secondary">
          <button type="button">Other Pane Focus</button>
        </main>
      </div>,
    );

    const otherBtn = screen.getByRole('button', { name: 'Other Pane Focus' });
    otherBtn.focus();
    fireEvent.keyDown(otherBtn, { key: '1' });
    fireEvent.keyDown(otherBtn, { key: 'Escape' });

    expect(call).not.toHaveBeenCalled();

    // Moving focus back into the primary pane re-enables keyboard shortcuts.
    const optBtn = screen.getByRole('button', { name: /httpx/i });
    optBtn.focus();
    await user.keyboard('2');
    await user.keyboard('{Enter}');

    expect(call).toHaveBeenCalledWith(
      'question.resolve',
      expect.objectContaining({
        thread_id: 'thr_1',
        question_id: 'qst_r2',
        cancelled: false,
      }),
    );
  });
});

describe('R2-P2-12: PlanReviewCard keyed by approval_id in ThreadStreamPane', () => {
  it('resets reviseOpen and feedback state when pendingPlanApproval.approval_id changes', async () => {
    const user = userEvent.setup();
    const { client } = createMockClient();
    const noop = () => {};

    const { rerender } = renderWithI18n(
      <ThreadStreamPane
        rows={[]}
        client={client}
        threadId="thr_1"
        title="Thread 1"
        running={false}
        slotEntries={[]}
        slotConflicts={[]}
        pendingPlanApproval={makePlanApproval({ approval_id: 'plan_1', title: 'Plan Alpha' })}
        onPin={noop}
        onOpenTelemetry={noop}
        onFork={noop}
      />,
    );

    await user.click(screen.getByRole('button', { name: /Request changes/i }));
    const textarea = screen.getByRole('textbox');
    await user.type(textarea, 'Please split step 2');
    expect(textarea).toHaveValue('Please split step 2');

    rerender(
      <TestProviders>
        <ThreadStreamPane
          rows={[]}
          client={client}
          threadId="thr_2"
          title="Thread 2"
          running={false}
          slotEntries={[]}
          slotConflicts={[]}
          pendingPlanApproval={makePlanApproval({
            approval_id: 'plan_2',
            thread_id: 'thr_2',
            title: 'Plan Beta',
          })}
          onPin={noop}
          onOpenTelemetry={noop}
          onFork={noop}
        />
      </TestProviders>,
    );

    expect(screen.getByText('Plan Beta')).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue('Please split step 2')).not.toBeInTheDocument();
  });
});

describe('R2-P2-17: Auto-scroll virtualization and trailing command_output', () => {
  it('jumps once per highlightedBlockId and does not re-yank scrollTop on offsets changes', () => {
    let scrollerEl: HTMLDivElement | null = null;

    function VirtualHarness({
      blocks,
      highlightedBlockId,
    }: {
      blocks: DisplayBlock[];
      highlightedBlockId: string | null;
    }) {
      const containerRef = useRef<HTMLDivElement>(null);
      const scrollerRef = useRef<HTMLDivElement>(null);
      const res = useStreamVirtualization({
        displayBlocks: blocks,
        containerRef,
        scrollerRef,
        threadId: 'thr_virt',
        running: true,
        highlightedBlockId,
      });
      return (
        <div
          ref={(el) => {
            (scrollerRef as { current: HTMLDivElement | null }).current = el;
            scrollerEl = el;
          }}
          data-testid="scroller"
        >
          <div ref={containerRef} data-virtualized={String(res.virtualized)}>
            {res.visibleBlocks.map((b) => (
              <div key={b.id}>{b.id}</div>
            ))}
          </div>
        </div>
      );
    }

    const initialBlocks = makeBlocks(35);
    const { rerender } = renderWithI18n(
      <VirtualHarness blocks={initialBlocks} highlightedBlockId={null} />,
    );

    expect(scrollerEl).not.toBeNull();
    Object.defineProperty(scrollerEl!, 'clientHeight', { configurable: true, value: 400 });
    Object.defineProperty(scrollerEl!, 'scrollHeight', { configurable: true, value: 5000 });

    // Jump to blk-5.
    rerender(
      <TestProviders>
        <VirtualHarness blocks={initialBlocks} highlightedBlockId="blk-5" />
      </TestProviders>,
    );
    const jumpedTop = scrollerEl!.scrollTop;
    expect(jumpedTop).toBeGreaterThan(0);

    // User scrolls elsewhere during the highlight window.
    scrollerEl!.scrollTop = 1234;

    // Streaming appends/mutates blocks (recomputing offsets) while highlightedBlockId is unchanged.
    const updatedBlocks = makeBlocks(36, ' streaming delta text that changes height estimates');
    rerender(
      <TestProviders>
        <VirtualHarness blocks={updatedBlocks} highlightedBlockId="blk-5" />
      </TestProviders>,
    );

    // Scroll position must NOT be yanked back to jumpedTop.
    expect(scrollerEl!.scrollTop).toBe(1234);

    // Clearing highlight and re-highlighting blk-5 jumps again.
    rerender(
      <TestProviders>
        <VirtualHarness blocks={updatedBlocks} highlightedBlockId={null} />
      </TestProviders>,
    );
    rerender(
      <TestProviders>
        <VirtualHarness blocks={updatedBlocks} highlightedBlockId="blk-5" />
      </TestProviders>,
    );
    expect(scrollerEl!.scrollTop).toBe(jumpedTop);
  });

  it('does not re-snap to bottom for an already-seen trailing command_output when user scrolled up', () => {
    const { client } = createMockClient();
    const noop = () => {};
    const origRaf = window.requestAnimationFrame;
    const origCancelRaf = window.cancelAnimationFrame;
    window.requestAnimationFrame = (cb: FrameRequestCallback) => {
      cb(0);
      return 1;
    };
    window.cancelAnimationFrame = () => {};

    try {
      const cmdRow1: StreamRow = {
        type: 'command_output',
        id: 'cmd_1',
        command: '/status',
        text: 'OK',
      };
      const baseRows: StreamRow[] = [
        { type: 'prompt', text: 'Hello', turnId: 't1' },
        cmdRow1,
      ];

      const { container, rerender } = renderWithI18n(
        <ThreadStreamPane
          rows={baseRows}
          client={client}
          threadId="thr_cmd"
          title="Cmd Thread"
          running={false}
          slotEntries={[]}
          slotConflicts={[]}
          pendingPlanApproval={null}
          onPin={noop}
          onOpenTelemetry={noop}
          onFork={noop}
        />,
      );

      const viewport = container.querySelector('.overflow-y-auto') as HTMLDivElement | null;
      expect(viewport).not.toBeNull();
      Object.defineProperty(viewport!, 'scrollHeight', { configurable: true, value: 2000 });
      Object.defineProperty(viewport!, 'clientHeight', { configurable: true, value: 400 });

      // Simulate user scrolling up away from the bottom.
      viewport!.scrollTop = 100;
      act(() => {
        fireEvent.scroll(viewport!);
      });
      expect(viewport!.scrollTop).toBe(100);

      // Re-render with a new rows array whose last element is STILL cmd_1 (e.g. pinning earlier row)
      // and running toggled. Must NOT yank scrollTop back to 2000.
      const updatedRowsSameTail: StreamRow[] = [
        { type: 'prompt', text: 'Hello updated', turnId: 't1' },
        cmdRow1,
      ];
      rerender(
        <TestProviders>
          <ThreadStreamPane
            rows={updatedRowsSameTail}
            client={client}
            threadId="thr_cmd"
            title="Cmd Thread"
            running={true}
            slotEntries={[]}
            slotConflicts={[]}
            pendingPlanApproval={null}
            onPin={noop}
            onOpenTelemetry={noop}
            onFork={noop}
          />
        </TestProviders>,
      );
      expect(viewport!.scrollTop).toBe(100);

      // Appending a NEW command_output row (cmd_2) SHOULD snap to bottom.
      const cmdRow2: StreamRow = {
        type: 'command_output',
        id: 'cmd_2',
        command: '/cost',
        text: 'Cost OK',
      };
      rerender(
        <TestProviders>
          <ThreadStreamPane
            rows={[...updatedRowsSameTail, cmdRow2]}
            client={client}
            threadId="thr_cmd"
            title="Cmd Thread"
            running={false}
            slotEntries={[]}
            slotConflicts={[]}
            pendingPlanApproval={null}
            onPin={noop}
            onOpenTelemetry={noop}
            onFork={noop}
          />
        </TestProviders>,
      );
      expect(viewport!.scrollTop).toBe(2000);
    } finally {
      window.requestAnimationFrame = origRaf;
      window.cancelAnimationFrame = origCancelRaf;
    }
  });
});

describe('R2-P3-2: IntelligentWidgetCard live theme on re-expand & WorkLogGroup cancelled question', () => {
  const SAMPLE_WIDGET: WidgetPayload = {
    widget_id: 'wid_theme',
    title: 'Theme Widget',
    html: '<div>Body</div>',
    height: 300,
  };

  it('pushes fresh dark theme doc + live theme on Electron iframe load after collapse/theme-toggle/expand', async () => {
    const user = userEvent.setup();
    const winAny = window as unknown as { tobi?: unknown };
    const prevTobi = winAny.tobi;
    const hadDark = document.documentElement.classList.contains('dark');
    const prevDataTheme = document.documentElement.getAttribute('data-theme');
    winAny.tobi = {};
    document.documentElement.classList.remove('dark');
    document.documentElement.setAttribute('data-theme', 'light');

    try {
      renderWithI18n(<IntelligentWidgetCard widget={SAMPLE_WIDGET} />);

      // Collapse widget.
      await user.click(screen.getByRole('button', { name: 'Collapse widget' }));
      expect(screen.queryByTitle('Theme Widget')).not.toBeInTheDocument();

      // Toggle app theme to dark while collapsed.
      document.documentElement.classList.add('dark');
      document.documentElement.setAttribute('data-theme', 'dark');

      // Re-expand widget.
      await user.click(screen.getByRole('button', { name: 'Expand widget' }));
      const iframe = screen.getByTitle('Theme Widget') as HTMLIFrameElement;

      const postMessage = vi.fn();
      Object.defineProperty(iframe, 'contentWindow', {
        configurable: true,
        value: { postMessage } as unknown as Window,
      });

      fireEvent.load(iframe);

      expect(postMessage).toHaveBeenCalledWith(
        {
          type: 'tobi:widget:render',
          widgetId: 'wid_theme',
          html: expect.stringContaining('data-theme="dark"'),
        },
        '*',
      );
      expect(postMessage).toHaveBeenCalledWith(
        expect.objectContaining({
          type: 'tobi:theme',
          theme: 'dark',
        }),
        '*',
      );
    } finally {
      if (prevTobi === undefined) delete winAny.tobi;
      else winAny.tobi = prevTobi;
      if (hadDark) document.documentElement.classList.add('dark');
      else document.documentElement.classList.remove('dark');
      if (prevDataTheme === null) document.documentElement.removeAttribute('data-theme');
      else document.documentElement.setAttribute('data-theme', prevDataTheme);
    }
  });

  it('re-samples fresh theme into srcDoc on re-expand in non-Electron mode', async () => {
    const user = userEvent.setup();
    const hadDark = document.documentElement.classList.contains('dark');
    const prevDataTheme = document.documentElement.getAttribute('data-theme');
    document.documentElement.classList.remove('dark');
    document.documentElement.setAttribute('data-theme', 'light');

    try {
      renderWithI18n(<IntelligentWidgetCard widget={SAMPLE_WIDGET} />);
      const iframe1 = screen.getByTitle('Theme Widget') as HTMLIFrameElement;
      expect(iframe1.getAttribute('srcdoc')).toContain('data-theme="light"');

      await user.click(screen.getByRole('button', { name: 'Collapse widget' }));
      document.documentElement.classList.add('dark');
      document.documentElement.setAttribute('data-theme', 'dark');

      await user.click(screen.getByRole('button', { name: 'Expand widget' }));
      const iframe2 = screen.getByTitle('Theme Widget') as HTMLIFrameElement;
      expect(iframe2.getAttribute('srcdoc')).toContain('data-theme="dark"');
    } finally {
      if (hadDark) document.documentElement.classList.add('dark');
      else document.documentElement.classList.remove('dark');
      if (prevDataTheme === null) document.documentElement.removeAttribute('data-theme');
      else document.documentElement.setAttribute('data-theme', prevDataTheme);
    }
  });

  it('labels a cancelled ask_user_question with ok == null as skippedStatus, not answeredStatus', () => {
    const { client } = createMockClient();
    const cancelledQuestionCall: ToolCallItem = {
      item_id: 'q_cancel',
      turn_id: 'turn_1',
      kind: 'tool_call',
      tool_name: 'ask_user_question',
      status: 'cancelled',
      arguments: { questions: [{ id: 'q1', question: 'Pick one' }] },
      ok: undefined,
    };

    renderWithI18n(
      <WorkLogGroup
        running={false}
        client={client}
        threadId="thr_1"
        steps={[{ kind: 'tools', id: 's1', calls: [cancelledQuestionCall] }]}
      />,
    );

    expect(screen.getByText('Skipped question prompt')).toBeInTheDocument();
    expect(screen.queryByText(/Answered/i)).not.toBeInTheDocument();
  });

  it('does not silently suppress a cancelled render_widget call when ok == null', () => {
    const { client } = createMockClient();
    const cancelledWidgetCall: ToolCallItem = {
      item_id: 'w_cancel',
      turn_id: 'turn_1',
      kind: 'tool_call',
      tool_name: 'render_widget',
      status: 'cancelled',
      arguments: { title: 'Chart' },
      ok: undefined,
    };

    renderWithI18n(
      <WorkLogGroup
        running={false}
        client={client}
        threadId="thr_1"
        steps={[{ kind: 'tools', id: 's1', calls: [cancelledWidgetCall] }]}
      />,
    );

    expect(screen.getByRole('button', { name: /Called 1 tool\(s\)/i })).toBeInTheDocument();
  });
});
