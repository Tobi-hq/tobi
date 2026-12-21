/**
 * Delimiter, link/image, strikethrough, and emphasis scanners for `markdownInline.mjs`.
 *
 * Pure ESM (`.mjs`) with balanced delimiter tracking and line-scoped failure
 * info to prevent quadratic rescanning on unmatched markers.
 */

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const ASCII_WORD_RE = /[A-Za-z0-9]/;
const WS_RE = /\s/;
const NON_SPACE_RE = /[^ ]/;
const TRAILING_URL_PUNCT_RE = /[.,;:!?。，；：！？\]}】]/;

// ---------------------------------------------------------------------------
// Backtick & URL Helpers
// ---------------------------------------------------------------------------

export function stripCodeSpanPadding(raw) {
  if (raw.length >= 2 && raw.startsWith(' ') && raw.endsWith(' ') && NON_SPACE_RE.test(raw)) {
    return raw.slice(1, -1);
  }
  return raw;
}

/**
 * Splits trailing sentence/bracket punctuation from a bare URL while preserving
 * balanced parentheses inside URLs (e.g. Wikipedia links).
 */
export function splitTrailingUrlPunct(rawUrl) {
  let url = rawUrl;
  let trailing = '';
  while (url.length > 0) {
    const last = url[url.length - 1];
    if (TRAILING_URL_PUNCT_RE.test(last)) {
      trailing = last + trailing;
      url = url.slice(0, -1);
    } else if (last === ')' || last === '）') {
      const openCh = last === ')' ? '(' : '（';
      let opens = 0;
      let closes = 0;
      for (const c of url) {
        if (c === openCh) opens += 1;
        else if (c === last) closes += 1;
      }
      if (closes > opens) {
        trailing = last + trailing;
        url = url.slice(0, -1);
      } else {
        break;
      }
    } else {
      break;
    }
  }
  return { url, trailing };
}

export function findClosingBackticks(text, start, runLen) {
  let i = start;
  while (i < text.length) {
    const idx = text.indexOf('`', i);
    if (idx < 0) return -1;
    let run = 1;
    while (idx + run < text.length && text[idx + run] === '`') run += 1;
    if (run === runLen) return idx;
    i = idx + run;
  }
  return -1;
}

export function skipCodeSpanEnd(text, start) {
  let run = 1;
  while (start + run < text.length && text[start + run] === '`') run += 1;
  const close = findClosingBackticks(text, start + run, run);
  return close >= 0 ? close + run : start + run;
}

// ---------------------------------------------------------------------------
// Link, Image, Strike & Emphasis Scanners
// ---------------------------------------------------------------------------

