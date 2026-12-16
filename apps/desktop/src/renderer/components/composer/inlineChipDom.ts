/**
 * Pure DOM serialization, inline chip construction, and caret inspection
 * helpers for `InlineComposerEditor`.
 */
import type { MentionKind, TurnAttachment } from '../../../rpc/protocol';
import { cx } from '../ui';
import { createInlineChipIconSvg } from '../ui/iconRegistry';

export interface ActiveMentionMatch {
  query: string;
}

export interface ActiveSlashMatch {
  query: string;
  atStart: boolean;
}

export interface SavedMentionSpan {
  node: Text;
  startOffset: number;
  endOffset: number;
  query: string;
}

/** Map a `MentionKind` to its Material icon name. */
export function iconForMentionKind(kind?: MentionKind): string {
  switch (kind) {
    case 'file':
      return 'description';
    case 'rule':
      return 'gavel';
    case 'conversation':
      return 'forum';
    case 'skill':
      return 'auto_stories';
    case 'archive_step':
      return 'inventory_2';
    case 'plugin':
      return 'extension';
    case 'quote':
      return 'format_quote';
    case 'image':
      return 'image';
    case 'plugin_item':
    default:
      return 'alternate_email';
  }
}

/** Normalize and truncate raw quoted text into a safe single-line chip label. */
export function sanitizeQuoteLabel(raw: string, maxLen = 36): string {
  const singleLine = raw
    .replace(/\s+/g, ' ')
    .replace(/\[/g, '(')
    .replace(/\]/g, ')')
    .trim();
  if (singleLine.length <= maxLen) return singleLine;
  return `${singleLine.slice(0, maxLen - 1).trimEnd()}…`;
}

/** Build a stable deduplication key for a `TurnAttachment`. */
export function attachmentKey(att: TurnAttachment): string {
  return `${att.kind}:${att.prefix ?? ''}:${att.ref}`;
}

/** Serialize a `TurnAttachment` into its canonical `@...` prompt token. */
export function formatAttachmentToken(att: TurnAttachment): string {
  const displayLabel = att.label || att.ref;
  if (att.kind === 'quote') {
    const cleanLabel = sanitizeQuoteLabel(displayLabel || att.content || '');
    return `@[Quote: ${cleanLabel}]`;
  }
  if (att.prefix) {
    return `@${att.prefix}:${displayLabel}`;
  }
  return `@${displayLabel}`;
}

export function isChipElement(node: Node | null): node is HTMLElement {
  return (
    node !== null &&
    node.nodeType === Node.ELEMENT_NODE &&
    (node as HTMLElement).dataset?.tobiChip === 'true'
  );
}

function isBlockElement(node: Node): node is HTMLElement {
  if (node.nodeType !== Node.ELEMENT_NODE) return false;
  const tag = (node as HTMLElement).tagName;
  return tag === 'DIV' || tag === 'P' || tag === 'LI';
}

/** Walk the `contentEditable` DOM and extract canonical text + unique attachments. */
export function serializeEditorNodes(
  root: HTMLElement,
  resolveAttachment: (el: HTMLElement) => TurnAttachment | undefined,
): { text: string; attachments: TurnAttachment[] } {
  const parts: string[] = [];
  const attachments: TurnAttachment[] = [];
  const seenKeys = new Set<string>();

  const pushAttachment = (att: TurnAttachment | undefined) => {
    if (!att) return;
    parts.push(formatAttachmentToken(att));
    const key = attachmentKey(att);
    if (!seenKeys.has(key)) {
      seenKeys.add(key);
      attachments.push(att);
    }
  };

  const walkChildren = (parent: Node) => {
    const children = Array.from(parent.childNodes);
    for (let i = 0; i < children.length; i += 1) {
      const child = children[i];
      if (child.nodeType === Node.TEXT_NODE) {
        const val = (child.nodeValue ?? '').replace(/\u200B/g, '');
        if (val) parts.push(val);
        continue;
      }
      if (isChipElement(child)) {
        pushAttachment(resolveAttachment(child));
        continue;
      }
      if (child.nodeType !== Node.ELEMENT_NODE) continue;
      const el = child as HTMLElement;
      if (el.tagName === 'BR') {
        const isOnlyChild = children.length === 1 && parent === root;
        const prevPart = parts.length > 0 ? parts[parts.length - 1] : '';
        const isTrailingPlaceholderInRoot =
          parent === root && i === children.length - 1 && prevPart.endsWith('\n');
        const isTrailingInBlock =
          i === children.length - 1 &&
          parent !== root &&
          children.some(
            (n, idx) => idx < i && (n.nodeType === Node.TEXT_NODE || isChipElement(n)),
          );
        if (!isOnlyChild && !isTrailingInBlock && !isTrailingPlaceholderInRoot) {
          parts.push('\n');
        }
        continue;
      }
      if (isBlockElement(el)) {
        if (parts.length > 0 && !parts[parts.length - 1].endsWith('\n')) {
          parts.push('\n');
        }
        const blockOnlyBr =
          el.childNodes.length === 1 &&
          el.firstChild?.nodeType === Node.ELEMENT_NODE &&
          (el.firstChild as HTMLElement).tagName === 'BR';
        if (blockOnlyBr) {
          parts.push('\n');
        } else {
          walkChildren(el);
        }
        continue;
      }
      walkChildren(el);
    }
  };

  walkChildren(root);
  return { text: parts.join(''), attachments };
}

