/**
 * Streaming-aware Markdown pre-stabilizer (§6).
 *
 * Applied only while an assistant reply is actively streaming so settled text
 * parses through `parseBlocks` / `parseInline` completely unchanged. Uses
 * fence-aware prefix-incremental caching so each streaming delta only scans
 * the active tail after the last committed blank-line boundary.
 */
import { isClosingFence, parseBlocks } from './markdownBlocks.mjs';
import type { MdBlock } from './markdownTypes';
import {
  autoCloseInlineRuns,
  countPipeCols,
  isCompleteSepRow,
} from './streamingMarkdownHelpers.mjs';

// ---------------------------------------------------------------------------
// Constants & Incremental Cache
// ---------------------------------------------------------------------------

const PARTIAL_SEP_RE = /^\s*\|?[\s:|-]*$/;
const FENCE_OPEN_RE = /^(`{3,}|~{3,})(.*)$/;
const TABLE_STOP_RE = /^(?:`{3,}|~{3,}|#{1,6}\s|>\s?)/;
const HR_LINE_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const EMPTY_FOOTNOTE_RE = /^\[\^[^\]\s]+\]:\s*$/;
const PARTIAL_DETAILS_RE = /^<details(?:\s+open)?\s*$/i;
const PARTIAL_SUMMARY_RE = /^<summary>(?![\s\S]*<\/summary>)/i;

const MAX_STABILIZE_RING = 4;

interface StabilizeRecord {
  safeRawPrefix: string;
  safeRawOffset: number;
  stabilizedPrefix: string;
  matchesRaw: boolean;
  noCr: boolean;
}

const stabilizeRing: StabilizeRecord[] = [];

// ---------------------------------------------------------------------------
// Core Stabilizer
// ---------------------------------------------------------------------------

function stabilizeTail(
  slice: string,
  baseRawOffset: number,
  seedPrefix: string,
  seedMatchesRaw: boolean,
  fullNormalized: string,
): { result: string; record: StabilizeRecord | null } {
  const lines = slice.split('\n');
  const lineOffsets = new Array<number>(lines.length);
  let pos = baseRawOffset;
  for (let i = 0; i < lines.length; i += 1) {
    lineOffsets[i] = pos;
    pos += lines[i].length + 1;
  }

  const out: string[] = [];
  let inFence = false;
  let fenceChar = '`';
  let fenceLen = 3;
  let fenceHeaderLine = '';
  let fenceBodyLines: string[] = [];
  let inTable = false;

  let safeRawOffset = baseRawOffset;
  let safeOutCount = 0;
  let safeMatchesRaw = seedMatchesRaw;
  let tailModified = false;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const trimmed = line.trimStart();

    if (inFence) {
      if (isClosingFence(trimmed, fenceChar, fenceLen)) {
        out.push(fenceHeaderLine, ...fenceBodyLines, line);
        inFence = false;
        fenceBodyLines = [];
      } else {
        fenceBodyLines.push(line);
      }
      continue;
    }

    const openFence = FENCE_OPEN_RE.exec(trimmed);
    if (openFence) {
      inTable = false;
      inFence = true;
      fenceChar = openFence[1][0];
      fenceLen = openFence[1].length;
      fenceHeaderLine = line;
      fenceBodyLines = [];
      continue;
    }

    if (inTable) {
      const isTableTerminator =
        line.trim() === '' ||
        !line.includes('|') ||
        TABLE_STOP_RE.test(trimmed) ||
        HR_LINE_RE.test(line);
      if (isTableTerminator) {
        inTable = false;
      } else if (
        i === lines.length - 1 &&
        !slice.endsWith('\n') &&
        !trimmed.endsWith('|')
      ) {
        tailModified = true;
        continue;
      } else {
        out.push(line);
        continue;
      }
    }

    if (line.includes('|') && i + 1 < lines.length && isCompleteSepRow(lines[i + 1])) {
      const sepLine = lines[i + 1];
      const headerCols = countPipeCols(line);
      const sepCols = countPipeCols(sepLine);
      const sepAtTail = i + 1 === lines.length - 1 && !slice.endsWith('\n');
      const sepReady =
        !sepAtTail ||
        (sepCols >= headerCols && (headerCols >= 2 || sepLine.trimEnd().endsWith('|')));
      if (!sepReady) {
        tailModified = true;
        break;
      }
      out.push(line, sepLine);
      inTable = true;
      i += 1;
      continue;
    }

    if (i === lines.length - 1 && trimmed.startsWith('|') && !slice.endsWith('\n')) {
      tailModified = true;
      continue;
    }
    if (
      i === lines.length - 2 &&
      trimmed.startsWith('|') &&
      (lines[i + 1].trim() === '' || PARTIAL_SEP_RE.test(lines[i + 1]))
    ) {
      tailModified = true;
      break;
    }

    if (i === lines.length - 1 && EMPTY_FOOTNOTE_RE.test(trimmed)) {
      tailModified = true;
      continue;
    }

    if (
      i === lines.length - 1 &&
      (PARTIAL_DETAILS_RE.test(trimmed) || PARTIAL_SUMMARY_RE.test(trimmed))
    ) {
      tailModified = true;
      continue;
    }

    out.push(line);

    // Commit prefix right after an empty line outside fences/tables/pending-pipe headers.
    if (
      line === '' &&
      i + 1 < lines.length &&
      (i === 0 || !lines[i - 1].trimStart().startsWith('|'))
    ) {
      safeRawOffset = lineOffsets[i + 1];
      safeOutCount = out.length;
      safeMatchesRaw = seedMatchesRaw && !tailModified;
    }
  }

  let tailJoined: string;
  if (inFence) {
    tailModified = true;
    const hasCompleteBodyLine =
      fenceBodyLines.length > 1 || (fenceBodyLines.length === 1 && slice.endsWith('\n'));
    if (hasCompleteBodyLine) {
      out.push(fenceHeaderLine, ...fenceBodyLines, fenceChar.repeat(fenceLen));
    }
    tailJoined = out.join('\n');
  } else {
    if (out.length > 0 && !inTable) {
      const origLast = out[out.length - 1];
      const closedLast = autoCloseInlineRuns(origLast);
      if (closedLast !== origLast) {
        out[out.length - 1] = closedLast;
        tailModified = true;
      }
    }
    tailJoined = tailModified ? out.join('\n') : slice;
  }

  let result: string;
  if (!tailModified && seedMatchesRaw) {
    result = fullNormalized;
  } else if (seedPrefix) {
    result = tailJoined ? `${seedPrefix}\n${tailJoined}` : seedPrefix;
  } else {
    result = tailJoined;
  }

  let record: StabilizeRecord | null = null;
  if (safeRawOffset > baseRawOffset && safeOutCount > 0) {
    let stabilizedPrefix: string;
    if (safeMatchesRaw) {
      // Flat slice identical to raw so downstream parsers never flatten ConsStrings.
      stabilizedPrefix = fullNormalized.slice(0, safeRawOffset - 1);
    } else {
      const deltaPrefix = out.slice(0, safeOutCount).join('\n');
      stabilizedPrefix = seedPrefix ? `${seedPrefix}\n${deltaPrefix}` : deltaPrefix;
    }
    record = {
      safeRawPrefix: fullNormalized.slice(0, safeRawOffset),
      safeRawOffset,
      stabilizedPrefix,
      matchesRaw: safeMatchesRaw,
      noCr: true,
    };
  }

  return { result, record };
}

