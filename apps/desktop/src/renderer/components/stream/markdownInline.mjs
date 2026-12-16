/**
 * Single-pass inline Markdown scanner with bounded LRU AST caching.
 *
 * Pure ESM (`.mjs`) with sticky (`/y`) regexes and line-scoped failure horizons
 * to avoid substring slicing and quadratic backtracking on unmatched delimiters.
 */
import {
  findBalancedStrikeClose,
  findClosingBackticks,
  findEmphasisClose,
  splitTrailingUrlPunct,
  stripCodeSpanPadding,
  tryParseLinkOrImage,
} from './markdownInlineScanners.mjs';

export { splitTrailingUrlPunct };

// ---------------------------------------------------------------------------
// Constants & Sticky Matchers
// ---------------------------------------------------------------------------

const MAX_INLINE_CACHE_ENTRIES = 2048;
const MAX_CACHED_INLINE_LEN = 8192;
const FAST_SLOTS = 2048;
const fastInlineKeys = new Array(FAST_SLOTS);
const fastInlineVals = new Array(FAST_SLOTS);

function inlineSlot(text) {
  const len = text.length;
  const h =
    Math.imul(len ^ text.charCodeAt(0), 0x9e3779b1) ^
    (text.charCodeAt(len >> 1) << 7) ^
    (text.charCodeAt(len - 1) << 13);
  return h >>> 21;
}

function hasInlineTrigger(text) {
  for (let i = 0; i < text.length; i += 1) {
    const c = text.charCodeAt(i);
    if (
      c === 42 || // *
      c === 95 || // _
      c === 96 || // `
      c === 126 || // ~
      c === 91 || // [
      c === 92 || // \
      c === 60 || // <
      c === 33 || // !
      c === 104 || // h (http/https)
      c === 72 // H
    ) {
      return true;
    }
  }
  return false;
}

const ESCAPABLE_RE = /[\\`*_{}[\]()#+\-.!~|<>]/;
const AUTOLINK_STICKY_RE = /<(https?:\/\/[^>\s]+)>/y;
const EMAIL_AUTOLINK_STICKY_RE = /<([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})>/y;
const KBD_STICKY_RE = /<kbd>([^<\n]+)<\/kbd>/iy;
const FOOTNOTE_REF_STICKY_RE = /\[\^([^\]\s]+)\]/y;
const BARE_URL_STICKY_RE = /https?:\/\/[^\s<>"'`]+/y;
const HTTP_PREFIX_STICKY_RE = /https?:\/\//iy;

let inlineAstCache = new Map();
let inlineAstPrevCache = new Map();

