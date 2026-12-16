#!/usr/bin/env node
/**
 * Pure-RPC Desktop invariant guard (AGENTS.md #3, ARCHITECTURE.md §1, PROTOCOL.md §6).
 *
 * Greps the RENDERER source tree (`apps/desktop/src`, EXCLUDING the Electron
 * main/preload Node context, which is allowed to spawn the app-server child and
 * wire IPC) for any forbidden filesystem / subprocess / Electron-fs usage.
 *
 * This is intentionally DEPENDENCY-FREE: it uses only `node:fs`,
 * `node:path`, and plain regexes — no npm packages — so it runs even when
 * `npm install` is offline-failing.
 *
 * Exit code 0 => invariant holds. Exit code 1 => violation (fails loudly).
 */

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = join(__dirname, '..');
const SRC_ROOT = join(APP_ROOT, 'src');

// Renderer-scanned roots. `src/main` and `src/preload` are the Electron *Node*
// context (allowed to spawn app-server / use ipcMain); they are NOT renderer
// code and are excluded from the disk-isolation guard.
const RENDERER_DIRS = ['rpc', 'renderer', 'shared'];

// Forbidden patterns. Each entry: { re, label }. We match against source text
// with comments/strings kept (err on the safe side), but we whitelist the
// `.d.ts`/`.mjs` protocol module which legitimately contains the *words*
// "child_process"/"fs" only inside guard-checking/formatting contexts? No — our
// protocol parse module has none. So no whitelist needed for those tokens.
const FORBIDDEN = [
  { re: /\bfrom\s+['"]node:fs['"]/, label: "import ... from 'node:fs'" },
  { re: /\bfrom\s+['"]fs['"]/, label: "import ... from 'fs'" },
  { re: /\bfrom\s+['"]node:fs\/promises['"]/, label: "import ... from 'node:fs/promises'" },
  { re: /\bfrom\s+['"]fs\/promises['"]/, label: "import ... from 'fs/promises'" },
  { re: /\brequire\(\s*['"]fs['"]\s*\)/, label: "require('fs')" },
  { re: /\brequire\(\s*['"]node:fs['"]\s*\)/, label: "require('node:fs')" },
  { re: /\brequire\(\s*['"]fs\/promises['"]\s*\)/, label: "require('fs/promises')" },
  { re: /\bfrom\s+['"]node:child_process['"]/, label: "import ... from 'node:child_process'" },
  { re: /\bfrom\s+['"]child_process['"]/, label: "import ... from 'child_process'" },
  { re: /\brequire\(\s*['"]child_process['"]\s*\)/, label: "require('child_process')" },
  { re: /\brequire\(\s*['"]node:child_process['"]\s*\)/, label: "require('node:child_process')" },
  { re: /\bnode:fs\b/, label: 'node:fs reference' },
  { re: /\bnode:child_process\b/, label: 'node:child_process reference' },
  { re: /\bexecSync\b/, label: 'execSync' },
  { re: /\bspawnSync\b/, label: 'spawnSync' },
  // Direct Electron fs/dialog usage in renderer would be a leak:
  { re: /from\s+['"]electron['"]/, label: "import from 'electron' in renderer (use window.tobi bridge)" },
];

const FS_IMPORT_CALL = /\b(openSync|readFileSync|writeFileSync|readdirSync|statSync|createReadStream)\b/;

function walk(dir) {
  /** @type {string[]} */
  const out = [];
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return out;
  }
  for (const name of entries) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) {
      if (name === 'node_modules' || name === 'dist' || name === 'dist-electron') continue;
      out.push(...walk(full));
    } else if (/\.(ts|tsx|mts|cts|js|jsx|mjs|cjs)$/.test(name) && !name.endsWith('.d.ts')) {
      out.push(full);
    }
  }
  return out;
}

let files = [];
for (const d of RENDERER_DIRS) {
  const abs = join(SRC_ROOT, d);
  try {
    statSync(abs);
  } catch {
    continue;
  }
  files.push(...walk(abs));
}

/**
 * Strip // line comments and block comments so documentation prose that merely
 * *mentions* `node:fs` (e.g. "this client never imports node:fs") is not a false
 * positive. We keep string literals and code intact so real imports still match.
 */
function stripComments(text) {
  let out = '';
  let i = 0;
  const n = text.length;
  let state = 'code'; // code | line | block | sq | dq | tpl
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
      if (c === '\n') out += c; // preserve line numbering
      i++;
      continue;
    }
    // inside a string: preserve, but we do NOT inspect strings for purity because
    // `require('fs')` appears in strings — however our FORBIDDEN regex already
    // targets require('fs') explicitly, so we must keep strings. We only escape
    // comment detection inside strings, tracking the closing quote.
    if (state === 'sq' && c === '\\') {
      out += c + (next ?? '');
      i += 2;
      continue;
    }
    if (state === 'dq' && c === '\\') {
      out += c + (next ?? '');
      i += 2;
      continue;
    }
    if (state === 'tpl' && c === '\\') {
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

const violations = [];
for (const file of files) {
  const raw = readFileSync(file, 'utf8');
  const text = stripComments(raw);
  const rawLines = raw.split(/\r?\n/);
  const lines = text.split(/\r?\n/);
  lines.forEach((line, i) => {
    for (const { re, label } of FORBIDDEN) {
      if (re.test(line)) {
        violations.push({
          file: relative(APP_ROOT, file),
          line: i + 1,
          label,
          snippet: (rawLines[i] ?? line).trim(),
        });
      }
    }
    if (FS_IMPORT_CALL.test(line) && /fs\./.test(line)) {
      violations.push({
        file: relative(APP_ROOT, file),
        line: i + 1,
        label: 'fs.SYNC_CALL',
        snippet: (rawLines[i] ?? line).trim(),
      });
    }
    if (file.replace(/\\/g, '/').includes('/src/renderer/components/plugins/')) {
      if (/\ballow-same-origin\b/.test(line) || /\ballow-top-navigation\b/.test(line)) {
        violations.push({
          file: relative(APP_ROOT, file),
          line: i + 1,
          label: 'forbidden plugin iframe sandbox flag (allow-same-origin / allow-top-navigation)',
          snippet: (rawLines[i] ?? line).trim(),
        });
      }
    }
  });
}

const scanned = files.map((f) => relative(APP_ROOT, f).split(sep).join('/'));

console.log('=== Tobi Desktop Pure-RPC invariant guard ===');
console.log(`Scanned ${files.length} renderer file(s) under: ${RENDERER_DIRS.join(', ')}`);
for (const s of scanned) console.log(`  · ${s}`);
console.log('');

if (violations.length > 0) {
  console.error(`✗ INVARIANT VIOLATION: ${violations.length} forbidden reference(s) found in renderer code:`);
  for (const v of violations) {
    console.error(`  ✗ ${v.file}:${v.line}  [${v.label}]  ${v.snippet}`);
  }
  console.error('');
  console.error('The renderer MUST NOT use Node fs / child_process / Electron fs.');
  console.error('All workspace/file/git/archive/rollback access MUST go through tobi-app-server JSON-RPC.');
  process.exit(1);
}

if (files.length === 0) {
  console.error('✗ No renderer files found to scan — check SRC_ROOT/RENDERER_DIRS.');
  process.exit(1);
}

console.log('✓ PASS: no node:fs / fs / child_process / node:child_process / execSync /');
console.log('        spawnSync / direct electron imports found in renderer code.');
console.log('✓ Renderer is a pure JSON-RPC client (Pure-RPC Desktop invariant holds).');
process.exit(0);
