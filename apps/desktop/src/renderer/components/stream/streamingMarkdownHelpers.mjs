/**
 * Inline run auto-closing and GFM table line helpers for `streamingMarkdown.ts`.
 * Pure ESM (`.mjs`) so Node ESM verification scripts import `streamingMarkdown.ts` cleanly.
 */

const TABLE_SEP_RE = /^\s*\|?\s*:?-{1,}:?(?:\s*\|\s*:?-{1,}:?)*\s*\|?\s*$/;
const TRAILING_MARKER_RE = /(?:\*{1,3}|~{1,2}|`{1,2})$/;
const TRAILING_MARKER_BEFORE_RE = /[\s([{"'“‘>]/;
const PARTIAL_LINK_RE = /\[[^\]\n]+\]\(([^)\n]*)$/;
const CODE_SPAN_RE = /``[^`]*``|`[^`]*`/g;
const BOLD_STARS_RE = /\*\*/g;
const STRIKE_RE = /~~/g;
const SINGLE_STAR_RE = /\*/g;

function stripHalfWrittenTail(line) {
  return line.replace(TRAILING_MARKER_RE, (m, offset, full) => {
    const before = offset > 0 ? full[offset - 1] : '';
    if (!before || TRAILING_MARKER_BEFORE_RE.test(before)) {
      return '';
    }
    return m;
  });
}

function stripIncompleteTrailingImageOrLink(line) {
  if (!line.includes('[')) return line;

  const lastImg = line.lastIndexOf('![');
  if (lastImg >= 0) {
    const tail = line.slice(lastImg);
    const closeBracket = tail.indexOf(']');
    if (closeBracket < 0) {
      return line.slice(0, lastImg);
    }
    if (tail[closeBracket + 1] === '(') {
      let depth = 0;
      let closed = false;
      for (let i = closeBracket + 1; i < tail.length; i += 1) {
        if (tail[i] === '(') depth += 1;
        else if (tail[i] === ')') {
          depth -= 1;
          if (depth === 0) {
            closed = true;
            break;
          }
        }
      }
      if (!closed) {
        return line.slice(0, lastImg);
      }
    }
  }

  const partialLinkMatch = PARTIAL_LINK_RE.exec(line);
  if (partialLinkMatch) {
    const parenTail = partialLinkMatch[0];
    let depth = 0;
    const parenIdx = parenTail.indexOf('](') + 1;
    for (let i = parenIdx; i < parenTail.length; i += 1) {
      if (parenTail[i] === '(') depth += 1;
      else if (parenTail[i] === ')') depth -= 1;
    }
    if (depth > 0) {
      return line.slice(0, partialLinkMatch.index);
    }
  }

  return line;
}

/** Auto-closes incomplete trailing inline code, bold, strike, or italic runs while streaming. */
export function autoCloseInlineRuns(text) {
  let out = stripIncompleteTrailingImageOrLink(text);
  out = stripHalfWrittenTail(out);
  if (!out.includes('`') && !out.includes('*') && !out.includes('~')) {
    return out;
  }

  let inSingleCode = false;
  let inDoubleCode = false;
  if (out.includes('`')) {
    for (let i = 0; i < out.length; i += 1) {
      if (out[i] === '`') {
        if (out[i + 1] === '`' && !inSingleCode) {
          inDoubleCode = !inDoubleCode;
          i += 1;
        } else if (!inDoubleCode) {
          inSingleCode = !inSingleCode;
        }
      }
    }
    if (inDoubleCode) out += '``';
    else if (inSingleCode) out += '`';
  }

  const outsideCode = out.includes('`') ? out.replace(CODE_SPAN_RE, '') : out;
  if (outsideCode.includes('**')) {
    const boldStars = (outsideCode.match(BOLD_STARS_RE) ?? []).length;
    if (boldStars % 2 === 1) out += '**';
  }
  if (outsideCode.includes('~~')) {
    const strikeCount = (outsideCode.match(STRIKE_RE) ?? []).length;
    if (strikeCount % 2 === 1) out += '~~';
  }
  if (outsideCode.includes('*')) {
    const strippedBold = outsideCode.includes('**')
      ? outsideCode.replace(BOLD_STARS_RE, '')
      : outsideCode;
    const singleStarCount = (strippedBold.match(SINGLE_STAR_RE) ?? []).length;
    if (singleStarCount % 2 === 1) out += '*';
  }
  return out;
}

/** Counts pipe-delimited table columns in a GFM Markdown table line. */
export function countPipeCols(line) {
  let s = line.trim();
  if (s.startsWith('|')) s = s.slice(1);
  if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);
  return s ? s.split('|').length : 0;
}

/** Checks if a line is a complete GFM table alignment separator row. */
export function isCompleteSepRow(line) {
  return line.includes('|') && TABLE_SEP_RE.test(line);
}
