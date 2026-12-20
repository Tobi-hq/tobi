/**
 * Prefix-incremental stream row grouping (`groupRows`) with `WeakMap` memoization,
 * plus re-exports for `groupDisplayBlocks`, `downloadBlob`, `downloadShareImage`,
 * and virtual-scroll registry helpers.
 */
import type { ToolCallItem, TurnAttachment } from '../../../rpc/protocol';
import type { StreamRow } from '../../state/stream';
import type { TurnEditedFile } from './TurnFilesModifiedCard';

export { groupDisplayBlocks } from './displayGrouping';
export { downloadBlob, downloadShareImage } from './shareCanvas';
export {
  getVirtualScrollSnapshot,
  setVirtualScrollSnapshot,
  type VirtualScrollSnapshot,
} from './virtualScrollRegistry';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type Block =
  | {
      kind: 'prompt';
      text: string;
      turnId: string;
      optimistic?: boolean;
      flightId?: string;
      attachments?: TurnAttachment[];
      timestamp?: string;
      step?: number;
      source?: string;
      id: string;
    }
  | { kind: 'tools'; calls: ToolCallItem[]; id: string }
  | {
      kind: 'assistant';
      text: string;
      reasoning?: string;
      streaming: boolean;
      isFinal?: boolean;
      turnId: string;
      id: string;
    }
  | { kind: 'row'; row: StreamRow; id: string };

export type WorkStep =
  | { kind: 'tools'; calls: ToolCallItem[]; id: string }
  | {
      kind: 'narration';
      text: string;
      reasoning?: string;
      streaming: boolean;
      turnId: string;
      id: string;
    };

export type DisplayBlock =
  | Block
  | {
      kind: 'work_log';
      id: string;
      turnId: string;
      steps: WorkStep[];
      running: boolean;
    }
  | {
      kind: 'turn_files_summary';
      id: string;
      turnId: string;
      turnPrompt: string;
      files: TurnEditedFile[];
    };

// ---------------------------------------------------------------------------
// Turn Inspection Helpers
// ---------------------------------------------------------------------------

/** Returns true if `blocks[idx]` is the final assistant block in its turn. */
export function isTurnFinalAssistant(blocks: Block[], idx: number, running: boolean): boolean {
  const b = blocks[idx];
  if (!b || b.kind !== 'assistant') return false;
  if (running && idx === blocks.length - 1) return false;
  for (let j = idx + 1; j < blocks.length; j += 1) {
    const next = blocks[j];
    if (next.kind === 'prompt') return true;
    if (next.kind === 'assistant') return false;
  }
  return true;
}

/**
 * Returns true if `blocks[idx]` is a true final assistant response for its turn.
 *
 * Prefers the backend-reported `isFinal` flag (`item.completed.is_final`),
 * falling back to turn-structure inspection for legacy persisted threads.
 */
export function isTurnFinalDisplayAssistant(
  blocks: readonly DisplayBlock[],
  idx: number,
  running: boolean,
): boolean {
  const b = blocks[idx];
  if (!b || b.kind !== 'assistant') return false;
  if (b.streaming || (running && idx === blocks.length - 1)) return false;
  if (typeof b.isFinal === 'boolean') return b.isFinal;
  for (let j = idx + 1; j < blocks.length; j += 1) {
    const next = blocks[j];
    if (next.kind === 'prompt') return true;
    if (next.kind === 'assistant' || next.kind === 'tools' || next.kind === 'work_log') {
      return false;
    }
  }
  return !running;
}

/** Finds the nearest preceding prompt text for `blocks[idx]`. */
export function findTurnPrompt(blocks: readonly { kind: string; text?: string }[], idx: number): string {
  for (let j = idx - 1; j >= 0; j -= 1) {
    const prev = blocks[j];
    if (prev.kind === 'prompt') {
      return prev.text ?? '';
    }
  }
  return '';
}

