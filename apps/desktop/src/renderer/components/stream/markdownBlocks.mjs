/**
 * Block-level Markdown parser with prefix-incremental boundary caching.
 *
 * Pure ESM (`.mjs`) so `markdownCore.ts` and `streamingMarkdown.ts` can be
 * imported directly by Node ESM checks without a bundler while staying typed
 * via `markdownBlocks.d.mts`.
 */
import {
  FENCE_OPEN_RE,
  HR_LINE_RE,
  isClosingFence,
  matchListLine,
  parseTableAlignments,
  pushListStackItem,
  splitTableRow,
  tryParseDetailsBlock,
  tryParseTableBlock,
} from './markdownBlockHelpers.mjs';

export { isClosingFence, parseTableAlignments, splitTableRow };

// ---------------------------------------------------------------------------
// Constants & Caches
// ---------------------------------------------------------------------------

const MAX_BLOCK_CACHE_ENTRIES = 128;
const MAX_CACHED_DOC_LEN = 4096;
const MAX_INCREMENTAL_RING = 4;

const DETAILS_OPEN_RE = /^<details(?:\s+open)?\s*>/i;
const HEADING_LINE_RE = /^(#{1,6})\s+(.*)$/;
const TRAILING_ATX_RE = /(?:^|\s+)#+\s*$/;
const FOOTNOTE_DEF_RE = /^\[\^([^\]\s]+)\]:\s*(.*)$/;
const FOOTNOTE_CONT_RE = /^(?: {2,}|\t)(.+)$/;
const QUOTE_LINE_RE = /^>\s?(.*)$/;
const DEF_LIST_LINE_RE = /^:\s+(.*)$/;
const DEF_LIST_PEEK_RE = /^:\s+/;

let blockAstCache = new Map();
let blockAstPrevCache = new Map();
const incrementalRing = [];

// ---------------------------------------------------------------------------
// Core Block Parser (with optional prefix seed)
// ---------------------------------------------------------------------------

const EMPTY_LIST = [];

