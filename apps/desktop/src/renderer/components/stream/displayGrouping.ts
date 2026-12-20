/**
 * Turn-level display grouping (`groupDisplayBlocks`) with `WeakMap` and
 * turn-boundary prefix caching so tail streaming updates reuse all prior turns
 * by exact object reference.
 */
import { getKnownBlockPrefixLen, type Block, type DisplayBlock, type WorkStep } from './shareImage';
import { extractTurnEditedFiles } from './TurnFilesModifiedCard';

// ---------------------------------------------------------------------------
// Constants & Caches
// ---------------------------------------------------------------------------

const EMPTY_DISPLAY_BLOCKS: DisplayBlock[] = [];
const MAX_RECENT_CACHE = 8;

interface TurnBoundary {
  blockIdx: number;
  displayLen: number;
}

interface DisplayCacheEntry {
  blocks: Block[];
  running: boolean;
  display: DisplayBlock[];
  lastTurnBlockIdx: number;
  lastTurnDisplayLen: number;
  checkpoints: TurnBoundary[];
}

const displayWeakCacheRunning = new WeakMap<Block[], DisplayBlock[]>();
const displayWeakCacheIdle = new WeakMap<Block[], DisplayBlock[]>();
const recentDisplayGroups: DisplayCacheEntry[] = [];

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function isToolActive(status: string): boolean {
  return status !== 'completed' && status !== 'cancelled' && status !== 'failed';
}