// ---------------------------------------------------------------------------
// Public Exports
// ---------------------------------------------------------------------------

let lastStabRaw = '';
let lastStabResult = '';
let lastStabRec: StabilizeRecord | null = null;

/**
 * Stabilizes incomplete Markdown tokens at the tail of an actively streaming reply
 * using fence-aware prefix-incremental caching.
 */
export function stabilizeStreamingMarkdown(raw: string): string {
  if (!raw) return raw;
  if (raw === lastStabRaw) return lastStabResult;

  let bestSeed: StabilizeRecord | null = null;
  if (
    lastStabRec &&
    lastStabRec.noCr &&
    lastStabRec.safeRawOffset > 0 &&
    raw.length >= lastStabRec.safeRawOffset &&
    raw.slice(0, lastStabRec.safeRawOffset) === lastStabRec.safeRawPrefix
  ) {
    if (raw.indexOf('\r', lastStabRec.safeRawOffset) === -1) {
      bestSeed = lastStabRec;
    }
  }

  let normalized: string;
  if (bestSeed) {
    normalized = raw;
  } else {
    normalized = raw.includes('\r') ? raw.replace(/\r\n/g, '\n') : raw;
    for (let i = stabilizeRing.length - 1; i >= 0; i -= 1) {
      const rec = stabilizeRing[i];
      if (
        rec.safeRawOffset > 0 &&
        normalized.length >= rec.safeRawOffset &&
        normalized.slice(0, rec.safeRawOffset) === rec.safeRawPrefix
      ) {
        bestSeed = rec;
        break;
      }
    }
  }

  const { result, record } = bestSeed
    ? stabilizeTail(
        normalized.slice(bestSeed.safeRawOffset),
        bestSeed.safeRawOffset,
        bestSeed.stabilizedPrefix,
        bestSeed.matchesRaw,
        normalized,
      )
    : stabilizeTail(normalized, 0, '', true, normalized);

  if (record) {
    lastStabRec = record;
    stabilizeRing.push(record);
    if (stabilizeRing.length > MAX_STABILIZE_RING) {
      stabilizeRing.shift();
    }
  }

  lastStabRaw = raw;
  lastStabResult = result;
  return result;
}

/** Stabilizes and parses a streaming Markdown string into block AST nodes. */
export function parseStreamingMarkdown(raw: string): MdBlock[] {
  return parseBlocks(stabilizeStreamingMarkdown(raw));
}
