import type { InlineNode } from './markdownTypes';

export function splitTrailingUrlPunct(rawUrl: string): { url: string; trailing: string };
export function parseInline(text: string, depth?: number): InlineNode[];
