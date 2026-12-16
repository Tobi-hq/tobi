/**
 * Pure TypeScript helper for normalizing benign GitHub-flavored README HTML into
 * safe Markdown and resolving relative workspace image/document paths.
 *
 * Zero DOM, zero `dangerouslySetInnerHTML`, zero Node imports.
 */

const ENTITY_MAP: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&apos;': "'",
  '&nbsp;': ' ',
  '&mdash;': '—',
  '&ndash;': '–',
  '&middot;': '·',
  '&copy;': '©',
};

function decodeEntities(text: string): string {
  return text.replace(
    /&(?:amp|lt|gt|quot|#39|apos|nbsp|mdash|ndash|middot|copy);/g,
    (m) => ENTITY_MAP[m] ?? m,
  );
}

function readAttr(attrs: string, name: string): string {
  const re = new RegExp(`(?:^|\\s)${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i');
  const m = re.exec(attrs);
  if (!m) return '';
  return (m[1] ?? m[2] ?? m[3] ?? '').trim();
}

function isSafeLinkHref(href: string): boolean {
  const clean = href.trim().toLowerCase();
  if (!clean) return false;
  if (
    clean.startsWith('javascript:') ||
    clean.startsWith('vbscript:') ||
    clean.startsWith('data:')
  ) {
    return false;
  }
  return true;
}

function isSafeImageSrc(src: string): boolean {
  const clean = src.trim().toLowerCase();
  if (!clean) return false;
  if (clean.startsWith('javascript:') || clean.startsWith('vbscript:')) return false;
  if (clean.startsWith('data:') && !clean.startsWith('data:image/')) return false;
  return true;
}

function normalizeInlineHtmlChunk(chunk: string, isDark: boolean): string {
  let out = chunk;

  // <picture>...</picture>: select matching prefers-color-scheme source or fallback <img>
  out = out.replace(/<picture\b[^>]*>([\s\S]*?)<\/picture>/gi, (_full, inner: string) => {
    const sources: Array<{ media: string; srcset: string }> = [];
    inner.replace(/<source\b([^>]*)\/?>/gi, (_sFull, attrs: string) => {
      const media = readAttr(attrs, 'media').toLowerCase();
      const rawSrcset = readAttr(attrs, 'srcset');
      const srcset = rawSrcset.split(',')[0]?.trim().split(/\s+/)[0] ?? '';
      if (srcset) sources.push({ media, srcset });
      return '';
    });

    let imgSrc = '';
    let imgAlt = '';
    inner.replace(/<img\b([^>]*)\/?>/i, (_iFull, attrs: string) => {
      imgSrc = readAttr(attrs, 'src');
      imgAlt = decodeEntities(readAttr(attrs, 'alt') || readAttr(attrs, 'title'));
      return '';
    });

    const preferred = sources.find((s) =>
      isDark ? s.media.includes('dark') : s.media.includes('light'),
    );
    const chosen = preferred?.srcset || imgSrc || sources[0]?.srcset || '';
    if (!chosen || !isSafeImageSrc(chosen)) return '';
    return `\n\n![${imgAlt}](${chosen})\n\n`;
  });

  // Standalone <img ... />
  out = out.replace(/<img\b([^>]*)\/?>/gi, (full, attrs: string) => {
    const src = readAttr(attrs, 'src');
    if (!src || !isSafeImageSrc(src)) return full;
    const alt = decodeEntities(readAttr(attrs, 'alt') || readAttr(attrs, 'title'));
    return `![${alt}](${src})`;
  });

  // Headings <h1>..<h6>
  out = out.replace(/<h([1-6])\b[^>]*>([\s\S]*?)<\/h\1>/gi, (_m, lvl: string, inner: string) => {
    const clean = inner.replace(/\s*\n\s*/g, ' ').trim();
    return `\n\n${'#'.repeat(Number(lvl))} ${clean}\n\n`;
  });

  // Links <a href="...">text</a>
  out = out.replace(/<a\b([^>]*)>([\s\S]*?)<\/a>/gi, (full, attrs: string, inner: string) => {
    const href = readAttr(attrs, 'href');
    if (!href || !isSafeLinkHref(href)) return inner.trim() || full;
    const label = inner.replace(/\s*\n\s*/g, ' ').trim() || href;
    return `[${label}](${href})`;
  });

  // Inline emphasis & code
  out = out.replace(/<(strong|b)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_m, _t, inner: string) => {
    const trimmed = inner.trim();
    return trimmed ? `**${trimmed}**` : '';
  });
  out = out.replace(/<(em|i)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_m, _t, inner: string) => {
    const trimmed = inner.trim();
    return trimmed ? `*${trimmed}*` : '';
  });
  out = out.replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, (_m, inner: string) => {
    const trimmed = decodeEntities(inner.trim());
    return trimmed ? `\`${trimmed}\`` : '';
  });

  // Line breaks & horizontal rules
  out = out.replace(/<br\s*\/?>/gi, '  \n');
  out = out.replace(/<hr\s*\/?>/gi, '\n\n---\n\n');

  // Structural container wrappers
  out = out.replace(/<\/?(?:div|center|p|section|header|footer|figure|figcaption)\b[^>]*>/gi, '\n\n');

  // Collapse excess horizontal indentation created inside centered/indented HTML blocks
  out = out
    .split('\n')
    .map((line) => line.replace(/^[ \t]{2,}(?![-*+] |\d+[.)] )/, ''))
    .join('\n');

  // Decode entities outside code spans
  out = decodeEntities(out);

  // Tidy excessive blank lines
  out = out.replace(/\n{3,}/g, '\n\n');
  return out;
}

