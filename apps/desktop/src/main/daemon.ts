/**
 * Shared daemon discovery, spawning, and local restart helpers for main process.
 *
 * Probes `~/.tobi/run/server.json` (respecting `TOBI_HOME`) and `/health` so
 * Tobi Desktop attaches to an already-running `tobi daemon` / `tobi serve`
 * before falling back to spawning its own process.
 */
import { spawn } from 'node:child_process';
import * as fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export interface ServerJsonInfo {
  serverJsonPath: string;
  url: string;
  token?: string;
  pid?: number;
  executable?: string;
  executableMtimeMs?: number;
  executableSize?: number;
  frozen?: boolean;
}

/** Return the packaged bundled `tobi-app-server` binary path if present on disk. */
export function getBundledBackendBinaryPath(): string | null {
  if (!process.resourcesPath) return null;
  const binName = process.platform === 'win32' ? 'tobi-app-server.exe' : 'tobi-app-server';
  const candidate = path.join(process.resourcesPath, 'backend', binName);
  return fs.existsSync(candidate) ? candidate : null;
}

/** Resolve candidate `[executable, args]` pairs for launching `tobi-app-server`. */
export function getAppServerCandidates(
  command?: string,
  mode: 'stdio' | 'http' = 'stdio',
): Array<[string, string[]]> {
  const modeArgs = mode === 'http' ? ['--host', '127.0.0.1', '--port', '0'] : ['--stdio'];
  if (command) {
    return [[command, modeArgs]];
  }
  const envBin = process.env.TOBI_APP_SERVER_BIN;
  const isWin = process.platform === 'win32';
  const venvBinDir = path.resolve(__dirname, '..', '..', '..', '..', '.venv', isWin ? 'Scripts' : 'bin');
  const pythonwBin = path.join(venvBinDir, 'pythonw.exe');
  const bundledBackendBin = getBundledBackendBinaryPath();
  const bundledCandidate: Array<[string, string[]]> =
    bundledBackendBin ? [[bundledBackendBin, modeArgs]] : [];
  const fallbacks: Array<[string, string[]]> =
    isWin && mode === 'http'
      ? [
          ...bundledCandidate,
          [pythonwBin, ['-m', 'tobi_harness.app_server', ...modeArgs]],
          ['tobi-app-server', modeArgs],
          [path.join(venvBinDir, 'tobi-app-server.exe'), modeArgs],
          [path.join(venvBinDir, 'python.exe'), ['-m', 'tobi_harness.app_server', ...modeArgs]],
        ]
      : [
          ...bundledCandidate,
          ['tobi-app-server', modeArgs],
          [path.join(venvBinDir, isWin ? 'tobi-app-server.exe' : 'tobi-app-server'), modeArgs],
          [path.join(venvBinDir, isWin ? 'python.exe' : 'python'), ['-m', 'tobi_harness.app_server', ...modeArgs]],
        ];

  if (envBin) {
    const siblings: Array<[string, string[]]> = [];
    if (isWin && mode === 'http' && path.basename(envBin).toLowerCase() === 'tobi-app-server.exe') {
      const siblingPythonw = path.join(path.dirname(envBin), 'pythonw.exe');
      if (fs.existsSync(siblingPythonw)) {
        siblings.push([siblingPythonw, ['-m', 'tobi_harness.app_server', ...modeArgs]]);
      }
    }
    return [...siblings, [envBin, modeArgs], ...fallbacks];
  }
  return fallbacks;
}

/** Return true when `hostname` refers to the local loopback interface. */
export function isLoopbackHost(hostname: string): boolean {
  const h = hostname.toLowerCase();
  return h === '127.0.0.1' || h === 'localhost' || h === '::1' || h === '[::1]';
}

/** Read and validate `~/.tobi/run/server.json` if present and loopback-scoped. */
export function readServerJsonInfo(): ServerJsonInfo | null {
  const tobiHome = process.env.TOBI_HOME?.trim() || path.join(os.homedir(), '.tobi');
  const serverJsonPath = path.join(tobiHome, 'run', 'server.json');
  let raw: string;
  try {
    raw = fs.readFileSync(serverJsonPath, 'utf8');
  } catch {
    return null;
  }
  let parsedInfo: unknown;
  try {
    parsedInfo = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!parsedInfo || typeof parsedInfo !== 'object') return null;
  const info = parsedInfo as Record<string, unknown>;
  const urlStr = typeof info.url === 'string' ? info.url.trim() : '';
  if (!urlStr) return null;
  let parsedUrl: URL;
  try {
    parsedUrl = new URL(urlStr);
  } catch {
    return null;
  }
  if (
    (parsedUrl.protocol !== 'http:' && parsedUrl.protocol !== 'https:') ||
    !isLoopbackHost(parsedUrl.hostname)
  ) {
    return null;
  }
  const token = typeof info.token === 'string' && info.token.trim() ? info.token.trim() : undefined;
  const pid =
    typeof info.pid === 'number' && Number.isInteger(info.pid) && info.pid > 0 ? info.pid : undefined;
  const executable =
    typeof info.executable === 'string' && info.executable.trim() ? info.executable.trim() : undefined;
  const executableMtimeMs =
    typeof info.executable_mtime_ms === 'number' && Number.isFinite(info.executable_mtime_ms)
      ? info.executable_mtime_ms
      : undefined;
  const executableSize =
    typeof info.executable_size === 'number' && Number.isFinite(info.executable_size)
      ? info.executable_size
      : undefined;
  const frozen = typeof info.frozen === 'boolean' ? info.frozen : undefined;
  return {
    serverJsonPath,
    url: parsedUrl.toString().replace(/\/$/, ''),
    token,
    pid,
    executable,
    executableMtimeMs,
    executableSize,
    frozen,
  };
}

