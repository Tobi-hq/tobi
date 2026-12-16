/**
 * Electron IPC handlers — transport, window chrome, folder picker, and OS notifications.
 *
 * Pure transport/UI bridge: never touches workspace files, Git, or archives.
 */
import { type BrowserWindow, dialog, ipcMain, Notification, shell } from 'electron';
import * as fs from 'node:fs';
import { IpcChannels } from '../rpc/ipc-channels.js';
import type { ServerReloadEvent, TransportStatus, UpdateCheckResult } from '../rpc/client';
import {
  getCliPathStatus,
  installCliInPath,
  uninstallCliFromPath,
} from './cliPath.js';
import {
  ensureSharedServerRunning,
  isBundledDaemonStale,
  isLoopbackHost,
  isPidAlive,
  probeRunningDaemon,
  readServerJsonInfo,
  terminateLocalPid,
} from './daemon.js';
import type { StdioRpcTransport } from './transport.js';

async function terminateStaleLocalDaemon(
  oldPid: number | undefined,
  serverJsonPath: string | undefined,
): Promise<void> {
  if (!oldPid || oldPid === process.pid) return;
  await terminateLocalPid(oldPid);
  const waitDeadline = Date.now() + 2500;
  while (Date.now() < waitDeadline && isPidAlive(oldPid)) {
    await new Promise((r) => setTimeout(r, 100));
  }
  if (!isPidAlive(oldPid) && serverJsonPath) {
    const latestInfo = readServerJsonInfo();
    if (latestInfo && latestInfo.pid === oldPid && latestInfo.serverJsonPath === serverJsonPath) {
      try {
        fs.unlinkSync(serverJsonPath);
      } catch {
        /* ignore if already removed */
      }
    }
  }
}

async function restartLocalDaemon(transport: StdioRpcTransport): Promise<TransportStatus> {
  const curEndpoint = transport.getStatus().endpoint;
  let loopback = false;
  if (curEndpoint) {
    try {
      loopback = isLoopbackHost(new URL(curEndpoint).hostname);
    } catch {
      loopback = false;
    }
  }
  if (!loopback) {
    throw new Error('Cannot restart a remote server from Desktop.');
  }

  const serverInfo = readServerJsonInfo();
  transport.disconnect();
  await terminateStaleLocalDaemon(serverInfo?.pid, serverInfo?.serverJsonPath);

  const daemon = await ensureSharedServerRunning();
  if (daemon) {
    return transport.connectAttach(daemon.url, daemon.token);
  }
  return transport.connectSpawn();
}

/** Register all `ipcMain` handlers for RPC, connection lifecycle, and window chrome. */
function parseReleaseVersion(raw: string): { nums: [number, number, number, number]; sha: string } {
  const cleaned = raw.trim().replace(/^v/i, '');
  const dotted = cleaned.match(/^(\d+)\.(\d+)\.(\d+)(?:\.(\d{8}))?(?:-([0-9a-fA-F]{7,40}))?$/);
  if (dotted) {
    return {
      nums: [
        Number(dotted[1]),
        Number(dotted[2]),
        Number(dotted[3]),
        dotted[4] ? Number(dotted[4]) : 0,
      ],
      sha: (dotted[5] ?? '').slice(0, 7).toLowerCase(),
    };
  }
  const semverPre = cleaned.match(/^(\d+)\.(\d+)\.(\d+)-(?:nightly|rc)\.(\d{8})(?:\.([0-9a-fA-F]{7,40}))?$/);
  if (semverPre) {
    return {
      nums: [
        Number(semverPre[1]),
        Number(semverPre[2]),
        Number(semverPre[3]),
        Number(semverPre[4]),
      ],
      sha: (semverPre[5] ?? '').slice(0, 7).toLowerCase(),
    };
  }
  return { nums: [0, 0, 0, 0], sha: '' };
}

