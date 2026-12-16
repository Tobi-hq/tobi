// Shared Electron launch helpers for scripts/dev.mjs and scripts/start.mjs.
//
// Two host-environment hazards are handled here:
//
// 1. Inherited variables that break the Electron binary:
//    - ELECTRON_RUN_AS_NODE=1 turns Electron into plain Node
//    - NODE_OPTIONS=--require=<host sandbox shim> is loaded by the Electron
//      main process and crashes it before the app entry runs (0x80000003)
//    - NODE_PATH can resolve a foreign `electron` package
//    Host-injected SANDBOX_*/CODEBUDDY_*/WORKBUDDY_* vars are dropped too.
//
// 2. Electron distributions that live inside the project tree can fail to
//    start on machines where a filesystem filter driver interferes with that
//    tree. We therefore copy the Electron dist once to a cache directory
//    outside the project (%LOCALAPPDATA%\tobi-desktop-electron\<version>) and
//    launch from there, pointing ELECTRON_OVERRIDE_DIST_PATH at the copy.
//    Disable with TOBI_ELECTRON_DIST_CACHE=0; relocate with
//    TOBI_ELECTRON_DIST_CACHE_DIR.
import { createRequire } from 'node:module';
import { basename, dirname, join } from 'node:path';
import { cpSync, existsSync, mkdirSync } from 'node:fs';
import { homedir } from 'node:os';

const require = createRequire(import.meta.url);

/** Variables that must never reach the Electron child process. */
export function sanitizedEnv(extra = {}) {
  const env = { ...process.env, ...extra };
  const dropped = [];
  for (const key of Object.keys(env)) {
    if (
      key === 'ELECTRON_RUN_AS_NODE' ||
      key === 'NODE_OPTIONS' ||
      key === 'NODE_PATH' ||
      /^(SANDBOX|CODEBUDDY|WORKBUDDY)_/.test(key)
    ) {
      dropped.push(key);
      delete env[key];
    }
  }
  return { env, dropped };
}

/**
 * Resolve the Electron binary to launch, optionally from an out-of-tree cache.
 * Returns { bin, overrideDist, cached, version }.
 */
export function resolveElectron({ log = () => {} } = {}) {
  const pkgBin = require('electron');
  if (typeof pkgBin !== 'string') {
    throw new Error('could not resolve the electron binary path');
  }

  let version = 'unknown';
  try {
    version = require('electron/package.json').version;
  } catch {
    /* keep "unknown" */
  }

  if (process.env.TOBI_ELECTRON_DIST_CACHE === '0') {
    log('electron', 'dist cache disabled (TOBI_ELECTRON_DIST_CACHE=0)');
    return { bin: pkgBin, overrideDist: undefined, cached: false, version };
  }

  const cacheRoot =
    process.env.TOBI_ELECTRON_DIST_CACHE_DIR ||
    join(homedir(), 'AppData', 'Local', 'tobi-desktop-electron');
  const cacheDist = join(cacheRoot, `electron-v${version}`);
  const cacheBin = join(cacheDist, basename(pkgBin));

  if (!existsSync(cacheBin)) {
    const srcDist = dirname(pkgBin);
    log('electron', `copying Electron ${version} dist out of the project tree → ${cacheDist}`);
    mkdirSync(cacheRoot, { recursive: true });
    cpSync(srcDist, cacheDist, { recursive: true });
  }

  return { bin: cacheBin, overrideDist: cacheDist, cached: true, version };
}
