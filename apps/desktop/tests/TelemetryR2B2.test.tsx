import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { Telemetry } from '../src/rpc/protocol';
import { TelemetryDrawer } from '../src/renderer/components/TelemetryDrawer';
import { TelemetryDetailsSection } from '../src/renderer/components/panes/TelemetryDetailsSection';
import { renderWithI18n } from './testUtils';

function makeTelemetry(overrides: Partial<Telemetry> = {}): Telemetry {
  return {
    source: 'main',
    model: 'claude-sonnet-4-5',
    profile: 'frontier-cloud',
    prompt_tokens: 100_000,
    cached_tokens: 90_000,
    uncached_tokens: 10_000,
    cache_write_tokens: 0,
    output_tokens: 10_000,
    kv_hit_rate: 0.9,
    horizon_step: 2,
    est_active_tokens: 100_000,
    context_budget: 200_000,
    cost: {
      pricing_source: 'bundled',
      billing_mode: 'pay_as_you_go',
      turn_cost_usd: 0.057,
      session_cost_usd: 0.12,
      cache_saved_usd: 0.243,
      long_context_cliff: null,
    },
    cache_ttl: {
      cache_ttl_s: 300,
      seconds_remaining: 250,
      ttl_expired: false,
    },
    compaction_totals: {
      compaction_calls: 0,
      prompt_tokens: 0,
      cached_tokens: 0,
      completion_tokens: 0,
    },
    ...overrides,
  };
}

describe('TelemetryDrawer & TelemetryDetailsSection (R2-Batch 2)', () => {
  it('suppresses PAYG USD cost section for subscription and self_hosted billing modes', () => {
    const subTel = makeTelemetry({
      cost: {
        pricing_source: 'bundled',
        billing_mode: 'subscription',
        turn_cost_usd: 0.05,
        session_cost_usd: 0.1,
        cache_saved_usd: 0.2,
        long_context_cliff: null,
      },
    });
    const view1 = renderWithI18n(<TelemetryDrawer open telemetry={subTel} />);
    expect(screen.queryByText('$0.0500')).not.toBeInTheDocument();
    expect(screen.queryByText('bundled')).not.toBeInTheDocument();
    view1.unmount();

    const selfHostedTel = makeTelemetry({
      cost: {
        pricing_source: 'bundled',
        billing_mode: 'self_hosted',
        turn_cost_usd: 0.05,
        session_cost_usd: 0.1,
        cache_saved_usd: 0.2,
        long_context_cliff: null,
      },
    });
    const view2 = renderWithI18n(<TelemetryDrawer open telemetry={selfHostedTel} />);
    expect(screen.queryByText('$0.0500')).not.toBeInTheDocument();
    view2.unmount();

    const paygTel = makeTelemetry();
    renderWithI18n(<TelemetryDrawer open telemetry={paygTel} />);
    expect(screen.getByText('$0.0570')).toBeInTheDocument();
    expect(screen.getByText('bundled')).toBeInTheDocument();
  });

  it('does not double-count cached_tokens in TelemetryDetailsSection stacked bar', () => {
    const tel = makeTelemetry({
      prompt_tokens: 100_000,
      cached_tokens: 90_000,
      output_tokens: 10_000,
    });
    const { container } = renderWithI18n(<TelemetryDetailsSection telemetry={tel} />);
    const uncachedBar = container.querySelector('.h-1 > .bg-on-surface\\/75') as HTMLElement | null;
    const cachedBar = container.querySelector('.h-1 > .bg-diff-add') as HTMLElement | null;
    const outputBar = container.querySelector('.h-1 > .bg-tertiary') as HTMLElement | null;

    expect(uncachedBar?.style.width).toBe('9.1%');
    expect(cachedBar?.style.width).toBe('81.8%');
    expect(outputBar?.style.width).toBe('9.1%');
  });
});