// ---------------------------------------------------------------------------
// Prefix-Incremental groupRows
// ---------------------------------------------------------------------------

const EMPTY_BLOCKS: Block[] = [];
const MAX_RECENT_CACHE = 8;

interface GroupRowsCheckpoint {
  rowIdx: number;
  blockIdx: number;
}

interface GroupRowsEntry {
  rows: StreamRow[];
  blocks: Block[];
  tailSafeRow: number;
  tailSafeBlock: number;
  checkpoints: GroupRowsCheckpoint[];
}

interface BlockPrefixOrigin {
  blocks: Block[];
  baseBlocks: Block[];
  commonLen: number;
}

const groupRowsWeakCache = new WeakMap<StreamRow[], Block[]>();
const recentGroupRows: GroupRowsEntry[] = [];
let lastOriginA: BlockPrefixOrigin | null = null;
let lastOriginB: BlockPrefixOrigin | null = null;

/**
 * Returns the known shared prefix length between `blocks` and `baseBlocks` in
 * O(1) when `blocks` was derived from `baseBlocks` via `groupRows`.
 */
export function getKnownBlockPrefixLen(blocks: Block[], baseBlocks: Block[]): number {
  if (lastOriginA && lastOriginA.blocks === blocks && lastOriginA.baseBlocks === baseBlocks) {
    return lastOriginA.commonLen;
  }
  if (lastOriginB && lastOriginB.blocks === blocks && lastOriginB.baseBlocks === baseBlocks) {
    return lastOriginB.commonLen;
  }
  return -1;
}

function isRowsSettled(rows: StreamRow[]): boolean {
  const last = rows[rows.length - 1];
  if (!last) return true;
  if (last.type === 'assistant') {
    return last.item.status !== 'delta' && last.item.status !== 'started';
  }
  if (last.type === 'tool_call') {
    return last.item.status !== 'delta' && last.item.status !== 'started';
  }
  return true;
}

/**
 * Groups raw `StreamRow` items into render `Block`s (coalescing consecutive
 * tool calls and dropping telemetry/empty settled items). Uses prefix-incremental
 * caching + MRU ring + settled `WeakMap` so tail updates run in minimal time.
 */