function parseSlice(sliceText, seed, fullNormalized) {
  const baseOffset = seed ? seed.safeRawOffset : 0;
  const seedFootnotes = seed ? seed.safeFootnotes : EMPTY_LIST;
  const lines = sliceText.split('\n');
  const lineOffsets = new Array(lines.length);
  let curPos = baseOffset;
  for (let i = 0; i < lines.length; i += 1) {
    lineOffsets[i] = curPos;
    curPos += lines[i].length + 1;
  }

  const newItems = [];
  const newBlocks = [];
  let footnotes = seedFootnotes;
  let footnotesCopied = false;

  let para = [];
  let paraStart = 0;
  let listStack = [];
  let listStart = 0;
  let dlItems = [];
  let dlStart = 0;
  let quote = [];
  let quoteStart = 0;
  let code = null;
  let yearLookaheadHitEof = false;

  let safeRawOffset = baseOffset;
  let safeNewCount = 0;
  let safeFootnotes = seedFootnotes;

  const pushItem = (block, offset) => {
    newBlocks.push(block);
    newItems.push({ block, offset });
  };
  const flushPara = () => {
    if (para.length) {
      pushItem({ type: 'p', text: para.join('\n') }, paraStart);
      para = [];
    }
  };
  const flushList = () => {
    if (listStack.length > 0) {
      pushItem({ type: 'list', node: listStack[0].node }, listStart);
      listStack = [];
    }
  };
  const flushDl = () => {
    if (dlItems.length > 0) {
      pushItem({ type: 'dl', items: dlItems }, dlStart);
      dlItems = [];
    }
  };
  const flushQuote = () => {
    if (quote.length) {
      pushItem({ type: 'quote', text: quote.join('\n') }, quoteStart);
      quote = [];
    }
  };
  const flushText = () => {
    flushPara();
    flushList();
    flushDl();
    flushQuote();
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trimStart();
    const lineOff = lineOffsets[i];

    if (code) {
      if (isClosingFence(trimmed, code.fenceChar, code.fenceLen)) {
        pushItem({ type: 'code', lang: code.lang, text: code.lines.join('\n') }, code.start);
        code = null;
      } else {
        code.lines.push(line);
      }
      continue;
    }

    const openFence = FENCE_OPEN_RE.exec(trimmed);
    if (openFence) {
      flushText();
      const fence = openFence[1];
      const lang = openFence[2].trim() || undefined;
      code = {
        fenceChar: fence[0],
        fenceLen: fence.length,
        lang,
        lines: [],
        start: lineOffsets[i + 1] ?? lineOff + line.length,
      };
      continue;
    }

    if (DETAILS_OPEN_RE.test(trimmed)) {
      const parsedDetails = tryParseDetailsBlock(lines, i);
      if (parsedDetails) {
        flushText();
        pushItem(
          {
            type: 'details',
            summary: parsedDetails.summary,
            body: parsedDetails.body,
            defaultOpen: parsedDetails.defaultOpen,
          },
          lineOff,
        );
        i = parsedDetails.endLine;
        if (parsedDetails.trailing) {
          paraStart = lineOffsets[i];
          para.push(parsedDetails.trailing);
        }
        continue;
      }
    }

    if (HR_LINE_RE.test(line)) {
      flushText();
      pushItem({ type: 'hr' }, lineOff);
      continue;
    }

    const heading = HEADING_LINE_RE.exec(trimmed);
    if (heading) {
      flushText();
      const cleanedHeading = heading[2].replace(TRAILING_ATX_RE, '').trimEnd();
      pushItem({ type: 'heading', level: heading[1].length, text: cleanedHeading }, lineOff);
      continue;
    }

    const fnMatch = FOOTNOTE_DEF_RE.exec(trimmed);
    if (fnMatch) {
      flushText();
      const parts = [fnMatch[2]];
      let j = i + 1;
      while (j < lines.length && FOOTNOTE_CONT_RE.test(lines[j])) {
        parts.push(lines[j].trim());
        j += 1;
      }
      if (!footnotesCopied) {
        footnotes = footnotes.slice();
        footnotesCopied = true;
      }
      footnotes.push({ id: fnMatch[1], text: parts.filter(Boolean).join(' ') });
      i = j - 1;
      continue;
    }

    const tableParsed = tryParseTableBlock(lines, i);
    if (tableParsed) {
      flushText();
      pushItem(tableParsed.block, lineOff);
      i = tableParsed.endLine;
      continue;
    }

    const qMatch = QUOTE_LINE_RE.exec(trimmed);
    if (qMatch) {
      flushPara();
      flushList();
      flushDl();
      if (quote.length === 0) quoteStart = lineOff;
      quote.push(qMatch[1]);
      continue;
    }

    const listParsed = matchListLine(lines, i, line, para.length, listStack.length);
    if (listParsed) {
      if (listParsed.yearLookaheadHitEof) yearLookaheadHitEof = true;
      if (listParsed.treatAsList) {
        flushPara();
        flushDl();
        flushQuote();
        listStart = pushListStackItem(listStack, listParsed, lineOff, listStart, flushList);
        continue;
      }
    }

    const defMatch = DEF_LIST_LINE_RE.exec(line);
    if (defMatch && (para.length === 1 || dlItems.length > 0)) {
      flushList();
      flushQuote();
      if (para.length === 1) {
        if (dlItems.length === 0) dlStart = paraStart;
        dlItems.push({ term: para[0], definitions: [defMatch[1]] });
        para = [];
      } else if (dlItems.length > 0) {
        dlItems[dlItems.length - 1].definitions.push(defMatch[1]);
      }
      continue;
    }

    if (line.trim() === '') {
      flushText();
      if (i + 1 < lines.length && !yearLookaheadHitEof) {
        safeRawOffset = lineOffsets[i + 1];
        safeNewCount = newItems.length;
        safeFootnotes = footnotesCopied ? footnotes.slice() : footnotes;
      }
      continue;
    }

    flushList();
    flushQuote();
    if (dlItems.length > 0 && i + 1 < lines.length && DEF_LIST_PEEK_RE.test(lines[i + 1])) {
      if (para.length === 0) paraStart = lineOff;
      para.push(line);
      continue;
    }
    flushDl();
    if (para.length === 0) paraStart = lineOff;
    para.push(line);
  }

  if (code) {
    pushItem({ type: 'code', lang: code.lang, text: code.lines.join('\n') }, code.start);
  }
  flushText();
  if (footnotes.length > 0) {
    pushItem({ type: 'footnotes', items: footnotes }, baseOffset);
  }

  const seedCommittedItems = seed ? seed.committedItems : EMPTY_LIST;
  const seedCommittedBlocks = seed ? seed.committedBlocks : EMPTY_LIST;
  const committedItems =
    safeNewCount > 0 ? seedCommittedItems.concat(newItems.slice(0, safeNewCount)) : seedCommittedItems;
  const committedBlocks =
    safeNewCount > 0 ? seedCommittedBlocks.concat(newBlocks.slice(0, safeNewCount)) : seedCommittedBlocks;
  const blocks =
    seedCommittedBlocks.length === 0
      ? newBlocks
      : newBlocks.length === 0
        ? seedCommittedBlocks
        : seedCommittedBlocks.concat(newBlocks);
  return {
    blocks,
    safeRawPrefix: safeRawOffset > 0 ? (seed && safeRawOffset === seed.safeRawOffset ? seed.safeRawPrefix : fullNormalized.slice(0, safeRawOffset)) : '',
    safeRawOffset,
    safeFootnotes,
    committedBlocks,
    committedItems,
    tailItems: safeNewCount === 0 ? newItems : newItems.slice(safeNewCount),
  };
}