function isReleaseNewer(currentRaw: string, candidateRaw: string): boolean {
  const cur = parseReleaseVersion(currentRaw);
  const cand = parseReleaseVersion(candidateRaw);
  for (let i = 0; i < 4; i++) {
    if (cand.nums[i] > cur.nums[i]) return true;
    if (cand.nums[i] < cur.nums[i]) return false;
  }
  if (cand.sha && cur.sha && cand.sha !== cur.sha) {
    return true;
  }
  return false;
}

const GITHUB_RELEASES_API = 'https://api.github.com/repos/Tobi-hq/tobi/releases?per_page=10';

export function registerIpcHandlers(
  transport: StdioRpcTransport,
  getMainWindow: () => BrowserWindow | null,
  pushServerReloaded: (reason: ServerReloadEvent['reason'], status: TransportStatus, file?: string) => void,
  parseSafeExternalUrl: (raw: unknown) => string | null,
): void {
  let autoConnectInFlight: Promise<TransportStatus> | null = null;

  ipcMain.handle(IpcChannels.RPC_CALL, async (_evt, payload: { method: string; params: unknown }) =>
    transport.request(payload.method, payload.params),
  );

  ipcMain.handle(IpcChannels.STATUS_GET, () => transport.getStatus());

  ipcMain.handle(
    IpcChannels.CONNECT,
    async (_evt, options?: { command?: string; endpoint?: string; pairingToken?: string; cwd?: string }) => {
      if (options?.endpoint) {
        return transport.connectAttach(options.endpoint, options.pairingToken);
      }
      const existing = transport.getStatus();
      if (!options?.command && !options?.cwd && existing.connected) {
        return existing;
      }
      if (!options?.command && !options?.cwd) {
        if (autoConnectInFlight) return autoConnectInFlight;
        autoConnectInFlight = (async () => {
          if (process.env.TOBI_DESKTOP_FORCE_SPAWN !== '1') {
            let daemon = await probeRunningDaemon();
            if (daemon && isBundledDaemonStale(daemon)) {
              await terminateStaleLocalDaemon(daemon.pid, daemon.serverJsonPath);
              daemon = null;
            }
            if (!daemon) daemon = await ensureSharedServerRunning();
            if (daemon) {
              const attached = await transport.connectAttach(daemon.url, daemon.token);
              if (attached.connected) return attached;
            }
          }
          return transport.connectSpawn();
        })().finally(() => {
          autoConnectInFlight = null;
        });
        return autoConnectInFlight;
      }
      return transport.connectSpawn(options?.command, options?.cwd);
    },
  );

  ipcMain.handle(IpcChannels.DISCONNECT, () => {
    transport.disconnect();
  });

  ipcMain.handle(IpcChannels.RESTART_SERVER, async () => {
    const status =
      transport.getStatus().mode === 'attach'
        ? await restartLocalDaemon(transport)
        : await transport.restartSpawn();
    pushServerReloaded('manual', status);
    return status;
  });

  ipcMain.handle(IpcChannels.PICK_WORKSPACE_DIR, async () => {
    const win = getMainWindow();
    const opts: Electron.OpenDialogOptions = {
      title: 'Open Workspace Folder',
      properties: ['openDirectory', 'createDirectory'],
    };
    const res = win && !win.isDestroyed() ? await dialog.showOpenDialog(win, opts) : await dialog.showOpenDialog(opts);
    return res.canceled ? null : (res.filePaths[0] ?? null);
  });

  ipcMain.handle(IpcChannels.WINDOW_MINIMIZE, () => {
    getMainWindow()?.minimize();
  });

  ipcMain.handle(IpcChannels.WINDOW_TOGGLE_MAXIMIZE, () => {
    const win = getMainWindow();
    if (!win || win.isDestroyed()) return;
    if (win.isMaximized()) win.unmaximize();
    else win.maximize();
  });

  ipcMain.handle(IpcChannels.WINDOW_CLOSE, () => {
    getMainWindow()?.close();
  });

  ipcMain.handle(IpcChannels.WINDOW_IS_MAXIMIZED, () => {
    const win = getMainWindow();
    return win && !win.isDestroyed() ? win.isMaximized() : false;
  });

  ipcMain.handle(IpcChannels.OPEN_EXTERNAL, async (_evt, url: unknown) => {
    const safe = parseSafeExternalUrl(url);
    if (!safe) return;
    await shell.openExternal(safe);
  });

  ipcMain.handle(IpcChannels.SYSTEM_NOTIFY, (_evt, rawOpts: unknown) => {
    if (!rawOpts || typeof rawOpts !== 'object') return;
    const opts = rawOpts as { title?: unknown; body?: unknown };
    const title = typeof opts.title === 'string' ? opts.title.trim() : '';
    if (!title) return;
    const body = typeof opts.body === 'string' ? opts.body.trim() : undefined;
    if (!Notification.isSupported()) return;
    try {
      const n = new Notification({ title, body });
      n.on('click', () => {
        const win = getMainWindow();
        if (win && !win.isDestroyed()) {
          if (win.isMinimized()) win.restore();
          win.focus();
        }
      });
      n.show();
    } catch {
      /* ignore OS notification failure */
    }
  });

  ipcMain.handle(
    IpcChannels.APP_CHECK_UPDATES,
    async (_evt, rawOpts: unknown): Promise<UpdateCheckResult> => {
      const opts = rawOpts && typeof rawOpts === 'object' ? (rawOpts as Record<string, unknown>) : {};
      const currentVersion =
        typeof opts.currentVersion === 'string' && opts.currentVersion.trim()
          ? opts.currentVersion.trim()
          : '0.1.0';
      const channel =
        typeof opts.channel === 'string' && opts.channel.trim() ? opts.channel.trim() : 'dev';
      try {
        const res = await fetch(GITHUB_RELEASES_API, {
          headers: {
            Accept: 'application/vnd.github+json',
            'User-Agent': `Tobi-Desktop/${currentVersion}`,
          },
          signal: AbortSignal.timeout(6000),
        });
        if (res.status === 404) {
          return { status: 'no_releases', currentVersion, channel };
        }
        if (!res.ok) {
          return {
            status: 'error',
            currentVersion,
            channel,
            error: `HTTP ${res.status}`,
          };
        }
        const items = (await res.json()) as Array<{
          tag_name?: unknown;
          html_url?: unknown;
          draft?: unknown;
          prerelease?: unknown;
        }>;
        if (!Array.isArray(items)) {
          return { status: 'no_releases', currentVersion, channel };
        }
        const allowPrerelease = channel !== 'stable';
        const match = items.find(
          (r) =>
            r &&
            r.draft !== true &&
            (allowPrerelease || r.prerelease !== true) &&
            typeof r.tag_name === 'string' &&
            r.tag_name.trim().length > 0,
        );
        if (!match || typeof match.tag_name !== 'string') {
          return { status: 'no_releases', currentVersion, channel };
        }
        const latestVersion = match.tag_name.trim().replace(/^v/i, '');
        const releaseUrl =
          typeof match.html_url === 'string' && parseSafeExternalUrl(match.html_url)
            ? match.html_url
            : 'https://github.com/Tobi-hq/tobi/releases';
        return {
          status: isReleaseNewer(currentVersion, latestVersion) ? 'update_available' : 'up_to_date',
          currentVersion,
          channel,
          latestVersion,
          releaseUrl,
        };
      } catch (e) {
        return {
          status: 'error',
          currentVersion,
          channel,
          error: e instanceof Error ? e.message : String(e),
        };
      }
    },
  );

  ipcMain.handle(IpcChannels.CLI_PATH_STATUS, () => getCliPathStatus());
  ipcMain.handle(IpcChannels.CLI_PATH_INSTALL, () => installCliInPath());
  ipcMain.handle(IpcChannels.CLI_PATH_UNINSTALL, () => uninstallCliFromPath());
}
