/**
 * Dev-mode Python backend file watcher for hot-reloading `tobi-app-server`.
 *
 * Watches `packages/tobi-core`, `packages/tobi-harness`, and `plugins/` when
 * `TOBI_DESKTOP_DEV_URL` is active, deferring restarts while a turn is running.
 */
import * as fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { ServerReloadEvent, TransportStatus } from '../rpc/client';
import type { StdioRpcTransport } from './transport.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const devWatchers: fs.FSWatcher[] = [];
let devWatchTimer: NodeJS.Timeout | null = null;

/** Start watching Python backend source trees in dev mode. */
export function setupDevBackendWatcher(
  transport: StdioRpcTransport,
  onReloaded: (reason: ServerReloadEvent['reason'], status: TransportStatus, file?: string) => void,
): void {
  if (!process.env.TOBI_DESKTOP_DEV_URL || process.env.TOBI_DEV_HOT_RELOAD === '0') {
    return;
  }
  const repoRoot = path.resolve(__dirname, '..', '..', '..', '..');
  const watchDirs = [
    path.join(repoRoot, 'packages', 'tobi-core', 'src'),
    path.join(repoRoot, 'packages', 'tobi-harness', 'src'),
    path.join(repoRoot, 'plugins'),
  ];

  const triggerReload = async (relFile: string) => {
    if (transport.getStatus().mode !== 'spawn') return;
    if (transport.hasActiveTurn()) {
      process.stderr.write(`[tobi-main] deferring backend reload (${relFile}) until active turn finishes\n`);
      transport.deferReload(relFile, (f) => void triggerReload(f));
      return;
    }
    process.stderr.write(`[tobi-main] hot-reloading tobi-app-server (${relFile})\n`);
    const status = await transport.restartSpawn();
    onReloaded('watch', status, relFile);
  };

  for (const dir of watchDirs) {
    if (!fs.existsSync(dir)) continue;
    try {
      const watcher = fs.watch(dir, { recursive: true }, (_eventType, filename) => {
        if (!filename) return;
        const clean = String(filename).replace(/\\/g, '/');
        if (!clean.endsWith('.py') || clean.includes('__pycache__')) return;
        const relFile = path.relative(repoRoot, path.join(dir, clean)).replace(/\\/g, '/');
        if (devWatchTimer) clearTimeout(devWatchTimer);
        devWatchTimer = setTimeout(() => {
          devWatchTimer = null;
          void triggerReload(relFile);
        }, 450);
      });
      devWatchers.push(watcher);
    } catch (e) {
      process.stderr.write(`[tobi-main] failed to watch ${dir}: ${e instanceof Error ? e.message : String(e)}\n`);
    }
  }
}

/** Close all active dev watchers and cancel pending reload timers. */
export function disposeDevWatchers(): void {
  if (devWatchTimer) {
    clearTimeout(devWatchTimer);
    devWatchTimer = null;
  }
  for (const w of devWatchers) {
    try {
      w.close();
    } catch {
      /* ignore */
    }
  }
  devWatchers.length = 0;
}
