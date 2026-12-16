/**
 * Electron main-process helper to install/remove the bundled `tobi` CLI symlink
 * into the user's terminal PATH on macOS (`/usr/local/bin`) and Linux (`~/.local/bin`).
 */
import { execFile } from 'node:child_process';
import * as fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import type { CliPathMutationResult, CliPathStatus } from '../rpc/client';

const execFileAsync = promisify(execFile);

interface SymlinkPair {
  name: string;
  src: string;
  dest: string;
}

function getTargetDir(): string {
  if (process.platform === 'darwin') return '/usr/local/bin';
  if (process.platform === 'linux') return path.join(os.homedir(), '.local', 'bin');
  return '';
}

function getBundledCliPaths(): { cli: string; server: string } | null {
  const resources = process.resourcesPath;
  if (!resources) return null;
  const cli = path.join(resources, 'backend', 'tobi');
  if (!fs.existsSync(cli)) return null;
  const server = path.join(resources, 'backend', 'tobi-app-server');
  return { cli, server };
}

function isSymlinkTargeting(linkPath: string, expectedTarget: string): boolean {
  try {
    const stat = fs.lstatSync(linkPath);
    if (!stat.isSymbolicLink()) return false;
    return fs.realpathSync(linkPath) === fs.realpathSync(expectedTarget);
  } catch {
    return false;
  }
}

function buildSymlinkPairs(targetDir: string, cliPath: string, serverPath: string): SymlinkPair[] {
  const pairs: SymlinkPair[] = [
    { name: 'tobi', src: cliPath, dest: path.join(targetDir, 'tobi') },
  ];
  if (fs.existsSync(serverPath)) {
    pairs.push({
      name: 'tobi-app-server',
      src: serverPath,
      dest: path.join(targetDir, 'tobi-app-server'),
    });
  }
  return pairs;
}

function isPermissionError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const code = (err as NodeJS.ErrnoException).code;
  return code === 'EACCES' || code === 'EPERM';
}

function isAdminCancelledError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message : String(err);
  return msg.includes('-128') || msg.toLowerCase().includes('user canceled') || msg.toLowerCase().includes('cancelled');
}

function singleQuoteShell(value: string): string {
  if (/[\0\r\n]/.test(value)) {
    throw new Error('Invalid control character in CLI path.');
  }
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

function escapeAppleScriptString(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
}

async function runMacAdminShell(shellCommand: string): Promise<void> {
  const script = `do shell script "${escapeAppleScriptString(shellCommand)}" with administrator privileges`;
  await execFileAsync('/usr/bin/osascript', ['-e', script]);
}

/** Return the current PATH installation status for the bundled `tobi` CLI. */
export function getCliPathStatus(): CliPathStatus {
  if (process.platform !== 'darwin' && process.platform !== 'linux') {
    return {
      supported: false,
      installed: false,
      targetDir: '',
      linkPath: '',
      bundledCliPath: null,
      reason: 'unsupported_platform',
    };
  }
  const targetDir = getTargetDir();
  const linkPath = path.join(targetDir, 'tobi');
  const bundled = getBundledCliPaths();
  if (!bundled) {
    return {
      supported: false,
      installed: false,
      targetDir,
      linkPath,
      bundledCliPath: null,
      reason: 'not_packaged',
    };
  }
  return {
    supported: true,
    installed: isSymlinkTargeting(linkPath, bundled.cli),
    targetDir,
    linkPath,
    bundledCliPath: bundled.cli,
  };
}

/** Symlink `tobi` (and sibling `tobi-app-server`) into the OS PATH directory. */
export async function installCliInPath(): Promise<CliPathMutationResult> {
  const base = getCliPathStatus();
  if (!base.supported || !base.bundledCliPath) {
    return { ...base, ok: false, error: base.reason ?? 'unsupported' };
  }
  const bundled = getBundledCliPaths();
  if (!bundled) {
    return { ...base, ok: false, error: 'not_packaged' };
  }
  const pairs = buildSymlinkPairs(base.targetDir, bundled.cli, bundled.server);

  try {
    fs.mkdirSync(base.targetDir, { recursive: true });
    for (const pair of pairs) {
      try {
        fs.lstatSync(pair.dest);
        fs.unlinkSync(pair.dest);
      } catch {
        /* destination does not exist */
      }
      fs.symlinkSync(pair.src, pair.dest);
    }
  } catch (err) {
    if (isPermissionError(err) && process.platform === 'darwin') {
      const shellCmd = [
        `mkdir -p ${singleQuoteShell(base.targetDir)}`,
        ...pairs.map((p) => `ln -sfn ${singleQuoteShell(p.src)} ${singleQuoteShell(p.dest)}`),
      ].join(' && ');
      try {
        await runMacAdminShell(shellCmd);
      } catch (adminErr) {
        if (isAdminCancelledError(adminErr)) {
          return { ...getCliPathStatus(), ok: false, cancelled: true };
        }
        return {
          ...getCliPathStatus(),
          ok: false,
          error: adminErr instanceof Error ? adminErr.message : String(adminErr),
        };
      }
    } else {
      return {
        ...getCliPathStatus(),
        ok: false,
        error: err instanceof Error ? err.message : String(err),
      };
    }
  }

  const latest = getCliPathStatus();
  return {
    ...latest,
    ok: latest.installed,
    ...(latest.installed ? {} : { error: 'Symlink verification failed' }),
  };
}

/** Remove `tobi` (and sibling `tobi-app-server`) symlinks if they point to this bundle. */
export async function uninstallCliFromPath(): Promise<CliPathMutationResult> {
  const base = getCliPathStatus();
  if (!base.supported || !base.bundledCliPath) {
    return { ...base, ok: false, error: base.reason ?? 'unsupported' };
  }
  const bundled = getBundledCliPaths();
  if (!bundled) {
    return { ...base, ok: false, error: 'not_packaged' };
  }
  const pairs = buildSymlinkPairs(base.targetDir, bundled.cli, bundled.server).filter((p) =>
    isSymlinkTargeting(p.dest, p.src),
  );
  if (pairs.length === 0) {
    const latest = getCliPathStatus();
    return { ...latest, ok: !latest.installed };
  }

  try {
    for (const pair of pairs) {
      fs.unlinkSync(pair.dest);
    }
  } catch (err) {
    if (isPermissionError(err) && process.platform === 'darwin') {
      const shellCmd = `rm -f ${pairs.map((p) => singleQuoteShell(p.dest)).join(' ')}`;
      try {
        await runMacAdminShell(shellCmd);
      } catch (adminErr) {
        if (isAdminCancelledError(adminErr)) {
          return { ...getCliPathStatus(), ok: false, cancelled: true };
        }
        return {
          ...getCliPathStatus(),
          ok: false,
          error: adminErr instanceof Error ? adminErr.message : String(adminErr),
        };
      }
    } else {
      return {
        ...getCliPathStatus(),
        ok: false,
        error: err instanceof Error ? err.message : String(err),
      };
    }
  }

  const latest = getCliPathStatus();
  return {
    ...latest,
    ok: !latest.installed,
    ...(latest.installed ? { error: 'Symlink still present after removal' } : {}),
  };
}
