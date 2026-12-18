/**
 * Typed JSON-RPC client for `tobi-app-server`.
 *
 * Pure transport: never imports `node:fs`, `node:child_process`, or Electron
 * directly. Routes all calls through `window.tobi` (`TobiBridge`) and delivers
 * ordered, de-duplicated `thread.event` streams (single or batched).
 */
import type {
  ExtensionRpcMethod,
  JsonRpcMessage,
  JsonRpcNotification,
  JsonRpcResponse,
  RpcMethod,
  RpcParams,
  RpcResult,
  ThreadEventParams,
} from './protocol';
import { RpcErrorCode, TobiRpcError } from './protocol';
import { parseThreadEventNotification } from './parse.mjs';

export interface ServerReloadEvent {
  reason: 'manual' | 'watch';
  file?: string;
  status: TransportStatus;
}

export interface UpdateCheckResult {
  status: 'up_to_date' | 'update_available' | 'no_releases' | 'error';
  currentVersion: string;
  channel: string;
  latestVersion?: string;
  releaseUrl?: string;
  error?: string;
}

export interface CliPathStatus {
  supported: boolean;
  installed: boolean;
  targetDir: string;
  linkPath: string;
  bundledCliPath: string | null;
  reason?: 'unsupported_platform' | 'not_packaged';
}

export interface CliPathMutationResult extends CliPathStatus {
  ok: boolean;
  cancelled?: boolean;
  error?: string;
}

/** Shape exposed by the preload bridge on `window.tobi`. */
export interface TobiBridge {
  /** Send a JSON-RPC request to tobi-app-server and resolve its result. */
  call(method: string, params?: unknown): Promise<JsonRpcResponse>;
  /** Subscribe to single server->client notifications. */
  onNotification(listener: (msg: JsonRpcNotification) => void): () => void;
  /** Subscribe to coalesced batches of server->client notifications. */
  onNotificationBatch?: (listener: (msgs: JsonRpcNotification[]) => void) => () => void;
  /** Connection / transport status from the main process. */
  getStatus(): Promise<TransportStatus>;
  /** Request the main process spawn/attach a managed tobi-app-server. */
  connect(options?: ConnectOptions): Promise<TransportStatus>;
  /** Detach / close. */
  disconnect(): Promise<void>;
  /** Restart the local managed tobi-app-server child process cleanly. */
  restartServer?: () => Promise<TransportStatus>;
  /** Subscribe to main-process backend reload notifications. */
  onServerReloaded?: (listener: (evt: ServerReloadEvent) => void) => () => void;
  /** Subscribe to OS hardware back/forward navigation (mouse side buttons / macOS swipe). */
  onWindowNavigate?: (listener: (direction: 'back' | 'forward') => void) => () => void;
  /** Open a native OS folder picker and return the chosen path (or null if cancelled). */
  pickWorkspaceDir?: () => Promise<string | null>;
  /** Resolve the host filesystem path of a dropped `File` (via Electron `webUtils`). */
  getPathForFile?: (file: File) => string;
  /** Frameless window chrome controls. Absent outside Electron. */
  windowMinimize?: () => Promise<void>;
  windowToggleMaximize?: () => Promise<void>;
  windowClose?: () => Promise<void>;
  /** Current maximized state, so the chrome can show restore vs maximize. */
  windowIsMaximized?: () => Promise<boolean>;
  /** Subscribe to maximize / restore changes; returns an unsubscribe fn. */
  onWindowMaximizedChange?: (listener: (maximized: boolean) => void) => () => void;
  /** Open an http(s) URL in the OS browser (main validates the protocol). */
  openExternal?: (url: string) => Promise<void>;
  /** Show a native OS notification (used when unfocused/hidden). */
  showSystemNotification?: (opts: { title: string; body?: string; tag?: string }) => Promise<void>;
  /** Check GitHub Releases for newer Tobi Desktop builds. */
  checkForUpdates?: (opts: { currentVersion: string; channel: string }) => Promise<UpdateCheckResult>;
  /** Operating system platform (e.g. 'darwin', 'win32', 'linux') when running in Electron. */
  platform?: string;
  /** Inspect whether the bundled `tobi` CLI is symlinked in PATH (macOS / Linux). */
  getCliPathStatus?: () => Promise<CliPathStatus>;
  /** Symlink the bundled `tobi` CLI into PATH (macOS / Linux). */
  installCliInPath?: () => Promise<CliPathMutationResult>;
  /** Remove bundled `tobi` CLI symlinks from PATH (macOS / Linux). */
  uninstallCliFromPath?: () => Promise<CliPathMutationResult>;
}

export interface TransportStatus {
  connected: boolean;
  endpoint?: string;
  mode?: 'spawn' | 'attach';
  error?: string | null;
}

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);

/**
 * Return true when Tobi Desktop controls the backend process locally — either a
 * spawned stdio child or a local loopback shared daemon.
 */
export function isLocalRestartableTransport(status?: TransportStatus): boolean {
  if (!status) return false;
  if (status.mode === 'spawn') return true;
  if (status.mode === 'attach' && status.endpoint) {
    try {
      const parsed = new URL(status.endpoint);
      return LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase());
    } catch {
      return false;
    }
  }
  return false;
}

