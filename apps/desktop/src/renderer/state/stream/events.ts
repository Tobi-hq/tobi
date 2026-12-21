/**
 * Non-delta lifecycle event reducer and in-flight item settlement helpers.
 *
 * Extracted from `reducer.ts` to keep stream event handling under 400 lines.
 */
import type {
  ErrorItem,
  Item,
  PendingPlanApproval,
  PlanStepItem,
  PluginUiTree,
  ThreadEventParams,
  TurnAttachment,
} from '../../../rpc/protocol';
import { parsePendingApproval } from '../../../rpc/parse.mjs';
import { rowForItem, toItem, upsertTurn } from './normalize';
import type { StreamState } from './types';

export interface MutableContext {
  state: StreamState;
  rowsCloned: boolean;
  indexCloned: boolean;
  approvalsCloned: boolean;
}

export function ensureRows(ctx: MutableContext): void {
  if (!ctx.rowsCloned) {
    ctx.state.rows = ctx.state.rows.slice();
    ctx.rowsCloned = true;
  }
}

export function ensureIndex(ctx: MutableContext): void {
  if (!ctx.indexCloned) {
    ctx.state.index = { ...ctx.state.index };
    ctx.indexCloned = true;
  }
}

export function ensureApprovals(ctx: MutableContext): void {
  if (!ctx.approvalsCloned) {
    ctx.state.pendingApprovals = { ...ctx.state.pendingApprovals };
    ctx.approvalsCloned = true;
  }
}

export function upsertItem(ctx: MutableContext, item: Item): void {
  const row = rowForItem(item);
  if (!row) return;
  ensureRows(ctx);
  const existing = ctx.state.index[item.item_id];
  if (existing !== undefined) {
    ctx.state.rows[existing] = row;
  } else {
    ensureIndex(ctx);
    ctx.state.index[item.item_id] = ctx.state.rows.length;
    ctx.state.rows.push(row);
  }
}

function settleInFlightItems(
  ctx: MutableContext,
  turnId: string,
  outcome: 'completed' | 'cancelled' | 'failed',
): void {
  const { state } = ctx;
  let mutatedRows = false;
  const nextRows = state.rows.map((r) => {
    if (
      r.type === 'tool_call' &&
      r.item.status !== 'completed' &&
      r.item.status !== 'cancelled' &&
      r.item.status !== 'failed'
    ) {
      if (!turnId || !r.item.turn_id || r.item.turn_id === turnId) {
        mutatedRows = true;
        return {
          ...r,
          item: {
            ...r.item,
            status: outcome,
            ok: outcome === 'completed' ? r.item.ok : (r.item.ok ?? false),
            stderr:
              outcome === 'completed'
                ? r.item.stderr
                : (r.item.stderr ?? (outcome === 'cancelled' ? 'Cancelled.' : 'Failed.')),
          },
        };
      }
    } else if (r.type === 'assistant' && r.item.status !== 'completed') {
      if (!turnId || !r.item.turn_id || r.item.turn_id === turnId) {
        mutatedRows = true;
        return { ...r, item: { ...r.item, status: 'completed' as const } };
      }
    }
    return r;
  });
  if (mutatedRows) {
    state.rows = nextRows;
    ctx.rowsCloned = true;
  }

  if (outcome === 'cancelled') {
    state.planSteps = [];
    state.planGoal = '';
  } else if (outcome === 'failed') {
    state.planSteps = state.planSteps.map((s) =>
      s.status === 'in_progress' ? { ...s, status: 'abandoned' } : s,
    );
  } else if (outcome === 'completed' && !state.pendingPlanApproval) {
    state.planSteps = state.planSteps.map((s) =>
      s.status === 'in_progress' ? { ...s, status: 'pending' } : s,
    );
  }

  if (outcome === 'cancelled' || outcome === 'failed') {
    for (const [aid, ap] of Object.entries(state.pendingApprovals)) {
      const apTurnId = (ap as unknown as { turn_id?: string }).turn_id;
      if (!turnId || !apTurnId || apTurnId === turnId) {
        ensureApprovals(ctx);
        delete state.pendingApprovals[aid];
      }
    }
    if (
      state.pendingPlanApproval &&
      (!turnId || !state.pendingPlanApproval.turn_id || state.pendingPlanApproval.turn_id === turnId)
    ) {
      state.pendingPlanApproval = null;
    }
    if (
      state.pendingQuestion &&
      (!turnId || !state.pendingQuestion.turn_id || state.pendingQuestion.turn_id === turnId)
    ) {
      state.pendingQuestion = null;
    }
    if (
      state.pendingSecretPrompt &&
      (!turnId || !state.pendingSecretPrompt.turn_id || state.pendingSecretPrompt.turn_id === turnId)
    ) {
      state.pendingSecretPrompt = null;
    }
  }
}

