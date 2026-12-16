#!/usr/bin/env node
/**
 * 4px-Grid & Gestalt Spacing Token Guard.
 *
 * Dependency-free static check enforcing:
 *   1. Primitive `--space-*` and Gestalt `--space-rel-*` / `--space-inset-*` /
 *      `--space-float-*` / `--space-chrome-bar` CSS tokens in `tokens.css` are
 *      present and strictly multiples of 4px.
 *   2. Tailwind `spacing` theme tokens in `tailwind.config.js` map directly to
 *      the CSS variables (`var(--space-...)`).
 *   3. All `src/renderer/**\/*.{ts,tsx}` files contain zero half-step (`0.5`,
 *      `1.5`, `2.5`, `3.5`), `1px` (`-px`), or off-4px arbitrary `[Npx]` spacing
 *      utility classes.
 *   4. All `src/renderer/styles/*.css` stylesheets use 4px-multiple `Npx` values
 *      (or `var(--space-...)`) on `padding*`, `margin*`, and `*gap` declarations.
 *
 * Exit code 0 => spacing system holds. Exit code 1 => violation found.
 */

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = join(__dirname, '..');
const RENDERER_ROOT = join(APP_ROOT, 'src', 'renderer');
const TOKENS_CSS_PATH = join(RENDERER_ROOT, 'styles', 'tokens.css');
const STYLES_DIR = join(RENDERER_ROOT, 'styles');
const TAILWIND_CONFIG_PATH = join(APP_ROOT, 'tailwind.config.js');

const REQUIRED_PRIMITIVE_TOKENS = [
  '--space-0',
  '--space-1',
  '--space-2',
  '--space-3',
  '--space-4',
  '--space-5',
  '--space-6',
  '--space-8',
  '--space-10',
  '--space-12',
  '--space-16',
];

const REQUIRED_SEMANTIC_TOKENS = [
  '--space-rel-tight',
  '--space-rel-related',
  '--space-rel-sibling',
  '--space-rel-group',
  '--space-rel-section',
  '--space-rel-region',
  '--space-inset-micro',
  '--space-inset-xs',
  '--space-inset-sm',
  '--space-inset-md',
  '--space-inset-lg',
  '--space-inset-xl',
  '--space-inset-2xl',
  '--space-chrome-bar',
  '--space-float-gap',
  '--space-float-edge',
  '--space-float-top',
];

const REQUIRED_TAILWIND_MAPPINGS = [
  ['rel-tight', '--space-rel-tight'],
  ['rel-related', '--space-rel-related'],
  ['rel-sibling', '--space-rel-sibling'],
  ['rel-group', '--space-rel-group'],
  ['rel-section', '--space-rel-section'],
  ['rel-region', '--space-rel-region'],
  ['inset-micro', '--space-inset-micro'],
  ['inset-xs', '--space-inset-xs'],
  ['inset-sm', '--space-inset-sm'],
  ['inset-md', '--space-inset-md'],
  ['inset-lg', '--space-inset-lg'],
  ['inset-xl', '--space-inset-xl'],
  ['inset-2xl', '--space-inset-2xl'],
  ['float-gap', '--space-float-gap'],
  ['float-edge', '--space-float-edge'],
  ['gutter-2xs', '--space-1'],
  ['gutter-xs', '--space-2'],
  ['gutter-sm', '--space-3'],
  ['gutter-md', '--space-4'],
  ['gutter-lg', '--space-6'],
  ['gutter-xl', '--space-8'],
  ['gutter-2xl', '--space-12'],
];

const SPACING_PROPS_PATTERN =
  'p|px|py|pt|pr|pb|pl|ps|pe|m|mx|my|mt|mr|mb|ml|ms|me|gap|gap-x|gap-y|space-x|space-y|inset|inset-x|inset-y|top|right|bottom|left';

const HALF_OR_PX_RE = new RegExp(
  `(?:^|[\\s"'\`:])(-?(?:${SPACING_PROPS_PATTERN})-(?:0\\.5|1\\.5|2\\.5|3\\.5|px))(?![A-Za-z0-9_/-])`,
  'g',
);

const ARBITRARY_PX_RE = new RegExp(
  `(?:^|[\\s"'\`:])(-?(?:${SPACING_PROPS_PATTERN})-\\[(-?\\d+(?:\\.\\d+)?)px\\])(?![A-Za-z0-9_/-])`,
  'g',
);

const CSS_SPACING_DECL_RE =
  /\b(?:padding|margin)(?:-(?:top|right|bottom|left|inline|inline-start|inline-end|block|block-start|block-end))?\s*:\s*([^;{}]+)|\b(?:row-|column-)?gap\s*:\s*([^;{}]+)/gi;

function stripJsComments(text) {
  let out = '';
  let i = 0;
  const n = text.length;
  let state = 'code';
  while (i < n) {
    const c = text[i];
    const next = text[i + 1];
    if (state === 'code') {
      if (c === '/' && next === '/') {
        state = 'line';
        i += 2;
        continue;
      }
      if (c === '/' && next === '*') {
        state = 'block';
        i += 2;
        out += ' ';
        continue;
      }
      if (c === "'") state = 'sq';
      else if (c === '"') state = 'dq';
      else if (c === '`') state = 'tpl';
      out += c;
      i++;
      continue;
    }
    if (state === 'line') {
      if (c === '\n') {
        state = 'code';
        out += c;
      }
      i++;
      continue;
    }
    if (state === 'block') {
      if (c === '*' && next === '/') {
        state = 'code';
        i += 2;
        continue;
      }
      if (c === '\n') out += c;
      i++;
      continue;
    }
    if ((state === 'sq' || state === 'dq' || state === 'tpl') && c === '\\') {
      out += c + (next ?? '');
      i += 2;
      continue;
    }
    if (state === 'sq' && c === "'") state = 'code';
    else if (state === 'dq' && c === '"') state = 'code';
    else if (state === 'tpl' && c === '`') state = 'code';
    out += c;
    i++;
  }
  return out;
}

