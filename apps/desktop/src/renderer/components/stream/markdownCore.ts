/**
 * Pure TypeScript Markdown block & inline parser for Tobi Desktop.
 *
 * Intentionally zero-DOM and zero-React so it can be unit-tested directly
 * under Node ESM without Electron or a bundler, while powering MarkdownView.
 */
export type {
  InlineNode,
  ListItem,
  ListNode,
  MdBlock,
  TableAlign,
} from './markdownTypes';
export type { BlockWithOffset, IncrementalMarkdownSplit } from './markdownBlocks.mjs';
export {
  isClosingFence,
  parseBlocks,
  parseBlocksIncremental,
  parseTableAlignments,
  splitIncrementalMarkdown,
  splitTableRow,
} from './markdownBlocks.mjs';
export { parseInline, splitTrailingUrlPunct } from './markdownInline.mjs';
