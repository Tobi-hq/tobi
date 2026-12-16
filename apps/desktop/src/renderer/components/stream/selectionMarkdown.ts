/**
 * Serialize DOM `Range` selections inside rendered Markdown back into clean
 * Markdown syntax so Cmd/Ctrl+C and right-click Copy preserve headings, bold/
 * italic, inline code, fenced code blocks, lists, links, blockquotes, and tables.
 */
import type { ClipboardEvent } from 'react';

function serializeChildren(parent: ParentNode, listDepth: number): string {
  let out = '';
  parent.childNodes.forEach((child) => {
    out += serializeNode(child, listDepth);
  });
  return out;
}

function serializeCodeBlock(el: HTMLElement): string {
  const codeEl = el.querySelector('code') ?? el;
  const raw = (codeEl.textContent ?? '').replace(/\n$/, '');
  const langMatch = codeEl.className.match(/language-([A-Za-z0-9_+-]+)/);
  const lang = codeEl.getAttribute('data-lang') || langMatch?.[1] || '';
  const fence = raw.includes('```') ? '~~~~' : '```';
  return `\n\n${fence}${lang}\n${raw}\n${fence}\n\n`;
}

function serializeInlineCode(el: HTMLElement): string {
  const text = el.textContent ?? '';
  if (!text) return '';
  if (!text.includes('`')) return `\`${text}\``;
  return `\`\` ${text} \`\``;
}

function serializeTable(table: HTMLElement): string {
  const rows: string[][] = [];
  table.querySelectorAll('tr').forEach((tr) => {
    const cells: string[] = [];
    tr.querySelectorAll('th, td').forEach((cell) => {
      const txt = serializeChildren(cell, 0).replace(/\s+/g, ' ').trim();
      cells.push(txt.replace(/\|/g, '\\|'));
    });
    if (cells.length > 0) rows.push(cells);
  });
  if (rows.length === 0) return '';
  const colCount = Math.max(...rows.map((r) => r.length));
  const padRow = (r: string[]) =>
    `| ${Array.from({ length: colCount }, (_, i) => r[i] ?? '').join(' | ')} |`;
  const header = padRow(rows[0]);
  const sep = `| ${Array.from({ length: colCount }, () => '---').join(' | ')} |`;
  const body = rows.slice(1).map(padRow);
  return `\n\n${[header, sep, ...body].join('\n')}\n\n`;
}

function serializeList(list: HTMLElement, ordered: boolean, listDepth: number): string {
  const indent = '  '.repeat(listDepth);
  const lines: string[] = [];
  let idx = Number.parseInt(list.getAttribute('start') || '1', 10);
  if (!Number.isFinite(idx)) idx = 1;

  Array.from(list.children).forEach((child) => {
    if (child.tagName.toLowerCase() !== 'li') return;
    const bodyParts: string[] = [];
    const nestedParts: string[] = [];
    child.childNodes.forEach((sub) => {
      if (sub.nodeType === Node.ELEMENT_NODE) {
        const st = (sub as HTMLElement).tagName.toLowerCase();
        if (st === 'ul' || st === 'ol') {
          nestedParts.push(serializeList(sub as HTMLElement, st === 'ol', listDepth + 1).trimEnd());
          return;
        }
      }
      bodyParts.push(serializeNode(sub, listDepth + 1));
    });
    const text = bodyParts.join('').replace(/\n{2,}/g, '\n').trim();
    const bullet = ordered ? `${idx}.` : '-';
    lines.push(`${indent}${bullet} ${text}`);
    for (const nested of nestedParts) {
      if (nested) lines.push(nested);
    }
    idx += 1;
  });

  const joined = lines.join('\n');
  return listDepth === 0 ? `\n\n${joined}\n\n` : `\n${joined}`;
}