export function tryParseLinkOrImage(text, start, depth, parseInlineFn) {
  const isImage = text[start] === '!' && text[start + 1] === '[';
  if (!isImage && text[start] !== '[') return null;
  const labelStart = isImage ? start + 2 : start + 1;
  if (!isImage && text[labelStart] === '^') return null;

  let j = labelStart;
  let bracketDepth = 1;
  while (j < text.length && bracketDepth > 0) {
    const ch = text[j];
    if (ch === '\n') return null;
    if (ch === '\\' && j + 1 < text.length) {
      j += 2;
      continue;
    }
    if (ch === '`') {
      j = skipCodeSpanEnd(text, j);
      continue;
    }
    if (ch === '[') bracketDepth += 1;
    else if (ch === ']') {
      bracketDepth -= 1;
      if (bracketDepth === 0) break;
    }
    j += 1;
  }
  if (bracketDepth !== 0) return null;
  const labelEnd = j;
  if (text[labelEnd + 1] !== '(') return null;

  const rawLabel = text.slice(labelStart, labelEnd);
  if (!isImage && !rawLabel) return null;

  let k = labelEnd + 2;
  while (k < text.length && (text[k] === ' ' || text[k] === '\t')) k += 1;

  if (
    !isImage &&
    (text.startsWith('term:', k) || text.startsWith('glossary:', k))
  ) {
    const prefixLen = text.startsWith('term:', k) ? 5 : 9;
    let m = k + prefixLen;
    let parenDepth = 0;
    while (m < text.length) {
      const ch = text[m];
      if (ch === '\n') return null;
      if (ch === '\\' && m + 1 < text.length) {
        m += 2;
        continue;
      }
      if (ch === '(') parenDepth += 1;
      else if (ch === ')') {
        if (parenDepth === 0) break;
        parenDepth -= 1;
      }
      m += 1;
    }
    if (parenDepth !== 0 || text[m] !== ')') return null;
    const explanation = text
      .slice(k + prefixLen, m)
      .replace(/\\([\\()])/g, '$1')
      .trim();
    if (!explanation) return null;
    return {
      node: {
        type: 'glossary',
        term: rawLabel,
        explanation,
        children: parseInlineFn(rawLabel, depth + 1),
        rawLabel,
        offset: start,
      },
      end: m + 1,
    };
  }

  let rawUrl = '';
  if (text[k] === '<') {
    k += 1;
    const urlStart = k;
    let foundGt = false;
    while (k < text.length) {
      const ch = text[k];
      if (ch === '\n' || ch === '<') return null;
      if (ch === '\\' && k + 1 < text.length) {
        k += 2;
        continue;
      }
      if (ch === '>') {
        foundGt = true;
        break;
      }
      k += 1;
    }
    if (!foundGt) return null;
    rawUrl = text.slice(urlStart, k).replace(/\\([\\<>()])/g, '$1').trim();
    k += 1;
  } else {
    const urlStart = k;
    let parenDepth = 0;
    while (k < text.length) {
      const ch = text[k];
      if (ch === '\n') return null;
      if (ch === '\\' && k + 1 < text.length) {
        k += 2;
        continue;
      }
      if (ch === ' ' || ch === '\t') break;
      if (ch === '(') parenDepth += 1;
      else if (ch === ')') {
        if (parenDepth === 0) break;
        parenDepth -= 1;
      }
      k += 1;
    }
    if (parenDepth !== 0) return null;
    rawUrl = text.slice(urlStart, k).replace(/\\([\\()])/g, '$1');
  }

  if (!rawUrl) return null;
  while (k < text.length && (text[k] === ' ' || text[k] === '\t')) k += 1;

  let title;
  if (text[k] === '"' || text[k] === "'") {
    const quote = text[k];
    k += 1;
    const titleStart = k;
    let foundQuote = false;
    while (k < text.length) {
      const ch = text[k];
      if (ch === '\n') return null;
      if (ch === '\\' && k + 1 < text.length) {
        k += 2;
        continue;
      }
      if (ch === quote) {
        foundQuote = true;
        break;
      }
      k += 1;
    }
    if (!foundQuote) return null;
    title = text.slice(titleStart, k);
    k += 1;
    while (k < text.length && (text[k] === ' ' || text[k] === '\t')) k += 1;
  }

  if (text[k] !== ')') return null;

  if (isImage) {
    return {
      node: { type: 'image', src: rawUrl, alt: rawLabel, title, offset: start },
      end: k + 1,
    };
  }
  return {
    node: {
      type: 'link',
      url: rawUrl,
      title,
      children: parseInlineFn(rawLabel, depth + 1),
      rawLabel,
      offset: start,
    },
    end: k + 1,
  };
}