function groupTurnSlice(
  blocks: Block[],
  start: number,
  end: number,
  isLastTurn: boolean,
  running: boolean,
  turnPrompt: string,
  out: DisplayBlock[],
): void {
  let hasTools = false;
  let lastAssistantIdx = -1;
  let assistantCount = 0;
  for (let k = start; k < end; k += 1) {
    const b = blocks[k];
    if (b.kind === 'tools') hasTools = true;
    else if (b.kind === 'assistant') {
      assistantCount += 1;
      lastAssistantIdx = k;
    }
  }

  if (!hasTools && assistantCount <= 1) {
    for (let k = start; k < end; k += 1) out.push(blocks[k]);
    return;
  }

  let hasToolsAfterLastAssistant = false;
  if (lastAssistantIdx >= 0) {
    for (let k = lastAssistantIdx + 1; k < end; k += 1) {
      if (blocks[k].kind === 'tools') {
        hasToolsAfterLastAssistant = true;
        break;
      }
    }
  }
  const finalIdx = hasToolsAfterLastAssistant ? -1 : lastAssistantIdx;

  let turnId = blocks[start].id;
  for (let k = start; k < end; k += 1) {
    const b = blocks[k];
    if (b.kind === 'assistant' && b.turnId) {
      turnId = b.turnId;
      break;
    }
    if (b.kind === 'tools' && b.calls[0]?.turn_id) {
      turnId = b.calls[0].turn_id;
      break;
    }
  }

  let pendingSteps: WorkStep[] = [];
  let segIdx = 0;
  let seenTool = false;

  const flushWorkLog = (activeSliceEnd: boolean) => {
    if (pendingSteps.length === 0) return;
    const anyActiveStep = pendingSteps.some((s) =>
      s.kind === 'tools' ? s.calls.some((c) => isToolActive(c.status)) : s.streaming,
    );
    const waitingStillRunning = isLastTurn && running && activeSliceEnd && finalIdx === -1;
    const keyBase = turnId || pendingSteps[0].id;
    out.push({
      kind: 'work_log',
      id: segIdx === 0 ? `work-${keyBase}` : `work-${keyBase}-${segIdx}`,
      turnId,
      steps: pendingSteps,
      running: anyActiveStep || waitingStillRunning,
    });
    pendingSteps = [];
    segIdx += 1;
  };

  for (let k = start; k < end; k += 1) {
    const b = blocks[k];
    if (b.kind === 'tools') {
      seenTool = true;
      pendingSteps.push({ kind: 'tools', calls: b.calls, id: b.id });
    } else if (b.kind === 'assistant') {
      const hasVisibleText = b.text.trim().length > 0;
      if (!seenTool || k === finalIdx || hasVisibleText) {
        flushWorkLog(false);
        out.push(b);
      } else {
        pendingSteps.push({
          kind: 'narration',
          text: b.text,
          reasoning: b.reasoning,
          streaming: b.streaming,
          turnId: b.turnId,
          id: b.id,
        });
      }
    } else {
      flushWorkLog(false);
      out.push(b);
    }
  }
  flushWorkLog(true);

  if (!isLastTurn || !running) {
    const editedFiles = extractTurnEditedFiles(blocks, start, end);
    if (editedFiles.length > 0) {
      out.push({
        kind: 'turn_files_summary',
        id: `turn-files-${turnId || blocks[start].id}`,
        turnId,
        turnPrompt,
        files: editedFiles,
      });
    }
  }
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/**
 * Collapses intermediate tool calls and narration per turn into `work_log`
 * display blocks. Uses `WeakMap` and turn-boundary prefix caching so tail
 * updates reuse all earlier turns by exact object reference.
 */
export function groupDisplayBlocks(blocks: Block[], running: boolean): DisplayBlock[] {
  if (blocks.length === 0) return EMPTY_DISPLAY_BLOCKS;

  for (let r = recentDisplayGroups.length - 1; r >= 0; r -= 1) {
    const rec = recentDisplayGroups[r];
    if (rec.blocks === blocks && rec.running === running) return rec.display;
  }

  const weakMap = running ? displayWeakCacheRunning : displayWeakCacheIdle;
  const weakHit = weakMap.get(blocks);
  if (weakHit !== undefined) return weakHit;

  let bestRec: DisplayCacheEntry | null = null;
  let bestCommonLen = 0;

  for (let r = recentDisplayGroups.length - 1; r >= 0; r -= 1) {
    const rec = recentDisplayGroups[r];
    const knownPrefix = getKnownBlockPrefixLen(blocks, rec.blocks);
    if (knownPrefix >= 0) {
      let common = knownPrefix;
      const limit = Math.min(rec.blocks.length, blocks.length);
      while (common < limit && blocks[common] === rec.blocks[common]) {
        common += 1;
      }
      bestCommonLen = common;
      bestRec = rec;
      break;
    }
    const limit = Math.min(rec.blocks.length, blocks.length);
    let common = 0;
    while (common < limit && blocks[common] === rec.blocks[common]) {
      common += 1;
    }
    if (common === blocks.length && blocks.length === rec.blocks.length && running === rec.running) {
      if (!running) weakMap.set(blocks, rec.display);
      return rec.display;
    }
    if (common > bestCommonLen) {
      bestCommonLen = common;
      bestRec = rec;
      if (common >= limit - 1) break;
    }
  }

  let i = 0;
  let out: DisplayBlock[] = [];
  let checkpoints: TurnBoundary[] = [{ blockIdx: 0, displayLen: 0 }];
  let checkpointsCopied = false;

  if (bestRec && bestCommonLen > 0) {
    if (bestCommonLen > bestRec.lastTurnBlockIdx && bestRec.lastTurnBlockIdx < bestRec.blocks.length) {
      i = bestRec.lastTurnBlockIdx;
      out = bestRec.display.slice(0, bestRec.lastTurnDisplayLen);
      checkpoints = bestRec.checkpoints;
    } else {
      const cps = bestRec.checkpoints;
      let chosenIdx = -1;
      for (let t = cps.length - 1; t >= 0; t -= 1) {
        const tb = cps[t];
        if (tb.blockIdx < bestCommonLen && tb.blockIdx < bestRec.blocks.length) {
          chosenIdx = t;
          break;
        }
      }
      if (chosenIdx >= 0) {
        const tb = cps[chosenIdx];
        i = tb.blockIdx;
        out = bestRec.display.slice(0, tb.displayLen);
        checkpoints = cps.slice(0, chosenIdx + 1);
        checkpointsCopied = true;
      }
    }
  }

  let lastTurnBlockIdx = i;
  let lastTurnDisplayLen = out.length;

  while (i < blocks.length) {
    lastTurnBlockIdx = i;
    lastTurnDisplayLen = out.length;
    const lastCp = checkpoints[checkpoints.length - 1];
    if (i - lastCp.blockIdx >= 32) {
      if (!checkpointsCopied) {
        checkpoints = checkpoints.slice();
        checkpointsCopied = true;
      }
      checkpoints.push({ blockIdx: i, displayLen: out.length });
    }
    let turnPrompt = '';
    const firstBlock = blocks[i];
    if (firstBlock.kind === 'prompt') {
      turnPrompt = firstBlock.text ?? '';
      out.push(firstBlock);
      i += 1;
    }
    const turnStart = i;
    while (i < blocks.length && blocks[i].kind !== 'prompt') {
      i += 1;
    }
    if (i > turnStart) {
      groupTurnSlice(blocks, turnStart, i, i === blocks.length, running, turnPrompt, out);
    }
  }

  if (!running) {
    weakMap.set(blocks, out);
  }
  recentDisplayGroups.push({
    blocks,
    running,
    display: out,
    lastTurnBlockIdx,
    lastTurnDisplayLen,
    checkpoints,
  });
  if (recentDisplayGroups.length > MAX_RECENT_CACHE) recentDisplayGroups.shift();

  return out;
}