function normalizeOutsideBackticks(segment: string, isDark: boolean): string {
  // Preserve inline backtick code spans verbatim while normalizing surrounding text
  const parts: string[] = [];
  let i = 0;
  let plainStart = 0;

  while (i < segment.length) {
    if (segment[i] === '`') {
      let run = 1;
      while (i + run < segment.length && segment[i + run] === '`') run++;
      const fence = '`'.repeat(run);
      const closeIdx = segment.indexOf(fence, i + run);
      if (closeIdx >= 0) {
        if (i > plainStart) {
          parts.push(normalizeInlineHtmlChunk(segment.slice(plainStart, i), isDark));
        }
        parts.push(segment.slice(i, closeIdx + run));
        i = closeIdx + run;
        plainStart = i;
        continue;
      }
      i += run;
      continue;
    }
    i++;
  }

  if (plainStart < segment.length) {
    parts.push(normalizeInlineHtmlChunk(segment.slice(plainStart), isDark));
  }
  return parts.join('');
}

/**
 * Normalize benign GitHub-flavored README HTML tags and HTML entities into
 * standard Markdown while leaving fenced code blocks, inline code spans, and
 * untrusted tags (`<script>`, `<iframe>`, etc.) untouched.
 */
export function normalizeMarkdownDocument(raw: string, isDark: boolean): string {
  const normalizedNewlines = raw.replace(/\r\n/g, '\n');
  const lines = normalizedNewlines.split('\n');
  const outChunks: string[] = [];
  let plainLines: string[] = [];
  let fenceChar = '';
  let fenceLen = 0;
  let codeLines: string[] = [];

  for (const line of lines) {
    const trimmed = line.trimStart();
    if (!fenceChar) {
      const m = /^(`{3,}|~{3,})/.exec(trimmed);
      if (m) {
        if (plainLines.length > 0) {
          outChunks.push(normalizeOutsideBackticks(plainLines.join('\n'), isDark));
          plainLines = [];
        }
        fenceChar = m[1][0];
        fenceLen = m[1].length;
        codeLines = [line];
        continue;
      }
      plainLines.push(line);
    } else {
      codeLines.push(line);
      const closeRe = new RegExp(`^${fenceChar}{${fenceLen},}\\s*$`);
      if (closeRe.test(trimmed)) {
        outChunks.push(codeLines.join('\n'));
        fenceChar = '';
        fenceLen = 0;
        codeLines = [];
      }
    }
  }

  if (codeLines.length > 0) {
    outChunks.push(codeLines.join('\n'));
  }
  if (plainLines.length > 0) {
    outChunks.push(normalizeOutsideBackticks(plainLines.join('\n'), isDark));
  }

  return outChunks.join('\n').replace(/^\n+/, '').replace(/\n{3,}/g, '\n\n');
}

/** Extract unique relative image `src` targets from Markdown image syntax `![alt](src)`. */
export function extractRelativeImagePaths(markdown: string): string[] {
  const seen = new Set<string>();
  const re = /!\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(markdown)) !== null) {
    const rawTarget = m[1]?.trim() ?? '';
    if (!rawTarget) continue;
    const low = rawTarget.toLowerCase();
    if (
      low.startsWith('http://') ||
      low.startsWith('https://') ||
      low.startsWith('data:') ||
      low.startsWith('#') ||
      low.startsWith('/') ||
      /^[a-z]+:/i.test(rawTarget)
    ) {
      continue;
    }
    seen.add(rawTarget);
  }
  return Array.from(seen);
}

/** Resolve `relTarget` relative to `baseFilePath` without escaping the workspace root. */
export function resolveRelativeWorkspacePath(baseFilePath: string, relTarget: string): string | null {
  const cleanTarget = relTarget.trim().split('#')[0]?.split('?')[0] ?? '';
  if (!cleanTarget || cleanTarget.startsWith('/') || /^[a-zA-Z]+:/.test(cleanTarget)) {
    return null;
  }
  const cleanBase = baseFilePath.replace(/\\/g, '/').replace(/^\/+/, '');
  const lastSlash = cleanBase.lastIndexOf('/');
  const baseParts = lastSlash >= 0 ? cleanBase.slice(0, lastSlash).split('/').filter(Boolean) : [];
  const relParts = cleanTarget.replace(/\\/g, '/').split('/').filter(Boolean);

  const stack = [...baseParts];
  for (const part of relParts) {
    if (part === '.') continue;
    if (part === '..') {
      if (stack.length === 0) return null;
      stack.pop();
      continue;
    }
    stack.push(part);
  }
  return stack.length > 0 ? stack.join('/') : null;
}

const IMAGE_MIME_MAP: Record<string, string> = {
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
};

/** Return the MIME type for a workspace image path, or null if unsupported. */
export function mimeForImagePath(filePath: string): string | null {
  const clean = filePath.trim().split('#')[0]?.split('?')[0]?.toLowerCase() ?? '';
  const dot = clean.lastIndexOf('.');
  if (dot < 0) return null;
  return IMAGE_MIME_MAP[clean.slice(dot)] ?? null;
}

/** Parse leading YAML frontmatter (`--- ... ---`) into display entries + remaining Markdown body. */
export function extractYamlFrontmatter(raw: string): {
  entries: Array<{ key: string; value: string }>;
  body: string;
} {
  const clean = raw.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
  const m = /^---\n([\s\S]*?)\n---(?:\n+|$)/.exec(clean);
  if (!m) return { entries: [], body: raw };

  const yamlBlock = m[1];
  const entries: Array<{ key: string; value: string }> = [];
  let curKey = '';
  let curLines: string[] = [];

  const flush = () => {
    if (!curKey) return;
    const joined = curLines.join(' ').trim().replace(/^["']|["']$/g, '');
    if (joined) entries.push({ key: curKey, value: joined });
    curKey = '';
    curLines = [];
  };

  for (const line of yamlBlock.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    if (/^\s+/.test(line) && curKey) {
      curLines.push(trimmed);
      continue;
    }
    const kv = /^([A-Za-z0-9_.-]+)\s*:\s*(.*)$/.exec(line);
    if (kv) {
      flush();
      curKey = kv[1].trim();
      const rhs = kv[2].trim();
      if (rhs && rhs !== '|' && rhs !== '>') {
        curLines.push(rhs);
      }
    } else if (curKey) {
      curLines.push(trimmed);
    }
  }
  flush();

  if (entries.length === 0) return { entries: [], body: raw };
  return { entries, body: clean.slice(m[0].length) };
}