export function findBalancedStrikeClose(text, start) {
  const afterOpen = text[start + 2] ?? '';
  if (!afterOpen || WS_RE.test(afterOpen) || text.slice(start + 2, start + 4) === '~~') {
    return { closeIdx: -1, lineEnd: -1, sawPotentialCloser: true };
  }

  let nested = 0;
  let sawPotentialCloser = false;
  let j = start + 2;
  while (j < text.length) {
    const ch = text[j];
    if (ch === '\n') return { closeIdx: -1, lineEnd: j, sawPotentialCloser };
    if (ch === '\\' && j + 1 < text.length) {
      j += 2;
      continue;
    }
    if (ch === '`') {
      j = skipCodeSpanEnd(text, j);
      continue;
    }
    if (ch === '~' && text[j + 1] === '~') {
      const before = j > 0 ? text[j - 1] : '';
      const after = text[j + 2] ?? '';
      const beforeWs = !before || WS_RE.test(before);
      const afterWs = !after || WS_RE.test(after);
      if (!beforeWs) sawPotentialCloser = true;
      if (!afterWs && beforeWs) {
        nested += 1;
      } else if (!beforeWs) {
        if (nested === 0) return { closeIdx: j, lineEnd: j, sawPotentialCloser: true };
        if (afterWs) nested -= 1;
      }
      j += 2;
      continue;
    }
    j += 1;
  }
  return { closeIdx: -1, lineEnd: text.length, sawPotentialCloser };
}

export function findEmphasisClose(text, start, marker) {
  const len = marker.length;
  const beforeOpen = start > 0 ? text[start - 1] : '';
  const afterOpen = text[start + len] ?? '';
  if (!afterOpen || WS_RE.test(afterOpen)) {
    return { closeIdx: -1, lineEnd: -1, sawPotentialCloser: true };
  }
  if (len === 1 && text[start + 1] === '*') {
    return { closeIdx: -1, lineEnd: -1, sawPotentialCloser: true };
  }

  let nested = 0;
  let sawPotentialCloser = false;
  let j = start + len;
  while (j < text.length) {
    const ch = text[j];
    if (ch === '\n') return { closeIdx: -1, lineEnd: j, sawPotentialCloser };
    if (ch === '\\' && j + 1 < text.length) {
      j += 2;
      continue;
    }
    if (ch === '`') {
      j = skipCodeSpanEnd(text, j);
      continue;
    }
    if (len === 3 && text.startsWith('***', j)) {
      const before = text[j - 1] ?? '';
      if (before && !WS_RE.test(before)) return { closeIdx: j, lineEnd: j, sawPotentialCloser: true };
      j += 3;
      continue;
    }
    if (len === 2 && text.startsWith('**', j) && text[j + 2] !== '*') {
      const before = text[j - 1] ?? '';
      const after = text[j + 2] ?? '';
      const beforeWs = !before || WS_RE.test(before);
      const afterWs = !after || WS_RE.test(after);
      if (!beforeWs) sawPotentialCloser = true;
      if (!afterWs && beforeWs) {
        nested += 1;
      } else if (!beforeWs) {
        if (nested === 0) return { closeIdx: j, lineEnd: j, sawPotentialCloser: true };
        if (afterWs) nested -= 1;
      }
      j += 2;
      continue;
    }
    if (len === 1 && ch === '*') {
      let run = 1;
      while (j + run < text.length && text[j + run] === '*') run += 1;
      if (run === 1) {
        const before = text[j - 1] ?? '';
        const after = text[j + 1] ?? '';
        const beforeWs = !before || WS_RE.test(before);
        const afterWs = !after || WS_RE.test(after);
        if (!beforeWs) sawPotentialCloser = true;
        if (!afterWs && beforeWs) {
          nested += 1;
        } else if (!beforeWs) {
          if (nested === 0) {
            const openIntraword =
              ASCII_WORD_RE.test(beforeOpen) && ASCII_WORD_RE.test(afterOpen);
            const closeIntraword =
              ASCII_WORD_RE.test(before) && ASCII_WORD_RE.test(after);
            if (openIntraword || closeIntraword) {
              return { closeIdx: -1, lineEnd: -1, sawPotentialCloser: true };
            }
            return { closeIdx: j, lineEnd: j, sawPotentialCloser: true };
          }
          if (afterWs) nested -= 1;
        }
      }
      j += run;
      continue;
    }
    j += 1;
  }
  return { closeIdx: -1, lineEnd: text.length, sawPotentialCloser };
}
