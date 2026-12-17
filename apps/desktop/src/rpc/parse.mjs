// @ts-check
/**
 * Pure (dependency-free) JSON-RPC / thread.event parsing & normalization.
 *
 * Intentionally plain ESM JavaScript (`.mjs`) so both the Electron/renderer
 * TypeScript code and `scripts/check-schema.mjs` import the exact same runtime
 * validation without a build step or npm dependencies.
 *
 * Pure module: never touches `fs`, `child_process`, network, or Electron.
 *
 * @see docs/PROTOCOL.md §3.3, §4, §5
 */

/** @typedef {-32700|-32600|-32601|-32602|-32603|-32001|-32002|-32003|-32004|-32005|-32006|-32007|-32008|-32009|-32010|-32011|-32012|-32013|-32014} RpcCode */

/** Error raised when an incoming JSON-RPC envelope or payload fails validation. */
export class ProtocolParseError extends Error {
  /**
   * @param {string} message
   * @param {unknown} [cause]
   */
  constructor(message, cause) {
    super(message);
    this.name = 'ProtocolParseError';
    /** @type {unknown} */
    this.cause = cause;
  }
}

const ITEM_KINDS = new Set([
  'assistant_message',
  'tool_call',
  'folded_segment',
  'telemetry',
  'plugin_ui',
  'widget',
  'approval_request',
  'error',
]);

const DECISIONS = new Set(['allow_once', 'allow_thread', 'allow_prefix', 'deny']);

const PRICING_SOURCES = new Set([
  'user_override',
  'gateway_live',
  'remote_cache',
  'bundled',
  'estimated_ratio',
]);

/**
 * @param {unknown} v
 * @returns {v is Record<string, unknown>}
 */
