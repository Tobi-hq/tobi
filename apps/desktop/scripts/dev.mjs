#!/usr/bin/env node
/**
 * One-command desktop dev loop.
 *
 *   node scripts/dev.mjs        (or: npm run dev)
 *
 * Runs the three processes the desktop app needs and wires them together:
 *   1. `tsc --watch`  — recompiles Electron main/preload into dist-electron/
 *   2. `vite`         — renderer dev server with HMR
 *   3. `electron`     — launched only once Vite is actually serving, with
 *                       TOBI_DESKTOP_DEV_URL pointing at the *detected* port
 *
 * Why this exists: previously `npm run dev` started Vite only, so you had to
 * open a second shell, hard-code the dev URL (which breaks whenever Vite picks
 * another port), and re-run `npm run build` by hand after every main/preload
 * edit — the Electron process was always running stale code.
 *
 * Dependency-free: only node builtins, so it works without extra npm packages.
 */
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { existsSync } from 'node:fs';
import { resolveElectron, sanitizedEnv } from './electron-env.mjs';

const require = createRequire(import.meta.url);
const APP_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

const isWin = process.platform === 'win32';
const children = new Set();
let shuttingDown = false;

function log(tag, msg) {
  process.stdout.write(`[${tag}] ${msg}\n`);
}

/** Remove ANSI colour/bold sequences so URLs can be parsed from CLI output. */
function stripAnsi(s) {
  // eslint-disable-next-line no-control-regex
  return s.replace(/\u001B\[[0-9;]*m/g, '');
}

function killAll() {
  for (const c of children) {
    try {
      c.kill();
    } catch {
      /* already gone */
    }
  }
  children.clear();
}

function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  killAll();
  process.exit(code);
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));

/** Spawn a child that dies with the orchestrator. */
function run(tag, command, args, opts = {}) {
  const child = spawn(command, args, {
    cwd: APP_ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
    ...opts,
  });
  children.add(child);
  child.on('exit', () => children.delete(child));
  child.stderr?.on('data', (d) => process.stdout.write(`[${tag}] ${d}`));
  return child;
}

function resolveTool(relPath) {
  const p = join(APP_ROOT, 'node_modules', relPath);
  if (!existsSync(p)) {
    log('dev', `missing ${relPath} — run \`npm install\` in apps/desktop first`);
    shutdown(1);
  }
  return p;
}

const TSC = resolveTool(join('typescript', 'bin', 'tsc'));
const VITE = resolveTool(join('vite', 'bin', 'vite.js'));
// Resolved lazily below, after the renderer is up.

// ---------------------------------------------------------------------------
// 1. main/preload watcher
// ---------------------------------------------------------------------------
log('main', 'tsc --watch (main + preload → dist-electron/)');
const tsc = run('main', process.execPath, [TSC, '-p', 'tsconfig.node.json', '--watch', '--preserveWatchOutput']);
tsc.stdout.on('data', (d) => process.stdout.write(`[main] ${d}`));

// ---------------------------------------------------------------------------
// 2. vite dev server
// ---------------------------------------------------------------------------
log('vite', 'starting renderer dev server…');
const vite = run('vite', process.execPath, [VITE, '--host', '127.0.0.1']);

let devUrl = null;
const urlWaiters = [];
vite.stdout.on('data', (chunk) => {
  const text = String(chunk);
  process.stdout.write(`[vite] ${text}`);
  if (devUrl) return;
  // Vite colourises the port (`http://127.0.0.1:\x1b[1m5273\x1b[22m/`), so the
  // escape codes must be stripped before matching.
  const m = /(https?:\/\/(?:localhost|127\.0\.0\.1):\d+)/.exec(stripAnsi(text));
  if (m) {
    devUrl = m[1];
    log('dev', `renderer ready at ${devUrl}`);
    for (const w of urlWaiters.splice(0)) w(devUrl);
  }
});

const waitForDevUrl = () =>
  new Promise((resolve, reject) => {
    if (devUrl) return resolve(devUrl);
    const timer = setTimeout(() => reject(new Error('timed out waiting for Vite')), 60_000);
    urlWaiters.push((u) => {
      clearTimeout(timer);
      resolve(u);
    });
    vite.on('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`vite exited early (code ${code})`));
    });
  });

// ---------------------------------------------------------------------------
// 3. electron, once the renderer is reachable
// ---------------------------------------------------------------------------
try {
  const url = await waitForDevUrl();
  log('app', `launching Electron against ${url}`);

  const electron = resolveElectron({ log: (t, m) => log(t, m) });
  if (electron.cached) {
    log('app', `Electron ${electron.version} launched from out-of-tree dist: ${electron.overrideDist}`);
  }

  const { env: childEnv, dropped } = sanitizedEnv({
    TOBI_DESKTOP_DEV_URL: url,
    ...(electron.overrideDist ? { ELECTRON_OVERRIDE_DIST_PATH: electron.overrideDist } : {}),
  });
  if (dropped.length > 0) {
    log('app', `sanitised inherited env: ${dropped.join(', ')}`);
  }

  const app = run('app', electron.bin, ['.'], {
    env: childEnv,
    stdio: 'inherit',
    // Electron needs a real console handle on Windows.
    windowsHide: false,
  });
  app.on('exit', (code) => {
    log('app', `Electron exited (code ${code ?? 0}) — stopping dev loop`);
    shutdown(code ?? 0);
  });
} catch (e) {
  log('dev', e instanceof Error ? e.message : String(e));
  shutdown(1);
}

// Keep the orchestrator alive while the children run.
if (isWin) {
  // On Windows the Electron binary detaches from the console; keep the event
  // loop alive until it exits.
  setInterval(() => {}, 1 << 30);
}
