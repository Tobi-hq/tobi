/**
 * Draft restoration, range/caret placement, trigger detection, and DOM paste
 * helpers for `InlineComposerEditor`.
 */
import type { TurnAttachment } from '../../../rpc/protocol';
import {
  formatAttachmentToken,
  getInlineTextBeforeCaret,
  isChipElement,
  needsLeadingSpaceAtRange,
  type ActiveMentionMatch,
  type SavedMentionSpan,
} from './inlineChipDom';

/** Collapse selection caret right after `node`. */
export function placeCaretAfterNode(node: Node, saveRange: (r: Range) => void): void {
  const sel = window.getSelection();
  if (!sel) return;
  const range = document.createRange();
  if (node.nodeType === Node.TEXT_NODE) {
    range.setStart(node, (node.nodeValue ?? '').length);
  } else {
    range.setStartAfter(node);
  }
  range.collapse(true);
  sel.removeAllRanges();
  sel.addRange(range);
  saveRange(range.cloneRange());
}

/** Resolve the active or saved selection `Range` inside `root`, falling back to end of root. */
export function resolveEditableRange(root: HTMLElement, savedRange: Range | null): Range {
  const sel = window.getSelection();
  if (sel && sel.rangeCount > 0 && root.contains(sel.getRangeAt(0).commonAncestorContainer)) {
    return sel.getRangeAt(0).cloneRange();
  }
  if (savedRange && root.contains(savedRange.commonAncestorContainer)) {
    return savedRange.cloneRange();
  }
  const range = document.createRange();
  range.selectNodeContents(root);
  range.collapse(false);
  return range;
}

