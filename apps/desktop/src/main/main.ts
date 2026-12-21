/**
 * Tobi Desktop — Electron main process entry.
 *
 * Pure JSON-RPC 2.0 transport and window host: creates `BrowserWindow`,
 * forwards coalesced notifications from `StdioRpcTransport`, and wires
 * `registerIpcHandlers`. Never accesses workspace files, Git, or archives.
 */
import { app, BrowserWindow, clipboard, Menu, protocol, shell, type MenuItemConstructorOptions } from 'electron';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import type { ServerReloadEvent, TransportStatus } from '../rpc/client';
import { IpcChannels } from '../rpc/ipc-channels.js';
import { disposeDevWatchers, setupDevBackendWatcher } from './devWatcher.js';
import { registerIpcHandlers } from './ipcHandlers.js';
import { NotificationBatcher } from './notificationBatcher.js';
import { StdioRpcTransport } from './transport.js';

function parseSafeExternalUrl(raw: unknown): string | null {
  if (typeof raw !== 'string') return null;
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return null;
  }
  if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
    return parsed.toString();
  }
  if (parsed.protocol === 'mailto:') {
    const addr = parsed.pathname.trim();
    if (/^[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+$/.test(addr) && !parsed.search && !parsed.hash) {
      return `mailto:${addr}`;
    }
  }
  return null;
}

const __dirname = path.dirname(fileURLToPath(import.meta.url));
// Preserve the original Electron userData directory (`@tobi-hq/desktop`) when
// setting the display name so existing localStorage (onboarding, archived/deleted
// thread lists, preferences) stays intact across upgrades.
const preservedUserData = app.getPath('userData');
app.setName('Tobi Desktop');
app.setPath('userData', preservedUserData);
const transport = new StdioRpcTransport();
let mainWindow: BrowserWindow | null = null;

const WIDGET_HOST_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none';";

const WIDGET_SANDBOX_BOOTSTRAP_HTML = `<!doctype html>
<html><head><meta charset="utf-8"><meta name="color-scheme" content="light dark"><meta http-equiv="Content-Security-Policy" content="${WIDGET_HOST_CSP}"></head>
<body style="margin:0;background:transparent">
<script>
(() => {
  let rendered = false;
  window.addEventListener('message', (ev) => {
    const d = ev && ev.data;
    if (rendered || !d || d.type !== 'tobi:widget:render' || typeof d.html !== 'string') return;
    rendered = true;
    document.open('text/html', 'replace');
    document.write(d.html);
    document.close();
  });
  if (window.parent) {
    window.parent.postMessage({ type: 'tobi:widget:ready' }, '*');
  }
})();
</script>
</body></html>`;

protocol.registerSchemesAsPrivileged([
  {
    scheme: 'tobi-widget',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: false,
      corsEnabled: false,
    },
  },
]);

const notificationBatcher = new NotificationBatcher((msgs) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (msgs.length === 1) {
    mainWindow.webContents.send(IpcChannels.RPC_NOTIFICATION, msgs[0]);
  } else if (msgs.length > 1) {
    mainWindow.webContents.send(IpcChannels.RPC_NOTIFICATION_BATCH, msgs);
  }
});

function pushServerReloaded(
  reason: ServerReloadEvent['reason'],
  status: TransportStatus,
  file?: string,
): void {
  if (mainWindow && !mainWindow.isDestroyed()) {
    const payload: ServerReloadEvent = { reason, file, status };
    mainWindow.webContents.send(IpcChannels.SERVER_RELOADED, payload);
  }
}