export interface ConnectOptions {
  /** Absolute path to tobi-app-server executable (spawn mode). */
  command?: string;
  /** Attach to an already-running endpoint (HTTP+WS) instead of spawning. */
  endpoint?: string;
  /** Pairing token for HTTP+WS attach mode. */
  pairingToken?: string;
  cwd?: string;
}

declare global {
  interface Window {
    tobi: TobiBridge;
  }
}

/** Listener for normalized, ordered thread events. */
export type ThreadEventListener = (params: ThreadEventParams) => void;
/** Listener for batched normalized, ordered thread events. */
export type ThreadEventBatchListener = (events: ThreadEventParams[]) => void;
/** Listener for general server->client notifications (automation.*, approval.*, etc.). */
export type ServerNotificationListener = (msg: JsonRpcNotification) => void;

/**
 * High-level typed RPC client (one instance per renderer).
 *
 * Provides typed `call`, `attachThread` with `since_seq` replay deduplication,
 * and both per-event (`onThreadEvent`) and batched (`onThreadEventBatch`)
 * listeners.
 */
export class TobiRpcClient {
  private bridge: TobiBridge;
  private nextId = 1;
  private lastSeq = new Map<string, number>();
  private liveThreads = new Set<string>();
  private attachBuffers = new Map<string, Set<ThreadEventParams[]>>();
  private threadListeners = new Set<ThreadEventListener>();
  private threadBatchListeners = new Set<ThreadEventBatchListener>();
  private notificationListeners = new Set<ServerNotificationListener>();
  private unsubNotification: (() => void) | null = null;
  private unsubBatch: (() => void) | null = null;

  constructor(bridge: TobiBridge) {
    this.bridge = bridge;
  }

  /** Begin listening to server notifications and normalizing thread events. */
  start(): void {
    if (this.unsubNotification) return;
    this.unsubNotification = this.bridge.onNotification((msg) => {
      this.dispatchNotificationBatch([msg]);
    });
    if (typeof this.bridge.onNotificationBatch === 'function') {
      this.unsubBatch = this.bridge.onNotificationBatch((msgs) => {
        if (Array.isArray(msgs) && msgs.length > 0) {
          this.dispatchNotificationBatch(msgs);
        }
      });
    }
  }

  /** Stop listening and clear all active subscriptions. */
  stop(): void {
    if (this.unsubNotification) {
      this.unsubNotification();
      this.unsubNotification = null;
    }
    if (this.unsubBatch) {
      this.unsubBatch();
      this.unsubBatch = null;
    }
    this.threadListeners.clear();
    this.threadBatchListeners.clear();
    this.notificationListeners.clear();
    this.liveThreads.clear();
    this.attachBuffers.clear();
  }

  /** Typed method call. Throws TobiRpcError on JSON-RPC error responses. */
  async call<M extends RpcMethod>(
    method: M,
    params: RpcParams<M>,
  ): Promise<RpcResult<M>> {
    const id = this.nextId++;
    const res = await this.bridge.call(method, params);
    return this.decode<RpcResult<M>>(id, res);
  }

  /** Call a namespaced plugin extension RPC (`ext.<publisher>.<name>.*`). */
  async callExtension<R = unknown>(
    method: ExtensionRpcMethod,
    params: Record<string, unknown> = {},
  ): Promise<R> {
    const id = this.nextId++;
    const res = await this.bridge.call(method, params);
    return this.decode<R>(id, res);
  }

  private decode<R>(id: number, res: JsonRpcResponse): R {
    const msg = res as JsonRpcMessage;
    if ('error' in msg && msg.error) {
      throw new TobiRpcError(msg.error.code, msg.error.message, msg.error.data);
    }
    if (!('result' in msg)) {
      throw new TobiRpcError(RpcErrorCode.INTERNAL_ERROR, `response ${id} missing result`);
    }
    return msg.result as R;
  }