/** Detect active `/` slash command or `@` mention query at the current caret. */
export function detectEditorTriggers(
  root: HTMLElement,
  serializedText: string,
  attachmentCount: number,
): {
  slashQuery: string | null;
  slashAtStart: boolean;
  slashSpan: SavedMentionSpan | null;
  mentionSpan: SavedMentionSpan | null;
  mentionMatch: ActiveMentionMatch | null;
} {
  const sel = window.getSelection();
  const run = sel ? getInlineTextBeforeCaret(root, sel) : null;

  if (attachmentCount === 0 && serializedText.startsWith('/')) {
    const newlineIdx = serializedText.indexOf('\n');
    if (newlineIdx === -1) {
      const firstLine = serializedText.slice(1);
      if (!/\s/.test(firstLine)) {
        let span: SavedMentionSpan | null = null;
        if (run?.node && (run.node.nodeValue ?? '').startsWith('/')) {
          span = {
            node: run.node,
            startOffset: 0,
            endOffset: (run.node.nodeValue ?? '').length,
            query: firstLine,
          };
        } else if (
          root.firstChild &&
          root.firstChild.nodeType === Node.TEXT_NODE &&
          (root.firstChild.nodeValue ?? '').startsWith('/')
        ) {
          const tn = root.firstChild as Text;
          span = {
            node: tn,
            startOffset: 0,
            endOffset: (tn.nodeValue ?? '').length,
            query: firstLine,
          };
        }
        return {
          slashQuery: firstLine,
          slashAtStart: true,
          slashSpan: span,
          mentionSpan: null,
          mentionMatch: null,
        };
      }
    }
  }

  if (!run || !run.node) {
    return {
      slashQuery: null,
      slashAtStart: false,
      slashSpan: null,
      mentionSpan: null,
      mentionMatch: null,
    };
  }
  const match = run.text.match(/(?:^|[\s(])@([^\s@]*)$/);
  if (match) {
    const query = match[1] ?? '';
    const rawSlice = (run.node.nodeValue ?? '').slice(0, run.offset);
    const atIndex = rawSlice.lastIndexOf('@');
    if (atIndex !== -1 && run.offset - atIndex >= query.length + 1) {
      return {
        slashQuery: null,
        slashAtStart: false,
        slashSpan: null,
        mentionSpan: {
          node: run.node,
          startOffset: atIndex,
          endOffset: run.offset,
          query,
        },
        mentionMatch: { query },
      };
    }
  }

  const slashMatch = run.text.match(/(?:^|[\s(])\/([a-zA-Z0-9_-]*)$/);
  if (slashMatch) {
    const query = slashMatch[1] ?? '';
    const rawSlice = (run.node.nodeValue ?? '').slice(0, run.offset);
    const slashIndex = rawSlice.lastIndexOf('/');
    if (slashIndex !== -1 && run.offset - slashIndex === query.length + 1) {
      return {
        slashQuery: query,
        slashAtStart: false,
        slashSpan: {
          node: run.node,
          startOffset: slashIndex,
          endOffset: run.offset,
          query,
        },
        mentionSpan: null,
        mentionMatch: null,
      };
    }
  }

  return {
    slashQuery: null,
    slashAtStart: false,
    slashSpan: null,
    mentionSpan: null,
    mentionMatch: null,
  };
}

/** Insert an inline chip element + trailing space at `targetRange`. */
export function insertChipAtDomRange(
  root: HTMLElement,
  chip: HTMLElement,
  targetRange: Range | null,
  leadingSpaceIfNeeded: boolean,
  saveRange: (r: Range) => void,
): void {
  let range = targetRange;
  if (!range || !root.contains(range.commonAncestorContainer)) {
    range = document.createRange();
    range.selectNodeContents(root);
    range.collapse(false);
  }

  if (
    root.childNodes.length === 1 &&
    root.firstChild?.nodeType === Node.ELEMENT_NODE &&
    (root.firstChild as HTMLElement).tagName === 'BR'
  ) {
    root.removeChild(root.firstChild);
    range = document.createRange();
    range.selectNodeContents(root);
    range.collapse(false);
  }

  range.deleteContents();
  if (leadingSpaceIfNeeded && needsLeadingSpaceAtRange(root, range)) {
    const sp = document.createTextNode(' ');
    range.insertNode(sp);
    range.setStartAfter(sp);
    range.collapse(true);
  }

  const trailingSpace = document.createTextNode(' ');
  range.insertNode(trailingSpace);
  range.insertNode(chip);

  root.focus();
  placeCaretAfterNode(trailingSpace, saveRange);
}

/** Populate `root` from a draft string + attachments list, matching inline tokens to chips. */
export function populateDraftIntoRoot(
  root: HTMLElement,
  text: string,
  draftAttachments: TurnAttachment[],
  createChipElement: (att: TurnAttachment) => HTMLElement,
  saveRange: (r: Range) => void,
): void {
  root.textContent = '';
  const used = new Set<number>();
  let cursor = 0;

  while (cursor < text.length) {
    let bestIdx = -1;
    let bestPos = -1;
    let bestToken = '';
    for (let i = 0; i < draftAttachments.length; i += 1) {
      if (used.has(i)) continue;
      const tok = formatAttachmentToken(draftAttachments[i]);
      if (!tok) continue;
      const pos = text.indexOf(tok, cursor);
      if (pos !== -1 && (bestPos === -1 || pos < bestPos)) {
        bestPos = pos;
        bestIdx = i;
        bestToken = tok;
      }
    }
    if (bestIdx === -1) break;
    if (bestPos > cursor) {
      root.appendChild(document.createTextNode(text.slice(cursor, bestPos)));
    }
    root.appendChild(createChipElement(draftAttachments[bestIdx]));
    used.add(bestIdx);
    cursor = bestPos + bestToken.length;
  }

  if (cursor < text.length) {
    root.appendChild(document.createTextNode(text.slice(cursor)));
  }

  for (let i = 0; i < draftAttachments.length; i += 1) {
    if (used.has(i)) continue;
    if (root.lastChild) {
      const lastVal =
        root.lastChild.nodeType === Node.TEXT_NODE ? (root.lastChild.nodeValue ?? '') : '';
      if (isChipElement(root.lastChild) || (lastVal && !/\s$/.test(lastVal))) {
        root.appendChild(document.createTextNode(' '));
      }
    }
    root.appendChild(createChipElement(draftAttachments[i]));
    root.appendChild(document.createTextNode(' '));
  }

  root.focus();
  if (root.lastChild) {
    placeCaretAfterNode(root.lastChild, saveRange);
  }
}

/** Insert pasted plain text at the current selection caret or end of `root`. */
export function pastePlainTextIntoRoot(
  root: HTMLElement,
  plain: string,
  saveRange: (r: Range) => void,
): void {
  const normalized = plain.replace(/\r\n?/g, '\n');
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0 || !root.contains(sel.getRangeAt(0).commonAncestorContainer)) {
    root.focus();
    const endRange = document.createRange();
    endRange.selectNodeContents(root);
    endRange.collapse(false);
    sel?.removeAllRanges();
    sel?.addRange(endRange);
  }
  if (document.execCommand?.('insertText', false, normalized)) {
    const nextSel = window.getSelection();
    if (
      nextSel &&
      nextSel.rangeCount > 0 &&
      root.contains(nextSel.getRangeAt(0).commonAncestorContainer)
    ) {
      saveRange(nextSel.getRangeAt(0).cloneRange());
    }
    return;
  }
  const activeSel = window.getSelection();
  if (
    !activeSel ||
    activeSel.rangeCount === 0 ||
    !root.contains(activeSel.getRangeAt(0).commonAncestorContainer)
  ) {
    const textNode = document.createTextNode(normalized);
    root.appendChild(textNode);
    placeCaretAfterNode(textNode, saveRange);
    return;
  }
  const range = activeSel.getRangeAt(0);
  range.deleteContents();
  const textNode = document.createTextNode(normalized);
  range.insertNode(textNode);
  placeCaretAfterNode(textNode, saveRange);
}

/** Insert a newline via native command (preserving undo stack) with DOM fallback. */
export function insertNewlineIntoRoot(root: HTMLElement, saveRange: (r: Range) => void): void {
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0) return;
  const range = sel.getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer)) return;

  if (
    document.execCommand?.('insertLineBreak') ||
    document.execCommand?.('insertText', false, '\n')
  ) {
    const nextSel = window.getSelection();
    if (
      nextSel &&
      nextSel.rangeCount > 0 &&
      root.contains(nextSel.getRangeAt(0).commonAncestorContainer)
    ) {
      saveRange(nextSel.getRangeAt(0).cloneRange());
    }
    return;
  }

  range.deleteContents();
  const nl = document.createTextNode('\n');
  range.insertNode(nl);
  if (!nl.nextSibling) {
    const br = document.createElement('br');
    nl.parentNode?.insertBefore(br, nl.nextSibling);
  }
  placeCaretAfterNode(nl, saveRange);
}
