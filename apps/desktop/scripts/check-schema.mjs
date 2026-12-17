#!/usr/bin/env node
/**
 * Protocol schema-handling verification (dependency-free).
 *
 * Imports the SAME plain-ESM parser the renderer uses
 * (`src/rpc/parse.mjs`) directly with `node` — no TypeScript build, no npm
 * install required — and drives representative `thread.event` notifications
 * from docs/PROTOCOL.md through it to prove our schema handling is correct.
 *
 * Asserts:
 *   1. a sample item.delta thread.event parses with correct seq_id/event/payload
 *   2. seq_id monotonic validation rejects seq_id < 1 and non-integers
 *   3. FoldedSegmentItem (item.completed) extracts with its segment schema
 *   4. TelemetryItem parses and honors the null-USD invariant when
 *      pricing_source === 'estimated_ratio' (and keeps USD when remote_cache)
 *   5. PendingApproval parses; invalid decisions are rejected
 *   6. formatUsd shows "n/a" for null / estimated_ratio
 *   7. malformed JSON-RPC is rejected with ProtocolParseError
 *
 * Exit 0 => all schema checks pass. Exit 1 => fails loudly.
 */

import assert from 'node:assert/strict';
import {
  parseThreadEventNotification,
  parseThreadEventParams,
  parsePendingApproval,
  parseTelemetry,
  extractItem,
  formatUsd,
  ProtocolParseError,
} from '../src/rpc/parse.mjs';