export function groupRows(rows: StreamRow[]): Block[] {
  if (rows.length === 0) return EMPTY_BLOCKS;

  for (let r = recentGroupRows.length - 1; r >= 0; r -= 1) {
    if (recentGroupRows[r].rows === rows) return recentGroupRows[r].blocks;
  }

  const weakHit = groupRowsWeakCache.get(rows);
  if (weakHit !== undefined) return weakHit;

  let bestRec: GroupRowsEntry | null = null;
  let bestCommonLen = 0;

  for (let r = recentGroupRows.length - 1; r >= 0; r -= 1) {
    const rec = recentGroupRows[r];
    const limit = Math.min(rec.rows.length, rows.length);
    let common = 0;
    while (common < limit && rows[common] === rec.rows[common]) {
      common += 1;
    }
    if (common === rows.length && rows.length === rec.rows.length) {
      if (isRowsSettled(rows)) groupRowsWeakCache.set(rows, rec.blocks);
      return rec.blocks;
    }
    if (common > bestCommonLen) {
      bestCommonLen = common;
      bestRec = rec;
      if (common >= limit - 1) break;
    }
  }

  let startRow = 0;
  let blocks: Block[] = [];
  let checkpoints: GroupRowsCheckpoint[] = [{ rowIdx: 0, blockIdx: 0 }];
  let checkpointsCopied = false;
  let reusedBlocksPrefix = 0;

  if (bestRec && bestCommonLen > 0) {
    if (bestCommonLen >= bestRec.tailSafeRow) {
      startRow = bestRec.tailSafeRow;
      reusedBlocksPrefix = bestRec.tailSafeBlock;
      blocks = bestRec.blocks.slice(0, reusedBlocksPrefix);
      checkpoints = bestRec.checkpoints;
    } else {
      const cps = bestRec.checkpoints;
      let chosenCpIdx = 0;
      for (let c = cps.length - 1; c >= 0; c -= 1) {
        if (cps[c].rowIdx <= bestCommonLen) {
          chosenCpIdx = c;
          break;
        }
      }
      const cp = cps[chosenCpIdx];
      startRow = cp.rowIdx;
      reusedBlocksPrefix = cp.blockIdx;
      blocks = bestRec.blocks.slice(0, reusedBlocksPrefix);
      checkpoints = cps.slice(0, chosenCpIdx + 1);
      checkpointsCopied = true;
    }
  }

  let pendingTools: ToolCallItem[] = [];
  let pendingToolStart = -1;
  let tailSafeRow = startRow;
  let tailSafeBlock = blocks.length;

  const flushTools = (id: string) => {
    if (pendingTools.length > 0) {
      blocks.push({
        kind: 'tools',
        calls: pendingTools,
        id: `tools-${pendingTools[0]?.item_id || id}`,
      });
      pendingTools = [];
      pendingToolStart = -1;
    }
  };

  for (let i = startRow; i < rows.length; i++) {
    const row = rows[i];
    const id = `${i}`;

    if (pendingToolStart < 0) {
      tailSafeRow = i;
      tailSafeBlock = blocks.length;
      const lastCp = checkpoints[checkpoints.length - 1];
      if (i - lastCp.rowIdx >= 16) {
        if (!checkpointsCopied) {
          checkpoints = checkpoints.slice();
          checkpointsCopied = true;
        }
        checkpoints.push({ rowIdx: i, blockIdx: blocks.length });
      }
    }

    if (row.type === 'telemetry') {
      continue;
    }
    if (row.type === 'notice' && !row.text?.trim()) {
      continue;
    }
    if (row.type === 'tool_call') {
      if (pendingToolStart < 0) pendingToolStart = i;
      pendingTools.push(row.item);
      continue;
    }
    if (row.type === 'assistant') {
      const text = row.item.text ?? '';
      const reasoning = row.item.reasoning ?? '';
      const streaming = row.item.status === 'delta' || row.item.status === 'started';
      if (!streaming && !text.trim() && !reasoning.trim()) {
        continue;
      }
      flushTools(id);
      if (i > tailSafeRow) {
        tailSafeRow = i;
        tailSafeBlock = blocks.length;
      }
      blocks.push({
        kind: 'assistant',
        text,
        reasoning: row.item.reasoning,
        streaming,
        isFinal: row.item.is_final,
        turnId: row.item.turn_id,
        id: row.item.item_id ? `a-${row.item.item_id}` : `a-${i}`,
      });
      continue;
    }

    flushTools(id);
    if (i > tailSafeRow) {
      tailSafeRow = i;
      tailSafeBlock = blocks.length;
    }
    if (row.type === 'prompt') {
      blocks.push({
        kind: 'prompt',
        text: row.text,
        turnId: row.turnId,
        optimistic: row.optimistic,
        flightId: row.flightId,
        attachments: row.attachments,
        timestamp: row.timestamp,
        step: row.step,
        source: row.source,
        id: row.clientKey ? `p-${row.clientKey}` : `p-${row.turnId}-${i}`,
      });
    } else {
      blocks.push({ kind: 'row', row, id: `r-${i}` });
    }
  }

  flushTools('tail');

  if (bestRec && reusedBlocksPrefix > 0) {
    lastOriginB = lastOriginA;
    lastOriginA = { blocks, baseBlocks: bestRec.blocks, commonLen: reusedBlocksPrefix };
  }
  if (isRowsSettled(rows)) {
    groupRowsWeakCache.set(rows, blocks);
  }
  recentGroupRows.push({ rows, blocks, tailSafeRow, tailSafeBlock, checkpoints });
  if (recentGroupRows.length > MAX_RECENT_CACHE) recentGroupRows.shift();

  return blocks;
}
