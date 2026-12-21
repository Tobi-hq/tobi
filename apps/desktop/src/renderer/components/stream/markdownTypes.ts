/**
 * Shared AST types for Tobi Desktop's pure-TypeScript Markdown parser.
 *
 * Kept dependency-free (zero DOM, zero React) so node-based checks and
 * benchmarks can import parser modules directly without a bundler.
 */

export type TableAlign = 'left' | 'center' | 'right';

export interface ListItem {
  text: string;
  checked?: boolean;
  children: ListNode[];
}

export interface ListNode {
  ordered: boolean;
  start?: number;
  items: ListItem[];
}

export type MdBlock =
  | { type: 'p'; text: string }
  | { type: 'heading'; level: 1 | 2 | 3 | 4 | 5 | 6; text: string }
  | { type: 'list'; node: ListNode }
  | { type: 'quote'; text: string }
  | { type: 'details'; summary: string; body: string; defaultOpen?: boolean }
  | { type: 'dl'; items: Array<{ term: string; definitions: string[] }> }
  | { type: 'footnotes'; items: Array<{ id: string; text: string }> }
  | { type: 'table'; headers: string[]; alignments: TableAlign[]; rows: string[][] }
  | { type: 'hr' }
  | { type: 'code'; lang?: string; text: string };

export type InlineNode =
  | { type: 'text'; value: string; offset: number }
  | { type: 'code'; value: string; backticks: number; offset: number }
  | { type: 'image'; src: string; alt: string; title?: string; offset: number }
  | { type: 'bold_italic'; children: InlineNode[]; rawInner: string; offset: number }
  | { type: 'bold'; children: InlineNode[]; rawInner: string; offset: number }
  | { type: 'strike'; children: InlineNode[]; rawInner: string; offset: number }
  | { type: 'italic'; children: InlineNode[]; rawInner: string; offset: number }
  | { type: 'footnote_ref'; id: string; offset: number }
  | {
      type: 'glossary';
      term: string;
      explanation: string;
      children: InlineNode[];
      rawLabel: string;
      offset: number;
    }
  | { type: 'link'; url: string; title?: string; children: InlineNode[]; rawLabel: string; offset: number }
  | { type: 'autolink'; url: string; offset: number }
  | { type: 'email'; email: string; offset: number }
  | { type: 'kbd'; value: string; offset: number }
  | { type: 'bare_url'; url: string; trailing: string; offset: number };