/** Check whether an OS PID is currently alive. */
export function isPidAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    const code = (err as NodeJS.ErrnoException | null)?.code;
    return code === 'EPERM';
  }
}

/** Gracefully terminate a local daemon PID, escalating to force kill if needed. */
export async function terminateLocalPid(pid: number): Promise<void> {
  if (process.platform === 'win32') {
    try {
      process.kill(pid);
    } catch {
      /* fall through to taskkill check */
    }
    await new Promise((r) => setTimeout(r, 250));
    if (!isPidAlive(pid)) return;
    await new Promise<void>((resolve) => {
      const killer = spawn('taskkill', ['/PID', String(pid), '/T', '/F'], {
        windowsHide: true,
        stdio: 'ignore',
      });
      killer.once('close', () => resolve());
      killer.once('error', () => resolve());
    });
    return;
  }

  try {
    process.kill(pid, 'SIGTERM');
  } catch {
    return;
  }
  const deadline = Date.now() + 2000;
  while (Date.now() < deadline) {
    if (!isPidAlive(pid)) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  if (isPidAlive(pid)) {
    try {
      process.kill(pid, 'SIGKILL');
    } catch {
      /* already exited */
    }
  }
}

/**
 * Return true when packaged Desktop bundles a newer/different `tobi-app-server`
 * binary than the already-running local daemon described by `info`.
 */
export function isBundledDaemonStale(
  info: Pick<ServerJsonInfo, 'executable' | 'executableMtimeMs' | 'executableSize'>,
): boolean {
  if (process.env.TOBI_APP_SERVER_BIN?.trim()) return false;
  const bundled = getBundledBackendBinaryPath();
  if (!bundled) return false;

  let bundledReal: string;
  let stat: fs.Stats;
  try {
    bundledReal = fs.realpathSync(bundled);
    stat = fs.statSync(bundledReal);
  } catch {
    return false;
  }

  if (
    !info.executable ||
    typeof info.executableMtimeMs !== 'number' ||
    typeof info.executableSize !== 'number'
  ) {
    return true;
  }

  let runningReal: string;
  try {
    runningReal = fs.realpathSync(info.executable);
  } catch {
    runningReal = path.resolve(info.executable);
  }

  const norm = (p: string) => (process.platform === 'win32' ? p.toLowerCase() : p);
  if (norm(runningReal) !== norm(bundledReal)) return true;
  if (info.executableSize !== stat.size) return true;
  if (Math.abs(info.executableMtimeMs - Math.floor(stat.mtimeMs)) > 1) return true;
  return false;
}

/** Probe an already-running local `tobi-app-server` HTTP daemon via `/health`. */
export async function probeRunningDaemon(): Promise<ServerJsonInfo | null> {
  const info = readServerJsonInfo();
  if (!info) return null;
  try {
    const healthUrl = new URL('/health', info.url).toString();
    const res = await fetch(healthUrl, {
      method: 'GET',
      signal: AbortSignal.timeout(750),
    });
    if (!res.ok) return null;
    const body = (await res.json()) as { status?: unknown };
    if (body?.status !== 'ok') return null;
    return info;
  } catch {
    return null;
  }
}

function spawnDetachedCandidate(cmd: string, args: string[]): Promise<boolean> {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(cmd, args, {
        detached: true,
        stdio: 'ignore',
        env: { ...process.env, TOBI_CLIENT: 'tobi-desktop' },
        windowsHide: true,
      });
    } catch {
      resolve(false);
      return;
    }
    const onSpawn = () => {
      child.removeListener('error', onError);
      child.unref();
      resolve(true);
    };
    const onError = () => {
      child.removeListener('spawn', onSpawn);
      resolve(false);
    };
    child.once('spawn', onSpawn);
    child.once('error', onError);
  });
}

/** Launch the shared HTTP `tobi-app-server` daemon if not running and wait for `/health`. */
export async function ensureSharedServerRunning(): Promise<ServerJsonInfo | null> {
  const candidates = getAppServerCandidates(undefined, 'http');
  let launched = false;
  for (const [cmd, args] of candidates) {
    if (await spawnDetachedCandidate(cmd, args)) {
      launched = true;
      break;
    }
  }
  if (!launched) return null;

  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const info = await probeRunningDaemon();
    if (info) return info;
    await new Promise((r) => setTimeout(r, 100));
  }
  return null;
}
