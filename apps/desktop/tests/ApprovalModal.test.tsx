import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { PendingApproval } from '../src/rpc/protocol';
import { ApprovalModal } from '../src/renderer/components/ApprovalModal';
import { createMockClient, renderWithI18n } from './testUtils';

const SAMPLE_APPROVAL: PendingApproval = {
  approval_id: 'apr_1',
  thread_id: 'thr_1',
  turn_id: 'turn_1',
  step: 2,
  tool_name: 'shell',
  reason: 'destructive filesystem command',
  command_preview: 'rm -rf ./dist',
  suggested_prefix: 'rm -rf',
  affected_paths: ['dist/'],
  llm_verdict: 'deny',
  llm_summary: 'Deletes build output directory dist.',
  llm_risk_reason: 'Recursive force-deletion cannot be undone.',
  llm_model: 'claude-haiku',
  status: 'pending',
  decision: null,
  created_at: '2026-12-17T12:00:00Z',
  resolved_at: null,
  resolved_by_client_id: null,
};

describe('ApprovalModal', () => {
  it('renders command preview + AI risk explanation and resolves decisions via RPC', async () => {
    const user = userEvent.setup();
    const { call, client } = createMockClient(() => ({ accepted: true, already_resolved: false }));

    renderWithI18n(
      <ApprovalModal
        approvals={[SAMPLE_APPROVAL]}
        client={client}
        threadId="thr_1"
        clientId="desktop-1"
      />,
    );

    expect(screen.getByText('rm -rf ./dist')).toBeInTheDocument();
    expect(screen.getByText('Deletes build output directory dist.')).toBeInTheDocument();
    expect(screen.getByText('Recursive force-deletion cannot be undone.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Allow once' }));
    expect(call).toHaveBeenCalledWith('approval.resolve', {
      thread_id: 'thr_1',
      approval_id: 'apr_1',
      decision: 'allow_once',
      prefix: undefined,
      client_id: 'desktop-1',
    });

    await user.click(screen.getByRole('button', { name: 'Allow for thread' }));
    expect(call).toHaveBeenCalledWith('approval.resolve', {
      thread_id: 'thr_1',
      approval_id: 'apr_1',
      decision: 'allow_thread',
      prefix: undefined,
      client_id: 'desktop-1',
    });

    await user.click(screen.getByRole('button', { name: 'Deny' }));
    expect(call).toHaveBeenCalledWith('approval.resolve', {
      thread_id: 'thr_1',
      approval_id: 'apr_1',
      decision: 'deny',
      prefix: undefined,
      client_id: 'desktop-1',
    });
  });
});