let lastLargeText = '';
let lastLargeRecord = null;
let lastSeedRecord = null;

function parseWithCache(text) {
  const raw = text ?? '';
  if (raw === lastLargeText && lastLargeRecord) {
    return lastLargeRecord;
  }

  let bestSeed = null;
  if (
    lastSeedRecord &&
    lastSeedRecord.safeRawOffset > 0 &&
    raw.length >= lastSeedRecord.safeRawOffset &&
    raw.slice(0, lastSeedRecord.safeRawOffset) === lastSeedRecord.safeRawPrefix &&
    raw.indexOf('\r', lastSeedRecord.safeRawOffset) === -1
  ) {
    bestSeed = lastSeedRecord;
  }

  const normalized = bestSeed ? raw : raw.includes('\r') ? raw.replace(/\r\n/g, '\n') : raw;

  if (!bestSeed && normalized.length <= MAX_CACHED_DOC_LEN) {
    const exactHit = blockAstCache.get(normalized) ?? blockAstPrevCache.get(normalized);
    if (exactHit !== undefined) {
      return exactHit;
    }
  }

  if (!bestSeed) {
    for (let i = incrementalRing.length - 1; i >= 0; i -= 1) {
      const rec = incrementalRing[i];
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

  const record = bestSeed
    ? parseSlice(normalized.slice(bestSeed.safeRawOffset), bestSeed, normalized)
    : parseSlice(normalized, null, normalized);

  if (normalized.length <= MAX_CACHED_DOC_LEN) {
    if (blockAstCache.size >= MAX_BLOCK_CACHE_ENTRIES) {
      blockAstPrevCache = blockAstCache;
      blockAstCache = new Map();
    }
    blockAstCache.set(normalized, record);
  }
  lastLargeText = raw;
  lastLargeRecord = record;

  if (record.safeRawOffset > 0) {
    lastSeedRecord = record;
    if (!bestSeed || record.safeRawOffset > bestSeed.safeRawOffset) {
      incrementalRing.push(record);
      if (incrementalRing.length > MAX_INCREMENTAL_RING) {
        incrementalRing.shift();
      }
    }
  }

  return record;
}

// ---------------------------------------------------------------------------
// Public Exports
// ---------------------------------------------------------------------------

/** Parses a Markdown document into block AST nodes with bounded LRU & prefix caching. */
export function parseBlocks(text) {
  return parseWithCache(text).blocks;
}

/** Alias for `parseBlocks` providing O(1) prefix-incremental block parsing. */
export function parseBlocksIncremental(text) {
  return parseWithCache(text).blocks;
}

/**
 * Splits a Markdown document into stable committed prefix blocks (reused by reference
 * identity across streaming deltas) and active tail blocks.
 */
export function splitIncrementalMarkdown(text) {
  const rec = parseWithCache(text);
  return {
    committed: rec.committedItems,
    tail: rec.tailItems,
    allBlocks: rec.blocks,
  };
}