function execSticky(re, text, index) {
  re.lastIndex = index;
  return re.exec(text);
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/**
 * Parses inline Markdown tokens (escapes, code spans, links/images, emphasis,
 * strikethrough, footnotes, autolinks, kbd, bare URLs) in a single pass with
 * bounded two-generation LRU AST caching at depth 0 (zero Map mutations on hits).
 */
export function parseInline(text, depth = 0) {
  if (!text) return [];
  if (depth > 10) return [{ type: 'text', value: text, offset: 0 }];

  const useCache = depth === 0 && text.length <= MAX_CACHED_INLINE_LEN;
  let fastSlot = -1;
  if (useCache) {
    fastSlot = inlineSlot(text);
    if (fastInlineKeys[fastSlot] === text) {
      return fastInlineVals[fastSlot];
    }
    let hit = inlineAstCache.get(text);
    if (hit === undefined && inlineAstPrevCache.size > 0) {
      hit = inlineAstPrevCache.get(text);
    }
    if (hit !== undefined) {
      fastInlineKeys[fastSlot] = text;
      fastInlineVals[fastSlot] = hit;
      return hit;
    }
  }

  if (!hasInlineTrigger(text)) {
    const plain = [{ type: 'text', value: text, offset: 0 }];
    if (useCache) {
      if (inlineAstCache.size >= MAX_INLINE_CACHE_ENTRIES) {
        inlineAstPrevCache = inlineAstCache;
        inlineAstCache = new Map();
      }
      inlineAstCache.set(text, plain);
      fastInlineKeys[fastSlot] = text;
      fastInlineVals[fastSlot] = plain;
    }
    return plain;
  }

  const nodes = [];
  const pushText = (value, offset) => {
    if (!value) return;
    const prev = nodes[nodes.length - 1];
    if (prev && prev.type === 'text') {
      prev.value += value;
    } else {
      nodes.push({ type: 'text', value, offset });
    }
  };

  let failedBacktickLens = null;
  let noStrikeUntil = -1;
  let noEmph3Until = -1;
  let noEmph2Until = -1;
  let noEmph1Until = -1;
  let linkCheckLineEnd = -1;
  let nextLinkBracketParen = -1;

  const hasPotentialLinkOnLine = (idx) => {
    if (idx >= linkCheckLineEnd) {
      const nl = text.indexOf('\n', idx);
      linkCheckLineEnd = nl >= 0 ? nl : text.length;
      nextLinkBracketParen = text.indexOf('](', idx);
    } else if (nextLinkBracketParen >= 0 && nextLinkBracketParen < idx) {
      nextLinkBracketParen = text.indexOf('](', idx);
    }
    return nextLinkBracketParen >= 0 && nextLinkBracketParen < linkCheckLineEnd;
  };

  let i = 0;
  const len = text.length;
  while (i < len) {
    const ch = text[i];

    if (
      ch !== '\\' &&
      ch !== '`' &&
      ch !== '!' &&
      ch !== '[' &&
      ch !== '~' &&
      ch !== '*' &&
      ch !== '<' &&
      ch !== 'h' &&
      ch !== 'H'
    ) {
      const plainStart = i;
      i += 1;
      while (i < len) {
        const c = text[i];
        if (
          c === '\\' ||
          c === '`' ||
          c === '!' ||
          c === '[' ||
          c === '~' ||
          c === '*' ||
          c === '<' ||
          c === 'h' ||
          c === 'H'
        ) {
          break;
        }
        i += 1;
      }
      pushText(text.slice(plainStart, i), plainStart);
      continue;
    }

    if (ch === '\\' && i + 1 < len && ESCAPABLE_RE.test(text[i + 1])) {
      pushText(text[i + 1], i);
      i += 2;
      continue;
    }

    if (ch === '`') {
      let run = 1;
      while (i + run < len && text[i + run] === '`') run += 1;
      if (!failedBacktickLens?.has(run)) {
        const closeIdx = findClosingBackticks(text, i + run, run);
        if (closeIdx >= 0) {
          const innerRaw = text.slice(i + run, closeIdx);
          if (!innerRaw.includes('\n')) {
            nodes.push({
              type: 'code',
              value: stripCodeSpanPadding(innerRaw),
              backticks: run,
              offset: i,
            });
            i = closeIdx + run;
            continue;
          }
        } else {
          if (!failedBacktickLens) failedBacktickLens = new Set();
          failedBacktickLens.add(run);
        }
      }
      pushText(text.slice(i, i + run), i);
      i += run;
      continue;
    }

    if (ch === '!' && text[i + 1] === '[' && hasPotentialLinkOnLine(i)) {
      const parsed = tryParseLinkOrImage(text, i, depth, parseInline);
      if (parsed) {
        nodes.push(parsed.node);
        i = parsed.end;
        continue;
      }
    }

    if (ch === '[') {
      const fnMatch = execSticky(FOOTNOTE_REF_STICKY_RE, text, i);
      if (fnMatch) {
        nodes.push({ type: 'footnote_ref', id: fnMatch[1], offset: i });
        i += fnMatch[0].length;
        continue;
      }
      if (hasPotentialLinkOnLine(i)) {
        const parsed = tryParseLinkOrImage(text, i, depth, parseInline);
        if (parsed) {
          nodes.push(parsed.node);
          i = parsed.end;
          continue;
        }
      }
    }

    if (ch === '~' && text[i + 1] === '~') {
      if (i >= noStrikeUntil) {
        const res = findBalancedStrikeClose(text, i);
        if (res.closeIdx > i + 2) {
          const rawInner = text.slice(i + 2, res.closeIdx);
          nodes.push({
            type: 'strike',
            children: parseInline(rawInner, depth + 1),
            rawInner,
            offset: i,
          });
          i = res.closeIdx + 2;
          continue;
        }
        if (!res.sawPotentialCloser && res.lineEnd >= 0) {
          noStrikeUntil = res.lineEnd;
        }
      }
      pushText('~~', i);
      i += 2;
      continue;
    }

    if (ch === '*') {
      if (text.startsWith('***', i) && i >= noEmph3Until) {
        const res = findEmphasisClose(text, i, '***');
        if (res.closeIdx > i + 3) {
          const rawInner = text.slice(i + 3, res.closeIdx);
          nodes.push({
            type: 'bold_italic',
            children: parseInline(rawInner, depth + 1),
            rawInner,
            offset: i,
          });
          i = res.closeIdx + 3;
          continue;
        }
        if (!res.sawPotentialCloser && res.lineEnd >= 0) noEmph3Until = res.lineEnd;
      }
      if (text.startsWith('**', i) && i >= noEmph2Until) {
        const res = findEmphasisClose(text, i, '**');
        if (res.closeIdx > i + 2) {
          const rawInner = text.slice(i + 2, res.closeIdx);
          nodes.push({
            type: 'bold',
            children: parseInline(rawInner, depth + 1),
            rawInner,
            offset: i,
          });
          i = res.closeIdx + 2;
          continue;
        }
        if (!res.sawPotentialCloser && res.lineEnd >= 0) noEmph2Until = res.lineEnd;
      }
      if (i >= noEmph1Until) {
        const res = findEmphasisClose(text, i, '*');
        if (res.closeIdx > i + 1) {
          const rawInner = text.slice(i + 1, res.closeIdx);
          nodes.push({
            type: 'italic',
            children: parseInline(rawInner, depth + 1),
            rawInner,
            offset: i,
          });
          i = res.closeIdx + 1;
          continue;
        }
        if (!res.sawPotentialCloser && res.lineEnd >= 0) noEmph1Until = res.lineEnd;
      }
      let starRun = 1;
      while (i + starRun < len && text[i + starRun] === '*') starRun += 1;
      pushText(text.slice(i, i + starRun), i);
      i += starRun;
      continue;
    }

    if (ch === '<') {
      const al = execSticky(AUTOLINK_STICKY_RE, text, i);
      if (al) {
        nodes.push({ type: 'autolink', url: al[1], offset: i });
        i += al[0].length;
        continue;
      }
      const em = execSticky(EMAIL_AUTOLINK_STICKY_RE, text, i);
      if (em) {
        nodes.push({ type: 'email', email: em[1], offset: i });
        i += em[0].length;
        continue;
      }
      const kb = execSticky(KBD_STICKY_RE, text, i);
      if (kb) {
        nodes.push({ type: 'kbd', value: kb[1], offset: i });
        i += kb[0].length;
        continue;
      }
    }

    if ((ch === 'h' || ch === 'H') && execSticky(HTTP_PREFIX_STICKY_RE, text, i)) {
      const bm = execSticky(BARE_URL_STICKY_RE, text, i);
      if (bm) {
        const { url, trailing } = splitTrailingUrlPunct(bm[0]);
        if (url.length > 'https://'.length) {
          nodes.push({ type: 'bare_url', url, trailing, offset: i });
          i += bm[0].length;
          continue;
        }
      }
    }

    pushText(ch, i);
    i += 1;
  }

  if (useCache) {
    if (inlineAstCache.size >= MAX_INLINE_CACHE_ENTRIES) {
      inlineAstPrevCache = inlineAstCache;
      inlineAstCache = new Map();
    }
    inlineAstCache.set(text, nodes);
    fastInlineKeys[fastSlot] = text;
    fastInlineVals[fastSlot] = nodes;
  }

  return nodes;
}
