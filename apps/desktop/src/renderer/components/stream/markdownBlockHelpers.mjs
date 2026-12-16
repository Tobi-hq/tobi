/**
 * Pure ESM helpers for Markdown block parsing: code-fence closing checks,
 * GFM table row/alignment parsing, task list item parsing, and `<details>` blocks.
 */

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

export const FENCE_OPEN_RE = /^(`{3,}|~{3,})(.*)$/;
export const HR_LINE_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const TABLE_STOP_RE = /^(?:`{3,}|~{3,}|#{1,6}\s|>\s?)/;
const ORDERED_LIST_LINE_RE = /^([ \t]*)(\d{1,9})([.)])\s+(.*)$/;
const LIST_LINE_RE = /^([ \t]*)(?:([-*+])|(\d{1,9})([.)]))\s+(.*)$/;
const TASK_ITEM_RE = /^\[([ xX])\]\s+(.*)$/;
const TABLE_CELL_ALIGN_RE = /^:?-{1,}:?$/;
const DETAILS_OPEN_RE = /^<details(\s+open)?\s*>/i;
const DETAILS_TAG_RE = /<\/?details(?:\s+open)?\s*>/gi;
const SUMMARY_TAG_RE = /<summary>([\s\S]*?)<\/summary>/i;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Checks if a trimmed line closes an active Markdown code fence without compiling RegExp. */
export function isClosingFence(trimmed, fenceChar, fenceLen) {
  let k = 0;
  while (k < trimmed.length && trimmed[k] === fenceChar) k += 1;
  if (k < fenceLen) return false;
  for (let m = k; m < trimmed.length; m += 1) {
    const ch = trimmed[m];
    if (ch !== ' ' && ch !== '\t' && ch !== '\r') return false;
  }
  return true;
}

/** Splits a GFM table row into trimmed cell strings, unescaping `\|` even inside code spans. */
export function splitTableRow(line) {
  let s = line.trim();
  if (s.startsWith('|')) s = s.slice(1);
  if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);

  const cells = [];
  let cur = '';
  let backtickLen = 0;

  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === '\\' && i + 1 < s.length && s[i + 1] === '|') {
      cur += '|';
      i++;
      continue;
    }
    if (ch === '`') {
      let run = 1;
      while (i + run < s.length && s[i + run] === '`') run++;
      if (backtickLen === 0) backtickLen = run;
      else if (backtickLen === run) backtickLen = 0;
      cur += s.slice(i, i + run);
      i += run - 1;
      continue;
    }
    if (ch === '|' && backtickLen === 0) {
      cells.push(cur.trim());
      cur = '';
      continue;
    }
    cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

/** Parses a GFM table delimiter row into column alignments, or returns null if invalid. */
export function parseTableAlignments(line) {
  if (!line.includes('|')) return null;
  const cells = splitTableRow(line);
  if (cells.length === 0) return null;
  const alignments = [];
  for (const c of cells) {
    if (!TABLE_CELL_ALIGN_RE.test(c)) return null;
    if (c.startsWith(':') && c.endsWith(':')) alignments.push('center');
    else if (c.endsWith(':')) alignments.push('right');
    else alignments.push('left');
  }
  return alignments;
}

export function parseListItemRaw(raw, ordered) {
  if (!ordered) {
    const task = TASK_ITEM_RE.exec(raw);
    if (task) {
      return { text: task[2], checked: task[1].toLowerCase() === 'x', children: [] };
    }
  }
  return { text: raw, children: [] };
}

function findClosingDetails(lines, startIndex, openTagLen) {
  let depth = 1;
  let fenceChar = '';
  let fenceLen = 0;

  for (let j = startIndex; j < lines.length; j += 1) {
    const curLine = lines[j];
    const trimmed = curLine.trimStart();

    if (j > startIndex) {
      if (fenceChar) {
        if (isClosingFence(trimmed, fenceChar, fenceLen)) {
          fenceChar = '';
          fenceLen = 0;
        }
        continue;
      }
      const openFence = FENCE_OPEN_RE.exec(trimmed);
      if (openFence) {
        fenceChar = openFence[1][0];
        fenceLen = openFence[1].length;
        continue;
      }
    }

    DETAILS_TAG_RE.lastIndex = j === startIndex ? openTagLen : 0;
    let tm;
    while ((tm = DETAILS_TAG_RE.exec(curLine)) !== null) {
      if (tm[0].startsWith('</')) {
        depth -= 1;
        if (depth === 0) {
          return { endLine: j, closeCol: tm.index, closeTagLen: tm[0].length };
        }
      } else {
        depth += 1;
      }
    }
  }
  return null;
}