let passed = 0;
function check(name, fn) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e instanceof Error ? e.message : e}`);
    process.exitCode = 1;
  }
}

console.log('=== Tobi Desktop protocol schema-parse check ===\n');

// ---------------------------------------------------------------------------
// 1. item.delta thread.event (PROTOCOL.md §3.3 example)
// ---------------------------------------------------------------------------
const deltaEvent = JSON.stringify({
  jsonrpc: '2.0',
  method: 'thread.event',
  params: {
    thread_id: 'thr_01JABC',
    seq_id: 143,
    replay: false,
    timestamp: '2026-12-10T17:30:00Z',
    event: 'item.delta',
    payload: {
      turn_id: 'turn_04',
      item_id: 'itm_29',
      kind: 'assistant_message',
      delta: { text: 'Updating the context cost model...' },
    },
  },
});

check('item.delta notification parses (seq 143, event item.delta)', () => {
  const p = parseThreadEventNotification(deltaEvent);
  assert.equal(p.thread_id, 'thr_01JABC');
  assert.equal(p.seq_id, 143);
  assert.equal(p.event, 'item.delta');
  assert.equal(p.replay, false);
  assert.equal(p.payload.turn_id, 'turn_04');
  assert.equal(p.payload.delta.text, 'Updating the context cost model...');
});

// ---------------------------------------------------------------------------
// 2. seq_id validation
// ---------------------------------------------------------------------------
check('seq_id=0 rejected (must be positive integer)', () => {
  assert.throws(
    () => parseThreadEventParams({ thread_id: 't', seq_id: 0, event: 'x', payload: {} }),
    ProtocolParseError,
  );
});

check('non-integer seq_id rejected', () => {
  assert.throws(
    () => parseThreadEventParams({ thread_id: 't', seq_id: 1.5, event: 'x', payload: {} }),
    ProtocolParseError,
  );
});

// ---------------------------------------------------------------------------
// 3. FoldedSegmentItem (PROTOCOL.md §5.1)
// ---------------------------------------------------------------------------
const foldedEvent = {
  jsonrpc: '2.0',
  method: 'thread.event',
  params: {
    thread_id: 'thr_01J',
    seq_id: 12,
    replay: true,
    timestamp: '2026-12-10T17:30:00Z',
    event: 'item.completed',
    payload: {
      turn_id: 'turn_07',
      item_id: 'itm_fold_03',
      kind: 'folded_segment',
      item: {
        item_id: 'itm_fold_03',
        turn_id: 'turn_07',
        kind: 'folded_segment',
        status: 'completed',
        segment: {
          segment_id: 'seg_02',
          goal: 'Diagnose failing Windows Job Object cleanup test',
          status: 'done',
          folded: true,
          summary: 'Identified missing JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE; verified fix passes pytest.',
          start_step: 5,
          end_step: 11,
          archived_steps: [5, 6, 7, 8, 9, 10, 11],
          pinned: false,
          raw_tokens: 14820,
          summary_tokens: 215,
        },
      },
    },
  },
};

check('folded_segment item.completed extracts segment + archived_steps', () => {
  const p = parseThreadEventNotification(foldedEvent);
  const item = extractItem(p.payload);
  assert.ok(item, 'item extracted');
  assert.equal(item.kind, 'folded_segment');
  // @ts-ignore test narrowing
  assert.equal(item.segment.segment_id, 'seg_02');
  // @ts-ignore
  assert.deepEqual(item.segment.archived_steps, [5, 6, 7, 8, 9, 10, 11]);
  // @ts-ignore
  assert.equal(item.segment.folded, true);
});

// ---------------------------------------------------------------------------
// 4. TelemetryItem null-USD invariant (PROTOCOL.md §5.2, AGENTS.md #10)
// ---------------------------------------------------------------------------
function telemetryPayload(pricingSource, usdValue) {
  return {
    source: 'main',
    model: 'claude-sonnet-4-5',
    profile: 'frontier-cloud',
    prompt_tokens: 42100,
    cached_tokens: 36800,
    uncached_tokens: 5300,
    cache_write_tokens: 0,
    output_tokens: 640,
    kv_hit_rate: 0.874,
    horizon_step: 11,
    est_active_tokens: 42100,
    context_budget: 200000,
    cost: {
      pricing_source: pricingSource,
      billing_mode: 'pay_as_you_go',
      turn_cost_usd: usdValue,
      session_cost_usd: usdValue,
      cache_saved_usd: usdValue,
      long_context_cliff: { threshold: 200000, multiplier: 2.0, tokens_to_cliff: 157900 },
    },
    cache_ttl: { cache_ttl_s: 300.0, seconds_remaining: 241.5, ttl_expired: false },
    compaction_totals: {
      compaction_calls: 2,
      prompt_tokens: 18400,
      cached_tokens: 17100,
      completion_tokens: 690,
    },
  };
}

check('telemetry with remote_cache keeps USD values', () => {
  const t = parseTelemetry(telemetryPayload('remote_cache', 0.0365));
  assert.equal(t.cost.pricing_source, 'remote_cache');
  assert.equal(t.cost.turn_cost_usd, 0.0365);
  assert.equal(t.cost.cache_saved_usd, 0.0365);
  assert.equal(t.cost.long_context_cliff.threshold, 200000);
});

check('telemetry with estimated_ratio NULLS all USD fields (honest policy)', () => {
  const t = parseTelemetry(telemetryPayload('estimated_ratio', 0.9999));
  assert.equal(t.cost.pricing_source, 'estimated_ratio');
  assert.equal(t.cost.turn_cost_usd, null);
  assert.equal(t.cost.session_cost_usd, null);
  assert.equal(t.cost.cache_saved_usd, null);
  assert.equal(t.output_tps, null);
  assert.equal(t.generation_ms, null);
  assert.equal(t.ttft_ms, null);
});

check('telemetry preserves output_tps, generation_ms, and ttft_ms when present', () => {
  const t = parseTelemetry({
    ...telemetryPayload('remote_cache', 0.0365),
    output_tps: 84.6,
    generation_ms: 1420,
    ttft_ms: 210,
  });
  assert.equal(t.output_tps, 84.6);
  assert.equal(t.generation_ms, 1420);
  assert.equal(t.ttft_ms, 210);
});

// ---------------------------------------------------------------------------
// 5. PendingApproval (PROTOCOL.md §4.1)
// ---------------------------------------------------------------------------
const rawApproval = {
  approval_id: 'apr_01J',
  thread_id: 'thr_01J',
  turn_id: 'turn_04',
  step: 18,
  tool_name: 'shell',
  reason: 'Command writes outside workspace or invokes network',
  command_preview: 'pip install httpx',
  affected_paths: [],
  status: 'pending',
  created_at: '2026-12-10T17:31:00Z',
  resolved_at: null,
  resolved_by_client_id: null,
  decision: null,
};

check('PendingApproval parses (status pending, decision null)', () => {
  const a = parsePendingApproval(rawApproval);
  assert.equal(a.approval_id, 'apr_01J');
  assert.equal(a.status, 'pending');
  assert.equal(a.decision, null);
  assert.equal(a.tool_name, 'shell');
});

check('PendingApproval rejects invalid decision', () => {
  assert.throws(
    () => parsePendingApproval({ ...rawApproval, decision: 'maybe' }),
    ProtocolParseError,
  );
});

check('PendingApproval rejects invalid status', () => {
  assert.throws(
    () => parsePendingApproval({ ...rawApproval, status: 'weird' }),
    ProtocolParseError,
  );
});

// ---------------------------------------------------------------------------
// 6. formatUsd null-safety
// ---------------------------------------------------------------------------
check('formatUsd: null -> "n/a"', () => assert.equal(formatUsd(null, 'remote_cache'), 'n/a'));
check('formatUsd: estimated_ratio -> "n/a"', () =>
  assert.equal(formatUsd(0.5, 'estimated_ratio'), 'n/a'));
check('formatUsd: numeric -> $0.0365', () =>
  assert.equal(formatUsd(0.0365, 'gateway_live'), '$0.0365'));

// ---------------------------------------------------------------------------
// 7. Malformed JSON-RPC rejected
// ---------------------------------------------------------------------------
check('malformed JSON rejected', () => {
  assert.throws(() => parseThreadEventNotification('{not json'), ProtocolParseError);
});
check('wrong jsonrpc version rejected', () => {
  assert.throws(
    () => parseThreadEventNotification({ jsonrpc: '1.0', method: 'thread.event', params: {} }),
    ProtocolParseError,
  );
});
check('non thread.event method rejected', () => {
  assert.throws(
    () =>
      parseThreadEventNotification({
        jsonrpc: '2.0',
        method: 'other.event',
        params: { thread_id: 't', seq_id: 1, event: 'x', payload: {} },
      }),
    ProtocolParseError,
  );
});

// ---------------------------------------------------------------------------
// 8. PluginUiItem & plugin.ui.updated (PLUGINS.md §6, PROTOCOL.md §3.1)
// ---------------------------------------------------------------------------
check('plugin_ui item.completed extracts PluginUiItem with tree', () => {
  const evt = {
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: 'thr_01J',
      seq_id: 42,
      replay: false,
      timestamp: '2026-12-13T10:00:00Z',
      event: 'item.completed',
      payload: {
        turn_id: 'turn_01',
        item_id: 'itm_pui_1',
        kind: 'plugin_ui',
        item: {
          item_id: 'itm_pui_1',
          turn_id: 'turn_01',
          kind: 'plugin_ui',
          status: 'completed',
          plugin_id: 'acme/cloud-devbox',
          view_id: 'devbox-status',
          layer: 'declarative',
          title: 'DevBox Status',
          tree: {
            schema_version: '1',
            root: {
              type: 'card',
              props: { title: 'DevBox' },
              children: [{ type: 'badge', props: { label: 'ready', tone: 'add' } }],
            },
          },
        },
      },
    },
  };
  const p = parseThreadEventNotification(evt);
  const item = extractItem(p.payload);
  assert.ok(item);
  assert.equal(item.kind, 'plugin_ui');
  // @ts-ignore test narrowing
  assert.equal(item.plugin_id, 'acme/cloud-devbox');
  // @ts-ignore
  assert.equal(item.tree.schema_version, '1');
});

check('plugin.ui.updated thread.event parses cleanly', () => {
  const p = parseThreadEventNotification({
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: 'thr_01J',
      seq_id: 43,
      replay: false,
      timestamp: '2026-12-13T10:01:00Z',
      event: 'plugin.ui.updated',
      payload: {
        plugin_id: 'acme/cloud-devbox',
        view_id: 'devbox-status',
        tree: {
          schema_version: '1',
          handled: false,
          root: { type: 'text', props: { text: 'Updated' } },
        },
      },
    },
  });
  assert.equal(p.event, 'plugin.ui.updated');
  assert.equal(p.payload.plugin_id, 'acme/cloud-devbox');
  // @ts-ignore
  assert.equal(p.payload.tree.handled, false);
});

check('thread.reloaded thread.event parses cleanly', () => {
  const p = parseThreadEventNotification({
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: 'thr_new_02',
      seq_id: 1,
      replay: false,
      timestamp: '2026-12-13T14:45:00Z',
      event: 'thread.reloaded',
      payload: {
        thread_id: 'thr_new_02',
        parent_thread_id: 'thr_old_01',
        toolset_changed: true,
        static_prefix_changed: false,
        ttl_expired: true,
        kv_penalty_free: true,
      },
    },
  });
  assert.equal(p.event, 'thread.reloaded');
  assert.equal(p.payload.parent_thread_id, 'thr_old_01');
  assert.equal(p.payload.kv_penalty_free, true);
});

check('replay event numeric Unix epoch timestamp normalizes to ISO-8601 string', () => {
  const sec = 1797254012.5;
  const p = parseThreadEventParams({
    thread_id: 'thr_replay',
    seq_id: 4,
    replay: true,
    timestamp: sec,
    event: 'turn.started',
    payload: { turn_id: 't4', prompt: 'hello' },
  });
  assert.equal(p.timestamp, new Date(sec * 1000).toISOString());

  const iso = '2026-12-14T13:31:00.000Z';
  const pStr = parseThreadEventParams({
    thread_id: 'thr_live',
    seq_id: 5,
    replay: false,
    timestamp: iso,
    event: 'turn.started',
    payload: { turn_id: 't5', prompt: 'world' },
  });
  assert.equal(pStr.timestamp, iso);
});

check('widget item.completed parses with WidgetPayload', () => {
  const widgetEv = {
    jsonrpc: '2.0',
    method: 'thread.event',
    params: {
      thread_id: 'thr_w1',
      seq_id: 9,
      replay: false,
      timestamp: '2026-12-17T12:00:00Z',
      event: 'item.completed',
      payload: {
        turn_id: 'turn_w1',
        item_id: 'itm_wgt_01',
        kind: 'widget',
        status: 'completed',
        widget: {
          widget_id: 'wgt_01',
          title: 'KV Cache Simulator',
          html: '<div>Interactive Widget</div>',
          summary: 'Simulates KV cache hits',
          height: 360,
        },
      },
    },
  };
  const p = parseThreadEventNotification(widgetEv);
  const item = extractItem(p.payload);
  assert.equal(item.kind, 'widget');
  assert.equal(item.widget.widget_id, 'wgt_01');
  assert.equal(item.widget.title, 'KV Cache Simulator');
});

console.log('');
if (process.exitCode === 1) {
  console.error('✗ SCHEMA CHECK FAILED');
} else {
  console.log(`✓ PASS: ${passed} schema checks passed (thread.event, folded_segment,`);
  console.log('        telemetry null-USD, PendingApproval, formatUsd, malformed rejection).');
}
