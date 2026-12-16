#!/usr/bin/env node
/**
 * Launch the built desktop app.
 *
 *   node scripts/start.mjs        (or: npm start)
 *
 * Wraps `electron .` to sanitise the inherited environment and to launch
 * Electron from an out-of-tree dist copy — see scripts/electron-env.mjs for
 * why both matter on machines with interfering filter drivers / host shims.
 */
import { spawn } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { resolveElectron, sanitizedEnv } from './electron-env.mjs';

const APP_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const log = (tag, msg) => process.stdout.write(`[${tag}] ${msg}\n`);

let electron;
try {
  electron = resolveElectron({ log });
} catch (e) {
  console.error(`[start] ${e instanceof Error ? e.message : String(e)}`);
  process.exit(1);
}

const { env, dropped } = sanitizedEnv(
  electron.overrideDist ? { ELECTRON_OVERRIDE_DIST_PATH: electron.overrideDist } : {},
);
if (dropped.length > 0) log('start', `sanitised inherited env: ${dropped.join(', ')}`);
if (electron.cached) log('start', `Electron ${electron.version} from ${electron.overrideDist}`);

const child = spawn(electron.bin, ['.', ...process.argv.slice(2)], {
  cwd: APP_ROOT,
  env,
  stdio: 'inherit',
  windowsHide: false,
});

child.on('exit', (code, signal) => {
  if (signal) {
    console.error(`[start] electron terminated by signal ${signal}`);
    process.exit(1);
  }
  process.exit(code ?? 0);
});

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => child.kill());
}