function serializeNode(node: Node, listDepth = 0): string {
  if (node.nodeType === Node.TEXT_NODE) {
    return node.textContent ?? '';
  }
  if (node.nodeType !== Node.ELEMENT_NODE) {
    return '';
  }
  const el = node as HTMLElement;
  if (el.getAttribute('aria-hidden') === 'true' && !el.querySelector('code, pre')) {
    return '';
  }

  const tag = el.tagName.toLowerCase();
  if (tag === 'button' || tag === 'style' || tag === 'script') {
    return '';
  }
  if (tag === 'br') return '\n';
  if (tag === 'hr') return '\n\n---\n\n';
  if (tag === 'pre') return serializeCodeBlock(el);
  if (tag === 'code') return serializeInlineCode(el);
  if (tag === 'table') return serializeTable(el);
  if (tag === 'ul') return serializeList(el, false, listDepth);
  if (tag === 'ol') return serializeList(el, true, listDepth);

  if (tag === 'h1' || tag === 'h2' || tag === 'h3' || tag === 'h4' || tag === 'h5' || tag === 'h6') {
    const level = Number(tag[1]);
    const inner = serializeChildren(el, listDepth).trim();
    return inner ? `\n\n${'#'.repeat(level)} ${inner}\n\n` : '';
  }
  if (tag === 'blockquote') {
    const inner = serializeChildren(el, listDepth).trim();
    if (!inner) return '';
    const quoted = inner
      .split('\n')
      .map((line) => (line ? `> ${line}` : '>'))
      .join('\n');
    return `\n\n${quoted}\n\n`;
  }
  if (tag === 'a') {
    const href = el.getAttribute('href');
    const label = serializeChildren(el, listDepth).trim() || href || '';
    if (!href) return label;
    return label === href ? href : `[${label}](${href})`;
  }
  if (tag === 'strong' || tag === 'b') {
    const inner = serializeChildren(el, listDepth);
    return inner.trim() ? `**${inner}**` : inner;
  }
  if (tag === 'em' || tag === 'i') {
    const inner = serializeChildren(el, listDepth);
    return inner.trim() ? `*${inner}*` : inner;
  }
  if (tag === 'del' || tag === 's') {
    const inner = serializeChildren(el, listDepth);
    return inner.trim() ? `~~${inner}~~` : inner;
  }
  if (tag === 'p') {
    const inner = serializeChildren(el, listDepth).trim();
    return inner ? `\n\n${inner}\n\n` : '';
  }
  if (tag === 'div' || tag === 'section' || tag === 'article' || tag === 'summary') {
    const inner = serializeChildren(el, listDepth).trim();
    return inner ? `\n${inner}\n` : '';
  }
  return serializeChildren(el, listDepth);
}

/** Convert a DOM `Range` selection into normalized Markdown text. */
export function selectionRangeToMarkdown(range: Range): string {
  if (typeof document === 'undefined' || range.collapsed) return '';
  const container = document.createElement('div');
  container.appendChild(range.cloneContents());
  const raw = serializeChildren(container, 0)
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  return raw;
}

/**
 * Intercept `copy` inside Markdown viewports to write formatted Markdown as
 * `text/plain` while preserving `text/html` for rich-text targets.
 */
export function handleMarkdownCopyEvent(
  e: ClipboardEvent<HTMLElement>,
  root: HTMLElement | null,
): void {
  const target = e.target as HTMLElement | null;
  if (
    target &&
    (target.tagName === 'INPUT' ||
      target.tagName === 'TEXTAREA' ||
      target.isContentEditable)
  ) {
    return;
  }
  const sel = window.getSelection();
  if (!root || !sel || sel.isCollapsed || sel.rangeCount === 0) return;
  const range = sel.getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer)) return;

  const md = selectionRangeToMarkdown(range);
  if (!md) return;

  const tmp = document.createElement('div');
  tmp.appendChild(range.cloneContents());
  e.preventDefault();
  e.clipboardData.setData('text/plain', md);
  if (tmp.innerHTML) {
    e.clipboardData.setData('text/html', tmp.innerHTML);
  }
}
