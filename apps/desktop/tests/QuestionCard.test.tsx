import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { PendingQuestion } from '../src/rpc/protocol';
import { QuestionCard } from '../src/renderer/components/stream/QuestionCard';
import { createMockClient, renderWithI18n } from './testUtils';

function makeQuestion(overrides?: Partial<PendingQuestion>): PendingQuestion {
  return {
    question_id: 'qst_1',
    thread_id: 'thr_1',
    turn_id: 'turn_1',
    title: 'Choose Approach',
    questions: [
      {
        id: 'q1',
        header: 'Client',
        question: 'Which HTTP library should we use?',
        options: [
          { label: 'httpx (Recommended)', description: 'HTTP/2 + SOCKS + pooling' },
          { label: 'urllib', description: 'Stdlib fallback' },
        ],
        multi_select: false,
        allow_other: true,
      },
    ],
    ...overrides,
  };
}

describe('QuestionCard', () => {
  it('submits selected option via click', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();
    renderWithI18n(<QuestionCard question={makeQuestion()} client={client} threadId="thr_1" />);

    await user.click(screen.getByRole('button', { name: /httpx \(Recommended\)/i }));
    await user.click(screen.getByRole('button', { name: /^Submit/i }));

    expect(call).toHaveBeenCalledWith('question.resolve', {
      thread_id: 'thr_1',
      question_id: 'qst_1',
      answers: [
        {
          id: 'q1',
          question: 'Which HTTP library should we use?',
          selected: ['httpx (Recommended)'],
        },
      ],
      cancelled: false,
    });
  });

  it('supports keyboard digit quick-select + Enter submit', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();
    renderWithI18n(<QuestionCard question={makeQuestion()} client={client} threadId="thr_1" />);

    await user.keyboard('2');
    await user.keyboard('{Enter}');

    expect(call).toHaveBeenCalledWith('question.resolve', {
      thread_id: 'thr_1',
      question_id: 'qst_1',
      answers: [
        {
          id: 'q1',
          question: 'Which HTTP library should we use?',
          selected: ['urllib'],
        },
      ],
      cancelled: false,
    });
  });

  it('submits custom Other text input', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();
    renderWithI18n(<QuestionCard question={makeQuestion()} client={client} threadId="thr_1" />);

    const input = screen.getByPlaceholderText(/Other \(write your answer\)/i);
    await user.type(input, 'aiohttp');
    await user.click(screen.getByRole('button', { name: /^Submit/i }));

    expect(call).toHaveBeenCalledWith('question.resolve', {
      thread_id: 'thr_1',
      question_id: 'qst_1',
      answers: [
        {
          id: 'q1',
          question: 'Which HTTP library should we use?',
          selected: [],
          other_text: 'aiohttp',
        },
      ],
      cancelled: false,
    });
  });

  it('navigates multi-question steps and handles Skip cancellation', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient();
    const multi = makeQuestion({
      questions: [
        { id: 'q1', question: 'First question?', options: [{ label: 'Alpha' }], allow_other: true },
        { id: 'q2', question: 'Second question?', options: [{ label: 'Beta' }], allow_other: true },
      ],
    });
    renderWithI18n(<QuestionCard question={multi} client={client} threadId="thr_1" />);

    expect(screen.getByText('First question?')).toBeInTheDocument();
    expect(screen.getByText('1/2')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Continue/i }));
    expect(screen.getByText('Second question?')).toBeInTheDocument();
    expect(screen.getByText('2/2')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Skip' }));
    expect(call).toHaveBeenCalledWith('question.resolve', {
      thread_id: 'thr_1',
      question_id: 'qst_1',
      answers: [],
      cancelled: true,
    });
  });
});