export function tryParseDetailsBlock(lines, startIndex) {
  const trimmed = lines[startIndex].trimStart();
  const leadingSpaces = lines[startIndex].length - trimmed.length;
  const openMatch = DETAILS_OPEN_RE.exec(trimmed);
  if (!openMatch) return null;

  const openTagEnd = leadingSpaces + openMatch[0].length;
  const closed = findClosingDetails(lines, startIndex, openTagEnd);
  if (!closed) return null;

  const defaultOpen = Boolean(openMatch[1]);
  let inner;
  if (closed.endLine === startIndex) {
    inner = lines[startIndex].slice(openTagEnd, closed.closeCol);
  } else {
    const parts = [];
    const firstRest = lines[startIndex].slice(openTagEnd);
    if (firstRest) parts.push(firstRest);
    for (let k = startIndex + 1; k < closed.endLine; k += 1) parts.push(lines[k]);
    const lastBefore = lines[closed.endLine].slice(0, closed.closeCol);
    if (lastBefore) parts.push(lastBefore);
    inner = parts.join('\n');
  }

  const sumMatch = SUMMARY_TAG_RE.exec(inner);
  const firstNested = DETAILS_OPEN_RE.exec(inner);
  const useSummary =
    sumMatch !== null && (firstNested === null || sumMatch.index < firstNested.index);

  const summary = useSummary ? sumMatch[1].trim() : '';
  const body = (
    useSummary
      ? inner.slice(0, sumMatch.index) + inner.slice(sumMatch.index + sumMatch[0].length)
      : inner
  ).trim();
  const trailing = lines[closed.endLine].slice(closed.closeCol + closed.closeTagLen).trim();

  return { summary, body, defaultOpen, endLine: closed.endLine, trailing };
}

/** Parses a GFM table block starting at `startIndex`, or returns `null`. */
export function tryParseTableBlock(lines, startIndex) {
  if (startIndex + 1 >= lines.length || !lines[startIndex].includes('|')) return null;
  const alignments = parseTableAlignments(lines[startIndex + 1]);
  if (!alignments) return null;
  const rawHeaders = splitTableRow(lines[startIndex]);
  if (rawHeaders.length === 0) return null;

  const colCount = alignments.length;
  const headers = Array.from({ length: colCount }, (_, idx) => rawHeaders[idx] ?? '');
  const rows = [];
  let j = startIndex + 2;
  while (j < lines.length) {
    const rowLine = lines[j];
    const rowTrimmed = rowLine.trimStart();
    if (
      rowLine.trim() === '' ||
      !rowLine.includes('|') ||
      TABLE_STOP_RE.test(rowTrimmed) ||
      HR_LINE_RE.test(rowLine)
    ) {
      break;
    }
    const cells = splitTableRow(rowLine);
    rows.push(Array.from({ length: colCount }, (_, idx) => cells[idx] ?? ''));
    j += 1;
  }
  return {
    block: { type: 'table', headers, alignments, rows },
    endLine: j - 1,
  };
}

/** Parses a list marker line with ordered-year EOF lookahead. */
export function matchListLine(lines, i, line, paraLen, listStackLen) {
  const m = LIST_LINE_RE.exec(line);
  if (!m) return null;
  const indent = m[1].replace(/\t/g, '  ').length;
  const ordered = Boolean(m[3]);
  const startNum = ordered ? Number.parseInt(m[3], 10) : undefined;

  let yearLookaheadHitEof = false;
  if (ordered && listStackLen === 0) {
    if (startNum !== 1 && paraLen > 0) return { treatAsList: false, yearLookaheadHitEof: false };
    if (startNum !== undefined && startNum >= 1000) {
      let nextIdx = i + 1;
      while (nextIdx < lines.length && lines[nextIdx].trim() === '') nextIdx += 1;
      if (nextIdx >= lines.length) {
        return { treatAsList: false, yearLookaheadHitEof: true };
      }
      const nextOrdered = ORDERED_LIST_LINE_RE.exec(lines[nextIdx]);
      if (!nextOrdered || nextOrdered[1].replace(/\t/g, '  ').length !== indent) {
        return { treatAsList: false, yearLookaheadHitEof: false };
      }
    }
  }
  return {
    treatAsList: true,
    yearLookaheadHitEof,
    indent,
    ordered,
    startNum,
    item: parseListItemRaw(m[5], ordered),
  };
}

/** Inserts a parsed list item into `listStack`, returning updated `listStart`. */
export function pushListStackItem(listStack, parsed, lineOff, curListStart, flushList) {
  const { indent, ordered, startNum, item } = parsed;
  while (listStack.length > 0 && indent < listStack[listStack.length - 1].indent) {
    listStack.pop();
  }
  const makeNode = () =>
    ordered ? { ordered: true, start: startNum, items: [item] } : { ordered: false, items: [item] };

  if (listStack.length === 0) {
    listStack.push({ indent, node: makeNode() });
    return lineOff;
  }
  const top = listStack[listStack.length - 1];
  if (indent > top.indent && top.node.items.length > 0) {
    const childNode = makeNode();
    top.node.items[top.node.items.length - 1].children.push(childNode);
    listStack.push({ indent, node: childNode });
    return curListStart;
  }
  if (top.node.ordered !== ordered) {
    if (listStack.length === 1) {
      flushList();
      listStack.push({ indent, node: makeNode() });
      return lineOff;
    }
    listStack.pop();
    const parentTop = listStack[listStack.length - 1];
    const siblingNode = makeNode();
    parentTop.node.items[parentTop.node.items.length - 1].children.push(siblingNode);
    listStack.push({ indent, node: siblingNode });
    return curListStart;
  }
  top.node.items.push(item);
  return curListStart;
}