function stripCssComments(text) {
  return text.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
}

function walkFiles(dir, extRe) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) {
      out.push(...walkFiles(full, extRe));
    } else if (extRe.test(name) && !name.endsWith('.d.ts')) {
      out.push(full);
    }
  }
  return out;
}

const failures = [];

// 1. Verify CSS tokens in tokens.css
const tokensRaw = stripCssComments(readFileSync(TOKENS_CSS_PATH, 'utf8'));
for (const name of [...REQUIRED_PRIMITIVE_TOKENS, ...REQUIRED_SEMANTIC_TOKENS]) {
  const declRe = new RegExp(`${name}\\s*:\\s*([^;]+);`);
  const match = declRe.exec(tokensRaw);
  if (!match) {
    failures.push({
      file: relative(APP_ROOT, TOKENS_CSS_PATH),
      line: 1,
      detail: `missing CSS spacing token ${name}`,
    });
    continue;
  }
  const val = match[1].trim();
  const pxMatch = /^(-?\d+(?:\.\d+)?)px$/.exec(val);
  if (pxMatch) {
    const num = Number(pxMatch[1]);
    if (!Number.isFinite(num) || Math.abs(num) % 4 !== 0) {
      failures.push({
        file: relative(APP_ROOT, TOKENS_CSS_PATH),
        line: 1,
        detail: `token ${name} = ${val} is not a multiple of 4px`,
      });
    }
  }
}

// 2. Verify Tailwind theme spacing mapping in tailwind.config.js
const twRaw = stripJsComments(readFileSync(TAILWIND_CONFIG_PATH, 'utf8'));
for (const [key, cssVar] of REQUIRED_TAILWIND_MAPPINGS) {
  const keyEsc = key.replace(/[-/\\^$*+?.()|[\]{}]/g, '\\$&');
  const mapRe = new RegExp(`['"]?${keyEsc}['"]?\\s*:\\s*['"]var\\(${cssVar}\\)['"]`);
  if (!mapRe.test(twRaw)) {
    failures.push({
      file: relative(APP_ROOT, TAILWIND_CONFIG_PATH),
      line: 1,
      detail: `Tailwind spacing key '${key}' must map to 'var(${cssVar})'`,
    });
  }
}

// 3. Verify all renderer TSX/TS files use 4px-multiple spacing classes
const tsFiles = walkFiles(RENDERER_ROOT, /\.(ts|tsx)$/);
for (const file of tsFiles) {
  const clean = stripJsComments(readFileSync(file, 'utf8'));
  const lines = clean.split(/\r?\n/);
  lines.forEach((line, idx) => {
    for (const m of line.matchAll(HALF_OR_PX_RE)) {
      failures.push({
        file: relative(APP_ROOT, file),
        line: idx + 1,
        detail: `off-4px spacing utility '${m[1]}'`,
      });
    }
    for (const m of line.matchAll(ARBITRARY_PX_RE)) {
      const num = Number(m[2]);
      if (!Number.isFinite(num) || Math.abs(num) % 4 !== 0) {
        failures.push({
          file: relative(APP_ROOT, file),
          line: idx + 1,
          detail: `arbitrary off-4px spacing class '${m[1]}'`,
        });
      }
    }
  });
}

// 4. Verify CSS stylesheets use 4px-multiple pixel values on spacing properties
const cssFiles = walkFiles(STYLES_DIR, /\.css$/);
for (const file of cssFiles) {
  const clean = stripCssComments(readFileSync(file, 'utf8'));
  const lines = clean.split(/\r?\n/);
  lines.forEach((line, idx) => {
    for (const m of line.matchAll(CSS_SPACING_DECL_RE)) {
      const val = (m[1] ?? m[2] ?? '').trim();
      for (const pxMatch of val.matchAll(/(-?\d+(?:\.\d+)?)px\b/g)) {
        const num = Number(pxMatch[1]);
        if (!Number.isFinite(num) || Math.abs(num) % 4 !== 0) {
          failures.push({
            file: relative(APP_ROOT, file),
            line: idx + 1,
            detail: `CSS spacing declaration '${m[0].trim()}' contains off-4px value '${pxMatch[0]}'`,
          });
        }
      }
    }
  });
}

console.log('=== Tobi Desktop 4px-Grid & Gestalt Spacing Guard ===');
console.log(
  `Checked ${REQUIRED_PRIMITIVE_TOKENS.length + REQUIRED_SEMANTIC_TOKENS.length} CSS tokens, ${REQUIRED_TAILWIND_MAPPINGS.length} Tailwind mappings, ${tsFiles.length} TS/TSX files, and ${cssFiles.length} CSS files.`,
);

if (failures.length > 0) {
  console.error(`\n✗ SPACING VIOLATION: ${failures.length} issue(s) found:`);
  for (const f of failures) {
    console.error(`  ✗ ${f.file}:${f.line} — ${f.detail}`);
  }
  process.exit(1);
}

console.log('✓ PASS: all spacing tokens and renderer utilities strictly obey the 4px grid.');
process.exit(0);
