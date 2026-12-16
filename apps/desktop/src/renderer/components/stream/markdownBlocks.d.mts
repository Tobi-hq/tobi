import type { MdBlock, TableAlign } from './markdownTypes';

export interface BlockWithOffset {
  block: MdBlock;
  offset: number;
}

export interface IncrementalMarkdownSplit {
  committed: BlockWithOffset[];
  tail: BlockWithOffset[];
  allBlocks: MdBlock[];
}

export function isClosingFence(trimmed: string, fenceChar: string, fenceLen: number): boolean;
export function splitTableRow(line: string): string[];
export function parseTableAlignments(line: string): TableAlign[] | null;
export function parseBlocks(text: string): MdBlock[];
export function parseBlocksIncremental(text: string): MdBlock[];
export function splitIncrementalMarkdown(text: string): IncrementalMarkdownSplit;