function isObject(v) {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * @param {unknown} v
 * @param {string} label
 * @returns {number}
 */
function reqNumber(v, label) {
  if (typeof v !== 'number' || !Number.isFinite(v)) {
    throw new ProtocolParseError(`${label} must be a finite number, got ${JSON.stringify(v)}`);
  }
  return v;
}

/**
 * @param {unknown} v
 * @param {string} label
 * @returns {string}
 */
function reqString(v, label) {
  if (typeof v !== 'string') {
    throw new ProtocolParseError(`${label} must be a string, got ${JSON.stringify(v)}`);
  }
  return v;
}

/**
 * Parse a raw JSON string or already-decoded value into a JSON-RPC 2.0 message,
 * classifying it as request | response | notification. Throws ProtocolParseError
 * on malformed input. Pure.
 *
 * @param {string|unknown} input
 * @returns {{kind:'request'|'response'|'notification', message:Record<string,unknown>}}
 */
export function parseJsonRpcMessage(input) {
  let msg = input;
  if (typeof input === 'string') {
    try {
      msg = JSON.parse(input);
    } catch (e) {
      throw new ProtocolParseError('malformed JSON', e);
    }
  }
  if (!isObject(msg)) {
    throw new ProtocolParseError('JSON-RPC message must be an object');
  }
  if (msg.jsonrpc !== '2.0') {
    throw new ProtocolParseError(`expected jsonrpc "2.0", got ${JSON.stringify(msg.jsonrpc)}`);
  }
  if (typeof msg.method === 'string') {
    return { kind: 'id' in msg ? 'request' : 'notification', message: msg };
  }
  if ('result' in msg || 'error' in msg) {
    return { kind: 'response', message: msg };
  }
  throw new ProtocolParseError('not a valid JSON-RPC 2.0 message (no method/result/error)');
}

/**
 * Validate & normalize the `params` of a `thread.event` notification.
 * Ensures monotonic-safe numeric `seq_id`, valid `event` name and object payload.
 *
 * @param {unknown} params
 * @returns {import('./protocol').ThreadEventParams}
 */
export function parseThreadEventParams(params) {
  if (!isObject(params)) {
    throw new ProtocolParseError('thread.event params must be an object');
  }
  const thread_id = reqString(params.thread_id, 'thread_id');
  const seq_id = reqNumber(params.seq_id, 'seq_id');
  if (!Number.isInteger(seq_id) || seq_id < 1) {
    throw new ProtocolParseError(`seq_id must be a positive integer, got ${seq_id}`);
  }
  const event = reqString(params.event, 'event');
  let timestamp = '';
  const rawTs = params.timestamp;
  if (typeof rawTs === 'string') {
    timestamp = rawTs;
  } else if (typeof rawTs === 'number' && Number.isFinite(rawTs) && rawTs > 0) {
    const ms = rawTs < 1e12 ? rawTs * 1000 : rawTs;
    const d = new Date(ms);
    if (!Number.isNaN(d.getTime())) {
      timestamp = d.toISOString();
    }
  }
  const replay = params.replay === true;
  const payload = params.payload;
  if (!isObject(payload)) {
    throw new ProtocolParseError('thread.event payload must be an object');
  }
  return {
    thread_id,
    seq_id,
    replay,
    timestamp,
    // @ts-expect-error event is validated as string; narrowed by caller contract
    event,
    payload,
  };
}

/**
 * Parse a full `thread.event` JSON-RPC notification (raw string or object) into
 * validated, typed `ThreadEventParams`. Pure.
 *
 * @param {string|unknown} input
 * @returns {import('./protocol').ThreadEventParams}
 */
export function parseThreadEventNotification(input) {
  // Fast path for pre-parsed IPC/object envelopes avoids allocating a wrapper object.
  if (typeof input !== 'string') {
    if (!isObject(input)) {
      throw new ProtocolParseError('JSON-RPC message must be an object');
    }
    if (input.jsonrpc !== '2.0') {
      throw new ProtocolParseError(`expected jsonrpc "2.0", got ${JSON.stringify(input.jsonrpc)}`);
    }
    if (typeof input.method !== 'string') {
      if ('result' in input || 'error' in input) {
        throw new ProtocolParseError('expected a notification, got a response');
      }
      throw new ProtocolParseError('not a valid JSON-RPC 2.0 message (no method/result/error)');
    }
    if (input.method !== 'thread.event') {
      throw new ProtocolParseError(`expected method "thread.event", got ${JSON.stringify(input.method)}`);
    }
    return parseThreadEventParams(input.params);
  }
  const { kind, message } = parseJsonRpcMessage(input);
  if (kind === 'response') {
    throw new ProtocolParseError('expected a notification, got a response');
  }
  if (message.method !== 'thread.event') {
    throw new ProtocolParseError(`expected method "thread.event", got ${JSON.stringify(message.method)}`);
  }
  return parseThreadEventParams(message.params);
}

/**
 * Parse a batch of `thread.event` JSON-RPC notifications into validated
 * `ThreadEventParams[]`. Pure.
 *
 * @param {readonly unknown[]} inputs
 * @returns {import('./protocol').ThreadEventParams[]}
 */
export function parseThreadEventBatch(inputs) {
  if (!Array.isArray(inputs)) {
    throw new ProtocolParseError('thread.event batch must be an array');
  }
  const out = new Array(inputs.length);
  for (let i = 0; i < inputs.length; i += 1) {
    out[i] = parseThreadEventNotification(inputs[i]);
  }
  return out;
}

/**
 * Extract a renderable Item snapshot from an item.completed / item.started
 * payload, validating the discriminant `kind`.
 *
 * @param {unknown} payload
 * @returns {import('./protocol').Item|null}
 */
export function extractItem(payload) {
  if (!isObject(payload)) {
    throw new ProtocolParseError('item payload must be an object');
  }
  const kind = payload.kind;
  if (typeof kind !== 'string' || !ITEM_KINDS.has(kind)) {
    throw new ProtocolParseError(`unknown item.kind: ${JSON.stringify(kind)}`);
  }
  const src = isObject(payload.item) ? payload.item : payload;
  if (!isObject(src)) return null;
  return /** @type {import('./protocol').Item} */ (src);
}

/**
 * Validate a `PendingApproval` object and return a normalized copy.
 *
 * @param {unknown} raw
 * @returns {import('./protocol').PendingApproval}
 */
export function parsePendingApproval(raw) {
  if (!isObject(raw)) {
    throw new ProtocolParseError('PendingApproval must be an object');
  }
  const decision = raw.decision;
  if (decision !== null && decision !== undefined && (typeof decision !== 'string' || !DECISIONS.has(decision))) {
    throw new ProtocolParseError(`invalid approval decision: ${JSON.stringify(decision)}`);
  }
  const status = raw.status;
  if (status !== 'pending' && status !== 'resolved') {
    throw new ProtocolParseError(`invalid approval status: ${JSON.stringify(status)}`);
  }
  return {
    approval_id: reqString(raw.approval_id, 'approval_id'),
    thread_id: reqString(raw.thread_id, 'thread_id'),
    turn_id: reqString(raw.turn_id, 'turn_id'),
    step: reqNumber(raw.step, 'step'),
    tool_name: reqString(raw.tool_name, 'tool_name'),
    reason: typeof raw.reason === 'string' ? raw.reason : '',
    command_preview: typeof raw.command_preview === 'string' ? raw.command_preview : '',
    suggested_prefix:
      typeof raw.suggested_prefix === 'string' && raw.suggested_prefix.trim()
        ? raw.suggested_prefix.trim()
        : null,
    affected_paths: Array.isArray(raw.affected_paths) ? raw.affected_paths.map(String) : [],
    llm_verdict: raw.llm_verdict === 'ask' || raw.llm_verdict === 'deny' ? raw.llm_verdict : null,
    llm_summary: typeof raw.llm_summary === 'string' && raw.llm_summary.trim() ? raw.llm_summary.trim() : null,
    llm_risk_reason:
      typeof raw.llm_risk_reason === 'string' && raw.llm_risk_reason.trim()
        ? raw.llm_risk_reason.trim()
        : null,
    llm_model: typeof raw.llm_model === 'string' && raw.llm_model.trim() ? raw.llm_model.trim() : null,
    status,
    created_at: typeof raw.created_at === 'string' ? raw.created_at : '',
    resolved_at: typeof raw.resolved_at === 'string' ? raw.resolved_at : null,
    resolved_by_client_id:
      typeof raw.resolved_by_client_id === 'string' ? raw.resolved_by_client_id : null,
    decision: /** @type {import('./protocol').ApprovalDecision|null} */ (
      decision === undefined ? null : decision
    ),
  };
}

/**
 * Null-safe USD formatter honoring the honest-telemetry invariant: when
 * `pricing_source === 'estimated_ratio'` (or the value is null) we MUST render
 * "n/a" rather than fabricating a dollar figure. (PROTOCOL.md §5.2, AGENTS #10)
 *
 * @param {number|null|undefined} usd
 * @param {string|undefined} pricingSource
 * @returns {string}
 */
export function formatUsd(usd, pricingSource) {
  if (pricingSource === 'estimated_ratio') return 'n/a';
  if (usd === null || usd === undefined || typeof usd !== 'number' || !Number.isFinite(usd)) {
    return 'n/a';
  }
  return `$${usd.toFixed(4)}`;
}

/**
 * Validate a Telemetry payload defensively; enforces the null-USD invariant for
 * estimated_ratio pricing and returns a normalized copy. Pure.
 *
 * @param {unknown} raw
 * @returns {import('./protocol').Telemetry}
 */
export function parseTelemetry(raw) {
  if (!isObject(raw)) {
    throw new ProtocolParseError('telemetry must be an object');
  }
  const costRaw = isObject(raw.cost) ? raw.cost : {};
  const pricing_source = String(costRaw.pricing_source ?? 'estimated_ratio');
  if (!PRICING_SOURCES.has(pricing_source)) {
    throw new ProtocolParseError(`invalid pricing_source: ${pricing_source}`);
  }
  const estimated = pricing_source === 'estimated_ratio';
  /** @param {unknown} v @returns {number|null} */
  const usd = (v) => (estimated ? null : typeof v === 'number' ? v : null);
  const cliffRaw = isObject(costRaw.long_context_cliff) ? costRaw.long_context_cliff : null;
  const ttlRaw = isObject(raw.cache_ttl) ? raw.cache_ttl : {};
  const compactRaw = isObject(raw.compaction_totals) ? raw.compaction_totals : {};

  return {
    source: /** @type {any} */ (raw.source ?? 'main'),
    model: String(raw.model ?? ''),
    profile: /** @type {any} */ (raw.profile ?? 'frontier-cloud'),
    prompt_tokens: Number(raw.prompt_tokens ?? 0),
    cached_tokens: Number(raw.cached_tokens ?? 0),
    uncached_tokens: Number(raw.uncached_tokens ?? 0),
    cache_write_tokens: Number(raw.cache_write_tokens ?? 0),
    output_tokens: Number(raw.output_tokens ?? 0),
    output_tps:
      typeof raw.output_tps === 'number' && Number.isFinite(raw.output_tps) && raw.output_tps > 0
        ? raw.output_tps
        : null,
    generation_ms:
      typeof raw.generation_ms === 'number' &&
      Number.isFinite(raw.generation_ms) &&
      raw.generation_ms > 0
        ? Math.round(raw.generation_ms)
        : null,
    ttft_ms:
      typeof raw.ttft_ms === 'number' && Number.isFinite(raw.ttft_ms) && raw.ttft_ms >= 0
        ? Math.round(raw.ttft_ms)
        : null,
    kv_hit_rate: Number(raw.kv_hit_rate ?? 0),
    horizon_step: Number(raw.horizon_step ?? 0),
    est_active_tokens: Number(raw.est_active_tokens ?? 0),
    context_budget: Number(raw.context_budget ?? 0),
    cost: {
      pricing_source: /** @type {any} */ (pricing_source),
      billing_mode: /** @type {any} */ (costRaw.billing_mode ?? 'pay_as_you_go'),
      turn_cost_usd: usd(costRaw.turn_cost_usd),
      session_cost_usd: usd(costRaw.session_cost_usd),
      cache_saved_usd: usd(costRaw.cache_saved_usd),
      long_context_cliff: cliffRaw
        ? {
            threshold: Number(cliffRaw.threshold ?? 0),
            multiplier: Number(cliffRaw.multiplier ?? 1),
            tokens_to_cliff: Number(cliffRaw.tokens_to_cliff ?? 0),
          }
        : null,
    },
    cache_ttl: {
      cache_ttl_s: Number(ttlRaw.cache_ttl_s ?? 0),
      seconds_remaining: Number(ttlRaw.seconds_remaining ?? 0),
      ttl_expired: ttlRaw.ttl_expired === true,
    },
    compaction_totals: {
      compaction_calls: Number(compactRaw.compaction_calls ?? 0),
      prompt_tokens: Number(compactRaw.prompt_tokens ?? 0),
      cached_tokens: Number(compactRaw.cached_tokens ?? 0),
      completion_tokens: Number(compactRaw.completion_tokens ?? 0),
    },
  };
}
