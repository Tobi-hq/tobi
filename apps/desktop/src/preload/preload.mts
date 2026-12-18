/**
 * Preload — exposes the typed `window.tobi` bridge to the renderer.
 *
 * `contextIsolation` is ON and `nodeIntegration` is OFF, so the renderer has
 * no access to Node `fs`, `child_process`, or raw IPC channel names. Supports
 * both single notifications and coalesced notification batches.
 */
import { contextBridge, ipcRenderer, webUtils } from 'electron';
import { IpcChannels } from '../rpc/ipc-channels.js';
import type { JsonRpcNotification, JsonRpcResponse } from '../rpc/protocol';
import type {
  CliPathMutationResult,
  CliPathStatus,
  ConnectOptions,
  ServerReloadEvent,
  TobiBridge,
  TransportStatus,
  UpdateCheckResult,
} from '../rpc/client';

const bridge: TobiBridge = {
  platform: process.platform,

  call(method: string, params?: unknown): Promise<JsonRpcResponse> {
    return ipcRenderer.invoke(IpcChannels.RPC_CALL, { method, params: params ?? {} });
  },

  onNotification(listener: (msg: JsonRpcNotification) => void): () => void {
    const handler = (_evt: unknown, msg: JsonRpcNotification) => listener(msg);
    ipcRenderer.on(IpcChannels.RPC_NOTIFICATION, handler);
    return () => {
      ipcRenderer.removeListener(IpcChannels.RPC_NOTIFICATION, handler);
    };
  },

  onNotificationBatch(listener: (msgs: JsonRpcNotification[]) => void): () => void {
    const handler = (_evt: unknown, msgs: JsonRpcNotification[]) => listener(msgs);
    ipcRenderer.on(IpcChannels.RPC_NOTIFICATION_BATCH, handler);
    return () => {
      ipcRenderer.removeListener(IpcChannels.RPC_NOTIFICATION_BATCH, handler);
    };
  },

  getStatus(): Promise<TransportStatus> {
    return ipcRenderer.invoke(IpcChannels.STATUS_GET);
  },

  connect(options?: ConnectOptions): Promise<TransportStatus> {
    return ipcRenderer.invoke(IpcChannels.CONNECT, options);
  },

  disconnect(): Promise<void> {
    return ipcRenderer.invoke(IpcChannels.DISCONNECT);
  },

  restartServer(): Promise<TransportStatus> {
    return ipcRenderer.invoke(IpcChannels.RESTART_SERVER);
  },

  onServerReloaded(listener: (evt: ServerReloadEvent) => void): () => void {
    const handler = (_evt: unknown, evt: ServerReloadEvent) => listener(evt);
    ipcRenderer.on(IpcChannels.SERVER_RELOADED, handler);
    return () => {
      ipcRenderer.removeListener(IpcChannels.SERVER_RELOADED, handler);
    };
  },

  pickWorkspaceDir(): Promise<string | null> {
    return ipcRenderer.invoke(IpcChannels.PICK_WORKSPACE_DIR);
  },

  getPathForFile(file: File): string {
    try {
      return webUtils.getPathForFile(file);
    } catch {
      return '';
    }
  },

  windowMinimize(): Promise<void> {
    return ipcRenderer.invoke(IpcChannels.WINDOW_MINIMIZE);
  },

  windowToggleMaximize(): Promise<void> {
    return ipcRenderer.invoke(IpcChannels.WINDOW_TOGGLE_MAXIMIZE);
  },

  windowClose(): Promise<void> {
    return ipcRenderer.invoke(IpcChannels.WINDOW_CLOSE);
  },

  windowIsMaximized(): Promise<boolean> {
    return ipcRenderer.invoke(IpcChannels.WINDOW_IS_MAXIMIZED);
  },

  onWindowMaximizedChange(listener: (maximized: boolean) => void): () => void {
    const handler = (_evt: unknown, maximized: boolean) => listener(Boolean(maximized));
    ipcRenderer.on(IpcChannels.WINDOW_MAXIMIZED_CHANGED, handler);
    return () => {
      ipcRenderer.removeListener(IpcChannels.WINDOW_MAXIMIZED_CHANGED, handler);
    };
  },

  onWindowNavigate(listener: (direction: 'back' | 'forward') => void): () => void {
    const handler = (_evt: unknown, direction: 'back' | 'forward') => {
      if (direction === 'back' || direction === 'forward') listener(direction);
    };
    ipcRenderer.on(IpcChannels.WINDOW_NAVIGATE, handler);
    return () => {
      ipcRenderer.removeListener(IpcChannels.WINDOW_NAVIGATE, handler);
    };
  },

  openExternal(url: string): Promise<void> {
    return ipcRenderer.invoke(IpcChannels.OPEN_EXTERNAL, url);
  },

  showSystemNotification(opts: { title: string; body?: string; tag?: string }): Promise<void> {
    return ipcRenderer.invoke(IpcChannels.SYSTEM_NOTIFY, opts);
  },

  checkForUpdates(opts: { currentVersion: string; channel: string }): Promise<UpdateCheckResult> {
    return ipcRenderer.invoke(IpcChannels.APP_CHECK_UPDATES, opts);
  },

  getCliPathStatus(): Promise<CliPathStatus> {
    return ipcRenderer.invoke(IpcChannels.CLI_PATH_STATUS);
  },

  installCliInPath(): Promise<CliPathMutationResult> {
    return ipcRenderer.invoke(IpcChannels.CLI_PATH_INSTALL);
  },

  uninstallCliFromPath(): Promise<CliPathMutationResult> {
    return ipcRenderer.invoke(IpcChannels.CLI_PATH_UNINSTALL);
  },
};

contextBridge.exposeInMainWorld('tobi', bridge);