/** Return the text run immediately preceding a collapsed selection caret inside `root`. */
export function getInlineTextBeforeCaret(
  root: HTMLElement,
  sel: Selection,
): { text: string; node: Text | null; offset: number } | null {
  if (!sel.rangeCount || !sel.isCollapsed) return null;
  const range = sel.getRangeAt(0);
  if (!root.contains(range.startContainer)) return null;

  if (range.startContainer.nodeType === Node.TEXT_NODE) {
    const textNode = range.startContainer as Text;
    const raw = (textNode.nodeValue ?? '').slice(0, range.startOffset).replace(/\u200B/g, '');
    return { text: raw, node: textNode, offset: range.startOffset };
  }

  if (range.startContainer.nodeType === Node.ELEMENT_NODE && range.startOffset > 0) {
    const prev = range.startContainer.childNodes[range.startOffset - 1];
    if (prev && prev.nodeType === Node.TEXT_NODE) {
      const textNode = prev as Text;
      const val = (textNode.nodeValue ?? '').replace(/\u200B/g, '');
      return { text: val, node: textNode, offset: (textNode.nodeValue ?? '').length };
    }
  }
  return null;
}

/** Construct a non-editable inline mention/quote chip DOM element. */
export function buildChipDomElement(
  att: TurnAttachment,
  chipId: string,
  quotePrefixLabel: string,
  quoteTitle: string,
  removeLabel: string,
  onRemove: (chip: HTMLElement) => void,
): HTMLElement {
  const displayLabel = att.label || att.ref;
  const chip = document.createElement('span');
  chip.dataset.tobiChip = 'true';
  chip.dataset.chipId = chipId;
  chip.dataset.chipKind = att.kind ?? 'file';
  chip.contentEditable = 'false';
  chip.className = cx(
    'tobi-inline-chip',
    att.kind === 'quote' && 'tobi-inline-chip--quote',
    att.kind === 'skill' && 'tobi-inline-chip--skill',
  );
  if (att.kind !== 'skill') {
    chip.title = att.kind === 'quote' ? quoteTitle : att.ref || displayLabel;
  }

  const icon = createInlineChipIconSvg(
    att.icon || iconForMentionKind(att.kind),
    13,
    'tobi-inline-chip__icon',
  );
  icon.setAttribute('aria-hidden', 'true');
  chip.appendChild(icon);

  const labelSpan = document.createElement('span');
  labelSpan.className = 'tobi-inline-chip__label';
  if (att.kind === 'quote') {
    labelSpan.textContent = `${quotePrefixLabel}: ${sanitizeQuoteLabel(displayLabel || att.content || '')}`;
  } else if (att.kind === 'skill') {
    labelSpan.textContent = displayLabel;
  } else if (att.prefix) {
    labelSpan.textContent = `@${att.prefix}:${displayLabel}`;
  } else {
    labelSpan.textContent = `@${displayLabel}`;
  }
  chip.appendChild(labelSpan);

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.tabIndex = -1;
  removeBtn.className = 'tobi-inline-chip__remove';
  removeBtn.setAttribute('aria-label', removeLabel);
  removeBtn.addEventListener('mousedown', (ev) => {
    ev.preventDefault();
  });
  removeBtn.addEventListener('click', (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    onRemove(chip);
  });

  const closeIcon = createInlineChipIconSvg('close', 12);
  closeIcon.setAttribute('aria-hidden', 'true');
  removeBtn.appendChild(closeIcon);
  chip.appendChild(removeBtn);
  return chip;
}

/** Check if the selection caret sits directly adjacent to an inline chip for Backspace/Delete. */
export function findAdjacentChipNode(
  root: HTMLElement,
  direction: 'backward' | 'forward',
): HTMLElement | null {
  const sel = window.getSelection();
  if (!sel || !sel.isCollapsed || sel.rangeCount === 0) return null;
  const range = sel.getRangeAt(0);
  if (!root.contains(range.startContainer)) return null;

  const container = range.startContainer;
  const offset = range.startOffset;

  if (direction === 'backward') {
    if (container.nodeType === Node.TEXT_NODE) {
      if (offset > 0) return null;
      const prev = container.previousSibling;
      return isChipElement(prev) ? prev : null;
    }
    if (container.nodeType === Node.ELEMENT_NODE && offset > 0) {
      const prev = container.childNodes[offset - 1];
      return isChipElement(prev) ? prev : null;
    }
    return null;
  }

  if (container.nodeType === Node.TEXT_NODE) {
    const len = (container.nodeValue ?? '').length;
    if (offset < len) return null;
    const next = container.nextSibling;
    return isChipElement(next) ? next : null;
  }
  if (container.nodeType === Node.ELEMENT_NODE) {
    const next = container.childNodes[offset];
    return isChipElement(next) ? next : null;
  }
  return null;
}

/** Return true if inserting at `range` should prepend a space to avoid word merging. */
export function needsLeadingSpaceAtRange(root: HTMLElement, range: Range): boolean {
  if (range.startContainer.nodeType === Node.TEXT_NODE && range.startOffset > 0) {
    const ch = (range.startContainer.nodeValue ?? '')[range.startOffset - 1];
    return Boolean(ch && !/\s/.test(ch));
  }
  if (range.startContainer === root && range.startOffset > 0) {
    const prev = root.childNodes[range.startOffset - 1];
    if (isChipElement(prev)) return true;
    if (prev?.nodeType === Node.TEXT_NODE) {
      const txt = prev.nodeValue ?? '';
      return txt.length > 0 && !/\s$/.test(txt);
    }
  }
  return false;
}