/** Apply a non-delta lifecycle event (`item.*`, `turn.*`, `approval.*`, `plan.*`, etc.). */
export function applyNonDeltaEvent(ctx: MutableContext, evt: ThreadEventParams): void {
  const { state } = ctx;
  const p = evt.payload as Record<string, unknown>;

  switch (evt.event) {
    case 'item.started': {
      const item = toItem({ ...p, status: 'started' });
      const turnId = String(p.turn_id ?? '');
      state.activeTurn = { turn_id: turnId, status: 'running' };
      if (item) upsertItem(ctx, item);
      break;
    }
    case 'item.completed': {
      const rawItem = (p.item as Record<string, unknown> | undefined) ?? p;
      const rawStatus = rawItem.status ?? p.status;
      const resolvedStatus =
        rawStatus === 'cancelled' || rawStatus === 'failed' ? rawStatus : 'completed';
      const item = toItem({ ...p, status: resolvedStatus });
      if (item) upsertItem(ctx, item);
      break;
    }
    case 'approval.requested': {
      const raw = (p.approval as Record<string, unknown> | undefined) ?? p;
      try {
        const approval = parsePendingApproval(raw);
        ensureApprovals(ctx);
        if (approval.status === 'pending') {
          state.pendingApprovals[approval.approval_id] = approval;
          ensureRows(ctx);
          state.rows.push({ type: 'approval', approval });
        } else {
          delete state.pendingApprovals[approval.approval_id];
        }
      } catch {
        /* ignore malformed approval */
      }
      break;
    }
    case 'approval.resolved': {
      const nested =
        typeof p.approval === 'object' && p.approval !== null
          ? (p.approval as Record<string, unknown>)
          : undefined;
      const id = String(p.approval_id ?? nested?.approval_id ?? '');
      if (id && id in state.pendingApprovals) {
        ensureApprovals(ctx);
        delete state.pendingApprovals[id];
      }
      break;
    }
    case 'turn.started': {
      const turnId = String(p.turn_id ?? '');
      state.activeTurn = { turn_id: turnId, status: 'running' };
      if (
        state.planSteps.length > 0 &&
        !state.pendingPlanApproval &&
        state.planSteps.every((s) => s.status === 'done' || s.status === 'abandoned')
      ) {
        state.planSteps = [];
        state.planGoal = '';
      }
      state.turns = upsertTurn(state.turns, {
        turn_id: turnId,
        thread_id: evt.thread_id,
        status: 'running',
        checkpoint_ref: typeof p.checkpoint_ref === 'string' ? p.checkpoint_ref : null,
      });
      const prompt = typeof p.prompt === 'string' ? p.prompt.trim() : '';
      const rawAtts = Array.isArray(p.attachments)
        ? (p.attachments as unknown[]).filter(
            (item): item is TurnAttachment =>
              typeof item === 'object' &&
              item !== null &&
              typeof (item as Record<string, unknown>).kind === 'string' &&
              typeof (item as Record<string, unknown>).ref === 'string',
          )
        : undefined;
      const attachments = rawAtts && rawAtts.length > 0 ? rawAtts : undefined;
      const timestamp = typeof evt.timestamp === 'string' && evt.timestamp ? evt.timestamp : undefined;
      const parsedStart = timestamp ? Date.parse(timestamp) : NaN;
      const startedAtMs = Number.isFinite(parsedStart) ? parsedStart : Date.now();
      const step = typeof p.step === 'number' && Number.isFinite(p.step) ? p.step : undefined;
      const explicitSource = typeof p.source === 'string' && p.source ? p.source : undefined;
      const source =
        explicitSource ??
        (/^\[(Subagent (?:Completed|Failed)|Subagents Finished)\]\s/.test(prompt)
          ? 'subagent_wakeup'
          : undefined);
      if (prompt || attachments) {
        ensureRows(ctx);
        const optIdx =
          source === 'subagent_wakeup'
            ? -1
            : state.rows.findIndex((r) => r.type === 'prompt' && r.optimistic === true);
        if (optIdx >= 0) {
          const existing = state.rows[optIdx];
          state.rows[optIdx] = {
            type: 'prompt',
            text: prompt,
            turnId,
            optimistic: false,
            clientKey: existing.type === 'prompt' ? existing.clientKey : undefined,
            flightId: existing.type === 'prompt' ? existing.flightId : undefined,
            attachments: attachments ?? (existing.type === 'prompt' ? existing.attachments : undefined),
            timestamp,
            startedAtMs:
              existing.type === 'prompt' && typeof existing.startedAtMs === 'number'
                ? existing.startedAtMs
                : startedAtMs,
            step,
            source,
          };
        } else {
          state.rows.push({
            type: 'prompt',
            text: prompt,
            turnId,
            attachments,
            timestamp,
            startedAtMs,
            step,
            source,
          });
        }
      }
      break;
    }
    case 'turn.completed':
    case 'turn.cancelled':
    case 'turn.failed': {
      const outcome =
        evt.event === 'turn.completed'
          ? 'completed'
          : evt.event === 'turn.cancelled'
            ? 'cancelled'
            : 'failed';
      const turnId = String(p.turn_id ?? '');
      const reason = typeof p.reason === 'string' ? p.reason : '';
      const rawDur =
        typeof p.duration_ms === 'number' && Number.isFinite(p.duration_ms) && p.duration_ms > 0
          ? Math.round(p.duration_ms)
          : undefined;
      const endTsMs =
        typeof evt.timestamp === 'string' && evt.timestamp ? Date.parse(evt.timestamp) : NaN;
      if (turnId) {
        for (let i = state.rows.length - 1; i >= 0; i -= 1) {
          const r = state.rows[i];
          if (r.type === 'prompt' && r.turnId === turnId) {
            const fallbackDur =
              rawDur === undefined &&
              typeof r.startedAtMs === 'number' &&
              Number.isFinite(endTsMs) &&
              endTsMs > r.startedAtMs
                ? Math.round(endTsMs - r.startedAtMs)
                : undefined;
            const resolvedDur = rawDur ?? fallbackDur;
            if (resolvedDur !== undefined && resolvedDur > 0) {
              ensureRows(ctx);
              state.rows[i] = { ...r, durationMs: resolvedDur };
            }
            break;
          }
        }
      }
      state.activeTurn = { turn_id: turnId, status: outcome };
      state.turns = upsertTurn(state.turns, {
        turn_id: turnId,
        thread_id: evt.thread_id,
        status: outcome,
      });
      settleInFlightItems(ctx, turnId, outcome);
      if (outcome !== 'completed') {
        ensureRows(ctx);
        const interruptedByRestart = outcome === 'cancelled' && reason === 'server_restarted';
        state.rows.push({
          type: 'notice',
          text: interruptedByRestart
            ? 'Turn interrupted because the backend server restarted.'
            : outcome === 'cancelled'
              ? 'Turn cancelled.'
              : 'Turn failed.',
          noticeKey: interruptedByRestart
            ? 'stream.turnInterruptedRestart'
            : outcome === 'cancelled'
              ? 'stream.turnCancelled'
              : 'stream.turnFailed',
          level: 'warn',
        });
      }
      break;
    }
    case 'error': {
      const turnId = String(p.turn_id ?? '');
      const rawErr = (p.error as Record<string, unknown> | undefined) ?? {};
      const item: ErrorItem = {
        item_id: String(p.item_id ?? `err-${evt.seq_id}`),
        turn_id: turnId,
        kind: 'error',
        status: 'completed',
        error: {
          code: typeof rawErr.code === 'number' ? rawErr.code : undefined,
          message: String(rawErr.message ?? p.message ?? 'Turn error'),
          detail: rawErr.detail ?? rawErr.type,
        },
      };
      upsertItem(ctx, item);
      if (turnId) {
        state.activeTurn = { turn_id: turnId, status: 'failed' };
        state.turns = upsertTurn(state.turns, {
          turn_id: turnId,
          thread_id: evt.thread_id,
          status: 'failed',
        });
        settleInFlightItems(ctx, turnId, 'failed');
      }
      break;
    }
    case 'context.pinned': {
      const segId = typeof p.segment_id === 'string' ? p.segment_id : '';
      const pinned = Boolean(p.pinned);
      if (segId) {
        state.rows = state.rows.map((r) =>
          r.type === 'folded' && r.item.segment.segment_id === segId
            ? { ...r, item: { ...r.item, segment: { ...r.item.segment, pinned } } }
            : r,
        );
        ctx.rowsCloned = true;
      }
      break;
    }
    case 'thread.rolled_back': {
      const targetTurnId = typeof p.target_turn_id === 'string' ? p.target_turn_id : '';
      if (targetTurnId) {
        const cutIdx = state.rows.findIndex((r) => {
          if (r.type === 'prompt') return r.turnId === targetTurnId;
          if (r.type === 'approval') return r.approval.turn_id === targetTurnId;
          if ('item' in r && r.item && 'turn_id' in r.item) {
            return r.item.turn_id === targetTurnId;
          }
          return false;
        });
        if (cutIdx >= 0) {
          state.rows = state.rows.slice(0, cutIdx);
          ctx.rowsCloned = true;
          const rebuiltIndex: Record<string, number> = {};
          state.rows.forEach((r, i) => {
            if ('item' in r && r.item && 'item_id' in r.item && r.item.item_id) {
              rebuiltIndex[r.item.item_id] = i;
            }
          });
          state.index = rebuiltIndex;
          ctx.indexCloned = true;
        }
        const tCut = state.turns.findIndex((t) => t.turn_id === targetTurnId);
        if (tCut >= 0) {
          state.turns = state.turns.slice(0, tCut);
        }
      }
      state.activeTurn = null;
      state.pendingApprovals = {};
      ctx.approvalsCloned = true;
      state.pendingPlanApproval = null;
      state.pendingQuestion = null;
      state.pendingSecretPrompt = null;
      state.planSteps = [];
      state.planGoal = '';
      break;
    }
    case 'plan.updated': {
      if (typeof p.goal === 'string') state.planGoal = p.goal;
      if (Array.isArray(p.steps)) {
        state.planSteps = p.steps.filter(
          (s): s is PlanStepItem =>
            typeof s === 'object' && s !== null && typeof (s as PlanStepItem).title === 'string',
        );
      }
      break;
    }
    case 'plan.approval_requested': {
      const pa = p.plan_approval;
      if (pa && typeof pa === 'object') {
        state.pendingPlanApproval = pa as PendingPlanApproval;
      }
      break;
    }
    case 'plan.approval_resolved': {
      const aid = typeof p.approval_id === 'string' ? p.approval_id : '';
      if (!aid || state.pendingPlanApproval?.approval_id === aid) {
        state.pendingPlanApproval = null;
      }
      if (p.decision === 'reject') {
        state.planSteps = [];
        state.planGoal = '';
      }
      break;
    }
    case 'question.requested': {
      const q = p.question;
      if (q && typeof q === 'object') {
        state.pendingQuestion = q as StreamState['pendingQuestion'];
      }
      break;
    }
    case 'question.resolved': {
      const qid = typeof p.question_id === 'string' ? p.question_id : '';
      if (!qid || state.pendingQuestion?.question_id === qid) {
        state.pendingQuestion = null;
      }
      break;
    }
    case 'plugin.secret_prompt.requested': {
      const sp = p.secret_prompt;
      if (sp && typeof sp === 'object') {
        state.pendingSecretPrompt = sp as StreamState['pendingSecretPrompt'];
      }
      break;
    }
    case 'plugin.secret_prompt.resolved': {
      const pid = typeof p.prompt_id === 'string' ? p.prompt_id : '';
      if (!pid || state.pendingSecretPrompt?.prompt_id === pid) {
        state.pendingSecretPrompt = null;
      }
      break;
    }
    case 'thread.reloaded':
      ensureRows(ctx);
      state.rows.push({
        type: 'notice',
        text: 'Thread reloaded with fresh tools and static prefix (history preserved).',
        noticeKey: 'stream.threadReloaded',
        level: 'info',
      });
      break;
    case 'plugin.ui.updated': {
      const pluginId = typeof p.plugin_id === 'string' ? p.plugin_id : '';
      const viewId = typeof p.view_id === 'string' ? p.view_id : '';
      const nextTree =
        p.tree && typeof p.tree === 'object' ? (p.tree as PluginUiTree) : undefined;
      if (pluginId && viewId && nextTree) {
        state.rows = state.rows.map((r) =>
          r.type === 'plugin_ui' && r.item.plugin_id === pluginId && r.item.view_id === viewId
            ? { ...r, item: { ...r.item, tree: nextTree } }
            : r,
        );
        ctx.rowsCloned = true;
      }
      break;
    }
    default:
      break;
  }
}
