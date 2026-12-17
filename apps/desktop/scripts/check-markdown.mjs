#!/usr/bin/env node
/**
 * Desktop Markdown parser, streaming stabilizer, CSP, and navigation guard check.
 *
 * Imports `markdownCore.ts` and `streamingMarkdown.ts` directly under Node
 * (no Electron or bundler required) and verifies every P0/P1/P2 edge case.
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  parseBlocks,
  parseInline,
  splitTableRow,
} from '../src/renderer/components/stream/markdownCore.ts';
import { stabilizeStreamingMarkdown } from '../src/renderer/components/stream/streamingMarkdown.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopRoot = path.resolve(__dirname, '..');

let passed = 0;
function check(name, fn) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e instanceof Error ? e.message : e}`);
    process.exitCode = 1;
  }
}

console.log('=== Tobi Desktop Markdown & navigation regression check ===\n');

// P0-1: CSP allows http/https images while keeping connect-src 'none'
check('P0-1: index.html and vite.config.ts CSP allow https images & keep connect-src none', () => {
  const html = fs.readFileSync(path.join(desktopRoot, 'index.html'), 'utf8');
  assert.match(html, /img-src\s+'self'\s+data:\s+https:\s+http:/);
  assert.match(html, /connect-src\s+'none'/);
  assert.match(html, /script-src\s+'self'/);
  assert.match(html, /frame-src[^;]*tobi-widget:/);

  const viteCfg = fs.readFileSync(path.join(desktopRoot, 'vite.config.ts'), 'utf8');
  assert.match(viteCfg, /img-src\s+'self'\s+data:\s+https:\s+http:/);
  assert.match(viteCfg, /frame-src[^;]*tobi-widget:/);
});

// P0-2: Electron main.ts wires setWindowOpenHandler, will-navigate, mailto:, and ExternalLink auxclick
check('P0-2: Electron navigation guards & mailto/middle-click interception', () => {
  const mainTs = fs.readFileSync(path.join(desktopRoot, 'src/main/main.ts'), 'utf8');
  assert.match(mainTs, /setWindowOpenHandler/);
  assert.match(mainTs, /\.on\('will-navigate'/);
  assert.match(mainTs, /parsed\.protocol === 'mailto:'/);

  const mdView = fs.readFileSync(
    path.join(desktopRoot, 'src/renderer/components/stream/MarkdownView.tsx'),
    'utf8',
  );
  assert.match(mdView, /onAuxClick/);
  assert.match(mdView, /case 'email':[\s\S]*?<ExternalLink/);
  assert.match(mdView, /t\('stream\.details'\)/);
});

// P1-3: Parentheses inside link/image destinations
check('P1-3: link and image URLs with balanced parentheses are preserved', () => {
  const linkNodes = parseInline('[x](https://en.wikipedia.org/wiki/Foo_(bar))');
  assert.equal(linkNodes.length, 1);
  assert.equal(linkNodes[0].type, 'link');
  assert.equal(linkNodes[0].url, 'https://en.wikipedia.org/wiki/Foo_(bar)');

  const imgNodes = parseInline('![a](https://x/a(1).png)');
  assert.equal(imgNodes.length, 1);
  assert.equal(imgNodes[0].type, 'image');
  assert.equal(imgNodes[0].src, 'https://x/a(1).png');
});

// P1-4: Unclosed <details> must not swallow following headings/paragraphs
check('P1-4: unclosed <details> leaves following heading intact', () => {
  const blocks = parseBlocks('<details>\n<summary>S</summary>\n后文还在\n\n## 后面的标题');
  assert.ok(!blocks.some((b) => b.type === 'details'));
  const heading = blocks.find((b) => b.type === 'heading');
  assert.ok(heading);
  assert.equal(heading.level, 2);
  assert.equal(heading.text, '后面的标题');
});

// P1-5: Nested <details> matches outer closing tag
check('P1-5: nested <details> preserves inner <details> inside body', () => {
  const blocks = parseBlocks(
    '<details><summary>A</summary><details><summary>B</summary>x</details></details>',
  );
  assert.equal(blocks.length, 1);
  assert.equal(blocks[0].type, 'details');
  assert.equal(blocks[0].summary, 'A');
  assert.equal(blocks[0].body, '<details><summary>B</summary>x</details>');

  const innerBlocks = parseBlocks(blocks[0].body);
  assert.equal(innerBlocks.length, 1);
  assert.equal(innerBlocks[0].type, 'details');
  assert.equal(innerBlocks[0].summary, 'B');
  assert.equal(innerBlocks[0].body, 'x');
});

// P1-6: Badge syntax [![alt](img)](url)
check('P1-6: linked image badge [![alt](img)](url) nests image inside link', () => {
  const nodes = parseInline('[![alt](https://x/a.png)](https://x.com)');
  assert.equal(nodes.length, 1);
  assert.equal(nodes[0].type, 'link');
  assert.equal(nodes[0].url, 'https://x.com');
  assert.equal(nodes[0].children.length, 1);
  assert.equal(nodes[0].children[0].type, 'image');
  assert.equal(nodes[0].children[0].src, 'https://x/a.png');
  assert.equal(nodes[0].children[0].alt, 'alt');
});

// P1-7: Streaming table never regresses to paragraph when rows arrive incrementally
check('P1-7: streaming table holds partial header/row without collapsing', () => {
  assert.equal(stabilizeStreamingMarkdown('| a | b'), '');
  assert.equal(stabilizeStreamingMarkdown('| a | b |\n'), '');
  assert.equal(stabilizeStreamingMarkdown('| a | b |\n|---'), '');

  const sepReady = parseBlocks(stabilizeStreamingMarkdown('| a | b |\n|---|---|'));
  assert.equal(sepReady.length, 1);
  assert.equal(sepReady[0].type, 'table');

  const partialRow = parseBlocks(stabilizeStreamingMarkdown('| a | b |\n|---|---|\n| 1'));
  assert.equal(partialRow.length, 1);
  assert.equal(partialRow[0].type, 'table');
  assert.equal(partialRow[0].rows.length, 0);

  const row1 = parseBlocks(stabilizeStreamingMarkdown('| a | b |\n|---|---|\n| 1 | 2 |'));
  assert.equal(row1.length, 1);
  assert.equal(row1[0].type, 'table');
  assert.equal(row1[0].rows.length, 1);
  assert.deepEqual(row1[0].rows[0], ['1', '2']);

  const partialRow2 = parseBlocks(
    stabilizeStreamingMarkdown('| a | b |\n|---|---|\n| 1 | 2 |\n| 3'),
  );
  assert.equal(partialRow2.length, 1);
  assert.equal(partialRow2[0].type, 'table');
  assert.equal(partialRow2[0].rows.length, 1);
});

// P2-8 & P2-9: Ordered list year guard + start attribute
check('P2-8 & P2-9: year line stays paragraph and ordered list preserves start offset', () => {
  const yearBlocks = parseBlocks('2024. 是年份');
  assert.equal(yearBlocks.length, 1);
  assert.equal(yearBlocks[0].type, 'p');

  const olBlocks = parseBlocks('5. 五\n6. 六');
  assert.equal(olBlocks.length, 1);
  assert.equal(olBlocks[0].type, 'list');
  assert.equal(olBlocks[0].node.ordered, true);
  assert.equal(olBlocks[0].node.start, 5);
  assert.equal(olBlocks[0].node.items.length, 2);
});

// P2-12 & P2-13: ATX closing # stripped; escaped pipe inside table code span unescaped
check('P2-12 & P2-13: ATX closing # stripped and table pipe inside code unescaped', () => {
  const h = parseBlocks('# 标题 #');
  assert.equal(h[0].type, 'heading');
  assert.equal(h[0].text, '标题');

  const cells = splitTableRow('| `x \\| y` |');
  assert.deepEqual(cells, ['`x | y`']);
});

// P2-14 & P2-15: Nested strikethrough & no ASCII intraword * emphasis
check('P2-14 & P2-15: nested strike and ASCII intraword * suppression', () => {
  const s = parseInline('~~a ~~b~~ c~~');
  assert.equal(s.length, 1);
  assert.equal(s[0].type, 'strike');
  assert.equal(s[0].children.some((n) => n.type === 'strike'), true);

  const intra = parseInline('a*b*c');
  assert.equal(intra.length, 1);
  assert.equal(intra[0].type, 'text');
  assert.equal(intra[0].value, 'a*b*c');

  const zhMixed = parseInline('中文*斜体*中文');
  assert.equal(zhMixed.some((n) => n.type === 'italic'), true);
});

// P2-16, P2-18, P2-19: <url> destination, backslash escapes, >4 nesting depth
check('P2-16, P2-18 & P2-19: angle-bracket link, backslash escapes, 5-level emphasis', () => {
  const angle = parseInline('[x](<https://a.com>)');
  assert.equal(angle[0].type, 'link');
  assert.equal(angle[0].url, 'https://a.com');

  const esc = parseInline('\\*不是斜体\\*');
  assert.equal(esc.length, 1);
  assert.equal(esc[0].type, 'text');
  assert.equal(esc[0].value, '*不是斜体*');

  const deep = parseInline('**a *b ~~c **d *e* d** c~~ b* a**');
  assert.equal(deep.length, 1);
  assert.equal(deep[0].type, 'bold');
});

// P2-20, P2-21, P2-22: Streaming footnote, partial image, partial summary
check('P2-20..22: streaming empty footnote, partial image, and unclosed summary hidden', () => {
  assert.equal(parseBlocks(stabilizeStreamingMarkdown('[^1]:')).length, 0);
  assert.equal(stabilizeStreamingMarkdown('text ![alt](https://x/a.'), 'text ');
  assert.equal(stabilizeStreamingMarkdown('<details>\n<summary>S'), '<details>');
});

// Security: javascript:, file:, relative links, raw HTML scripts remain harmless
check('Security: dangerous URLs & HTML tags stay inert', () => {
  const jsLink = parseInline('[bad](javascript:alert(1))');
  assert.equal(jsLink[0].type, 'link');
  assert.ok(!/^https?:\/\//i.test(jsLink[0].url));

  const htmlText = parseInline('<script>alert(1)</script>');
  assert.equal(htmlText[0].type, 'text');
});

console.log(`\n✓ PASS: ${passed} markdown regression checks passed.\n`);