  /**
   * Attach to a thread with optional `since_seq` replay (PROTOCOL.md §3.3).
   * Buffers live `thread.event` notifications arriving while the attach RPC is
   * in flight, then merges any events with `seq_id > max(replay/head_seq)` into
   * the returned snapshot in ascending `seq_id` order so live events are never
   * dropped or overwritten by replay seeding.
   */
  async attachThread(threadId: string, sinceSeq?: number | null): Promise<RpcResult<'thread.attach'>> {
    const prevLastSeq = this.lastSeq.get(threadId) ?? 0;
    const alreadyLive = this.liveThreads.has(threadId) || prevLastSeq > 0;
    if (!alreadyLive) {
      this.lastSeq.delete(threadId);
      if (typeof sinceSeq === 'number' && sinceSeq > 0) {
        this.lastSeq.set(threadId, sinceSeq);
      }
    } else if (typeof sinceSeq === 'number' && sinceSeq > prevLastSeq) {
      this.lastSeq.set(threadId, sinceSeq);
    }

    const callBuffer: ThreadEventParams[] = [];
    let buffers = this.attachBuffers.get(threadId);
    if (!buffers) {
      buffers = new Set();
      this.attachBuffers.set(threadId, buffers);
    }
    buffers.add(callBuffer);

    try {
      const attached = await this.call('thread.attach', {
        thread_id: threadId,
        since_seq: sinceSeq ?? null,
      });

      const replayEvents: ThreadEventParams[] = Array.isArray(attached.replay_events)
        ? attached.replay_events
        : [];
      let maxSeq = Math.max(
        typeof sinceSeq === 'number' && sinceSeq > 0 ? sinceSeq : 0,
        typeof attached.head_seq === 'number' ? attached.head_seq : 0,
        'thread' in attached && typeof attached.thread?.head_seq === 'number'
          ? attached.thread.head_seq
          : 0,
      );
      for (let i = 0; i < replayEvents.length; i += 1) {
        if (replayEvents[i].seq_id > maxSeq) {
          maxSeq = replayEvents[i].seq_id;
        }
      }

      const newerBySeq = new Map<number, ThreadEventParams>();
      for (let i = 0; i < callBuffer.length; i += 1) {
        const evt = callBuffer[i];
        if (evt.seq_id > maxSeq && !newerBySeq.has(evt.seq_id)) {
          newerBySeq.set(evt.seq_id, evt);
        }
      }
      const mergedLive = Array.from(newerBySeq.values()).sort((a, b) => a.seq_id - b.seq_id);

      const finalHeadSeq =
        mergedLive.length > 0 ? mergedLive[mergedLive.length - 1].seq_id : maxSeq;
      if (finalHeadSeq > 0) {
        this.advanceSeq(threadId, finalHeadSeq);
      }
      this.liveThreads.add(threadId);

      if (mergedLive.length > 0) {
        return {
          ...attached,
          head_seq: finalHeadSeq,
          replay_events: [...replayEvents, ...mergedLive],
        };
      }
      return attached;
    } finally {
      const activeBuffers = this.attachBuffers.get(threadId);
      if (activeBuffers) {
        activeBuffers.delete(callBuffer);
        if (activeBuffers.size === 0) {
          this.attachBuffers.delete(threadId);
        }
      }
    }
  }

  /** Advance seq watermark after replay seeding so live events continue cleanly. */
  advanceSeq(threadId: string, seq: number): void {
    const prev = this.lastSeq.get(threadId) ?? 0;
    if (seq > prev) {
      this.lastSeq.set(threadId, seq);
    }
    if (seq > 0) {
      this.liveThreads.add(threadId);
    }
  }

  /** Subscribe to normalized, ordered thread events. Returns an unsubscribe fn. */
  onThreadEvent(listener: ThreadEventListener): () => void {
    this.threadListeners.add(listener);
    return () => this.threadListeners.delete(listener);
  }

  /** Subscribe to normalized, ordered batches of thread events. */
  onThreadEventBatch(listener: ThreadEventBatchListener): () => void {
    this.threadBatchListeners.add(listener);
    return () => this.threadBatchListeners.delete(listener);
  }

  /** Subscribe to any server->client JSON-RPC notification. */
  onNotification(listener: ServerNotificationListener): () => void {
    this.notificationListeners.add(listener);
    return () => this.notificationListeners.delete(listener);
  }

  private dispatchNotificationBatch(msgs: JsonRpcNotification[]): void {
    const threadBatch: ThreadEventParams[] = [];

    for (let i = 0; i < msgs.length; i += 1) {
      const msg = msgs[i];
      if (msg.method === 'thread.event') {
        const parsed = this.acceptThreadEvent(msg);
        if (parsed) {
          threadBatch.push(parsed);
          for (const l of this.threadListeners) {
            try {
              l(parsed);
            } catch (e) {
              console.error('[tobi-rpc] thread.event listener threw', e);
            }
          }
        }
      }
      for (const l of this.notificationListeners) {
        try {
          l(msg);
        } catch (e) {
          console.error('[tobi-rpc] notification listener threw', e);
        }
      }
    }

    if (threadBatch.length > 0 && this.threadBatchListeners.size > 0) {
      for (const l of this.threadBatchListeners) {
        try {
          l(threadBatch);
        } catch (e) {
          console.error('[tobi-rpc] thread.event batch listener threw', e);
        }
      }
    }
  }

  private acceptThreadEvent(msg: JsonRpcNotification): ThreadEventParams | null {
    let params: ThreadEventParams;
    try {
      params = parseThreadEventNotification(msg);
    } catch (e) {
      console.error('[tobi-rpc] dropped malformed thread.event', e);
      return null;
    }
    const buffers = this.attachBuffers.get(params.thread_id);
    if (buffers && buffers.size > 0) {
      for (const buf of buffers) {
        buf.push(params);
      }
      if (!this.liveThreads.has(params.thread_id)) {
        return null;
      }
    }
    const last = this.lastSeq.get(params.thread_id) ?? 0;
    if (params.seq_id <= last) return null;
    this.lastSeq.set(params.thread_id, params.seq_id);
    this.liveThreads.add(params.thread_id);
    return params;
  }
}