function createWindow(): void {
  const distIconPath = path.join(__dirname, '..', '..', 'dist', 'tobi-icon.png');
  const publicIconPath = path.join(__dirname, '..', '..', 'public', 'tobi-icon.png');
  const windowIconPath = fs.existsSync(distIconPath)
    ? distIconPath
    : fs.existsSync(publicIconPath)
      ? publicIconPath
      : undefined;

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 640,
    frame: false,
    titleBarStyle: 'hidden',
    ...(process.platform === 'darwin' ? { trafficLightPosition: { x: 16, y: 15 } } : {}),
    backgroundColor: '#FCF8F9',
    icon: windowIconPath,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, '..', 'preload', 'preload.mjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      webSecurity: true,
    },
  });

  mainWindow.once('ready-to-show', () => mainWindow?.show());

  const pushMaximized = (maximized: boolean) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send(IpcChannels.WINDOW_MAXIMIZED_CHANGED, maximized);
    }
  };
  mainWindow.on('maximize', () => pushMaximized(true));
  mainWindow.on('unmaximize', () => pushMaximized(false));

  const pushNavigate = (direction: 'back' | 'forward') => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send(IpcChannels.WINDOW_NAVIGATE, direction);
    }
  };
  mainWindow.on('app-command', (_evt, cmd) => {
    if (cmd === 'browser-backward') pushNavigate('back');
    else if (cmd === 'browser-forward') pushNavigate('forward');
  });
  mainWindow.on('swipe', (_evt, direction) => {
    if (direction === 'left') pushNavigate('back');
    else if (direction === 'right') pushNavigate('forward');
  });

  mainWindow.webContents.on('preload-error', (_evt, preloadPath, error) => {
    process.stderr.write(`[tobi-main] preload failed: ${preloadPath}: ${error?.message ?? error}\n`);
  });
  mainWindow.webContents.on('console-message', (_evt, level, message, line, sourceId) => {
    if (level >= 2) {
      process.stderr.write(`[tobi-renderer] ${message} (${sourceId}:${line})\n`);
    }
  });

  mainWindow.webContents.on('context-menu', (_evt, params) => {
    if (!params.isEditable) {
      const template: MenuItemConstructorOptions[] = [];
      if (params.selectionText.trim() || params.editFlags.canCopy) {
        template.push({ role: 'copy', enabled: true });
      }
      if (params.linkURL) {
        const safeLink = parseSafeExternalUrl(params.linkURL);
        if (template.length > 0) template.push({ type: 'separator' });
        if (safeLink) {
          template.push({
            label: 'Open Link',
            click: () => void shell.openExternal(safeLink),
          });
        }
        template.push({
          label: 'Copy Link',
          click: () => clipboard.writeText(params.linkURL),
        });
      }
      if (template.length > 0) {
        Menu.buildFromTemplate(template).popup({ window: mainWindow ?? undefined });
      }
      return;
    }
    const template: MenuItemConstructorOptions[] = [];
    if (params.misspelledWord && params.dictionarySuggestions.length > 0) {
      for (const suggestion of params.dictionarySuggestions.slice(0, 5)) {
        template.push({
          label: suggestion,
          click: () => mainWindow?.webContents.replaceMisspelling(suggestion),
        });
      }
      template.push({ type: 'separator' });
    }
    template.push(
      { role: 'undo', enabled: params.editFlags.canUndo },
      { role: 'redo', enabled: params.editFlags.canRedo },
      { type: 'separator' },
      { role: 'cut', enabled: params.editFlags.canCut },
      { role: 'copy', enabled: params.editFlags.canCopy },
      { role: 'paste', enabled: params.editFlags.canPaste },
      { role: 'pasteAndMatchStyle', enabled: params.editFlags.canPaste },
      { role: 'delete', enabled: params.editFlags.canDelete },
      { type: 'separator' },
      { role: 'selectAll', enabled: params.editFlags.canSelectAll },
    );
    Menu.buildFromTemplate(template).popup({ window: mainWindow ?? undefined });
  });

  transport.setNotificationHandler((msg) => notificationBatcher.push(msg));

  const devUrl = process.env.TOBI_DESKTOP_DEV_URL;
  const allowedOrigin = devUrl
    ? (() => {
        try {
          return new URL(devUrl).origin;
        } catch {
          return null;
        }
      })()
    : null;
  const prodIndexUrl = pathToFileURL(
    path.join(__dirname, '..', '..', 'dist', 'index.html'),
  ).href;

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    const safe = parseSafeExternalUrl(url);
    if (safe) void shell.openExternal(safe);
    return { action: 'deny' };
  });

  mainWindow.webContents.on('will-navigate', (evt, url) => {
    try {
      const target = new URL(url);
      if (allowedOrigin && target.origin === allowedOrigin) return;
      if (!allowedOrigin && target.href.split('#')[0] === prodIndexUrl) return;
    } catch {
      /* block malformed URLs */
    }
    evt.preventDefault();
    const safe = parseSafeExternalUrl(url);
    if (safe) void shell.openExternal(safe);
  });

  if (devUrl) {
    void mainWindow.loadURL(devUrl);
    mainWindow.webContents.openDevTools({ mode: 'detach' });
  } else {
    void mainWindow.loadFile(path.join(__dirname, '..', '..', 'dist', 'index.html'));
  }
}

registerIpcHandlers(transport, () => mainWindow, pushServerReloaded, parseSafeExternalUrl);

app.whenReady().then(() => {
  protocol.handle('tobi-widget', () => {
    return new Response(WIDGET_SANDBOX_BOOTSTRAP_HTML, {
      status: 200,
      headers: {
        'Content-Type': 'text/html; charset=utf-8',
        'Content-Security-Policy': WIDGET_HOST_CSP,
        'Cache-Control': 'no-store',
      },
    });
  });
  createWindow();
  setupDevBackendWatcher(transport, pushServerReloaded);
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', () => {
  disposeDevWatchers();
  notificationBatcher.dispose();
  transport.disconnect();
});
