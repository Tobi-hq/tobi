/**
 * Shared IPC channel names between Electron main, preload, and renderer.
 * Kept in `src/rpc` so both Node-side and renderer-side code import the same
 * constants. Pure data — zero filesystem or Electron imports.
 */
export const IpcChannels = {
  /** renderer -> main: JSON-RPC request. Payload: { method, params }. */
  RPC_CALL: 'tobi:rpc:call',
  /** main -> renderer: single server notification. Payload: JsonRpcNotification. */
  RPC_NOTIFICATION: 'tobi:rpc:notification',
  /** main -> renderer: coalesced batch of server notifications. Payload: JsonRpcNotification[]. */
  RPC_NOTIFICATION_BATCH: 'tobi:rpc:notification-batch',
  /** renderer -> main: transport status. */
  STATUS_GET: 'tobi:transport:status',
  /** renderer -> main: connect (spawn or attach). */
  CONNECT: 'tobi:transport:connect',
  /** renderer -> main: disconnect. */
  DISCONNECT: 'tobi:transport:disconnect',
  /** renderer -> main: restart local spawned app-server. */
  RESTART_SERVER: 'tobi:transport:restart',
  /** main -> renderer: backend was hot-reloaded or manually restarted. */
  SERVER_RELOADED: 'tobi:transport:reloaded',
  /** renderer -> main: open OS folder picker (returns chosen path string only, never reads workspace files). */
  PICK_WORKSPACE_DIR: 'tobi:ui:pick-workspace-dir',
  /** renderer -> main: minimize the window (frameless chrome). */
  WINDOW_MINIMIZE: 'tobi:window:minimize',
  /** renderer -> main: toggle maximize / restore. */
  WINDOW_TOGGLE_MAXIMIZE: 'tobi:window:toggle-maximize',
  /** renderer -> main: close the window. */
  WINDOW_CLOSE: 'tobi:window:close',
  /** renderer -> main: current maximized state (initial value for the chrome). */
  WINDOW_IS_MAXIMIZED: 'tobi:window:is-maximized',
  /** main -> renderer: maximized state changed. Payload: boolean. */
  WINDOW_MAXIMIZED_CHANGED: 'tobi:window:maximized-changed',
  /** main -> renderer: OS hardware back/forward navigation (mouse side buttons / macOS swipe). */
  WINDOW_NAVIGATE: 'tobi:window:navigate',
  /** renderer -> main: open an http(s) URL in the user's browser. */
  OPEN_EXTERNAL: 'tobi:window:open-external',
  /** renderer -> main: trigger a native OS notification when unfocused/backgrounded. */
  SYSTEM_NOTIFY: 'tobi:ui:system-notify',
  /** renderer -> main: check GitHub Releases for newer Tobi Desktop builds. */
  APP_CHECK_UPDATES: 'tobi:app:check-updates',
  /** renderer -> main: check whether the bundled `tobi` CLI is installed in PATH. */
  CLI_PATH_STATUS: 'tobi:cli:path-status',
  /** renderer -> main: install symlinks for the bundled `tobi` CLI into PATH. */
  CLI_PATH_INSTALL: 'tobi:cli:path-install',
  /** renderer -> main: remove bundled `tobi` CLI symlinks from PATH. */
  CLI_PATH_UNINSTALL: 'tobi:cli:path-uninstall',
} as const;

export type IpcChannel = (typeof IpcChannels)[keyof typeof IpcChannels];
