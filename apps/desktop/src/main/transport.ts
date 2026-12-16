/**
 * JSON-RPC stdio and HTTP+WebSocket transport multiplexer for Electron main.
 *
 * Pure transport only: spawns or attaches to `tobi-app-server`, forwards
 * renderer requests, and dispatches incoming responses and notifications
 * without touching workspace files, Git, or archives.
 */
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import type { TransportStatus } from '../rpc/client';
import type {
  JsonRpcId,
  JsonRpcNotification,
  JsonRpcRequest,
  JsonRpcResponse,
} from '../rpc/protocol';
import { getAppServerCandidates } from './daemon.js';
import { NodeWebSocket, WS_OPEN } from './ws-client.js';
import { openWebSocketAttach } from './wsAttach.js';

interface PendingRequest {
  resolve: (res: JsonRpcResponse) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

/** Manages the active stdio child process or WebSocket daemon connection. */
export class StdioRpcTransport {
  private child: ChildProcessWithoutNullStreams | null = null;
  private ws: NodeWebSocket | null = null;
  private pending = new Map<JsonRpcId, PendingRequest>();
  private buffer = '';
  private onNotification: ((msg: JsonRpcNotification) => void) | null = null;
  private status: TransportStatus = { connected: false, endpoint: undefined, mode: 'spawn', error: null };
  private connecting: Promise<TransportStatus> | null = null;
  private connectingAttachEndpoint: string | null = null;
  private lastSpawnArgs: { command?: string; cwd?: string } = {};
  private activeTurns = new Set<string>();
  private deferredReloadFile: string | null = null;
  private onDeferredReloadReady: ((file: string) => void) | null = null;

  /** Return a shallow copy of the current transport connection status. */
  getStatus(): TransportStatus {
    return { ...this.status };
  }

  /** Return true while at least one thread turn is active. */
  hasActiveTurn(): boolean {
    return this.activeTurns.size > 0;
  }

  /** Defer a dev hot-reload callback until all active turns complete. */
  deferReload(file: string, onReady: (file: string) => void): void {
    this.deferredReloadFile = file;
    this.onDeferredReloadReady = onReady;
  }

  /** Register the sink for incoming server->client JSON-RPC notifications. */
  setNotificationHandler(fn: (msg: JsonRpcNotification) => void): void {
    this.onNotification = fn;
  }

  private spawnCandidate(
    command: string,
    args: string[],
    cwd?: string,
  ): Promise<{ child: ChildProcessWithoutNullStreams | null; error?: NodeJS.ErrnoException }> {
    return new Promise((resolve) => {
      let child: ChildProcessWithoutNullStreams;
      try {
        child = spawn(command, args, {
          cwd,
          stdio: ['pipe', 'pipe', 'pipe'],
          env: { ...process.env, TOBI_CLIENT: 'tobi-desktop' },
          windowsHide: true,
        }) as ChildProcessWithoutNullStreams;
      } catch (e) {
        resolve({ child: null, error: e as NodeJS.ErrnoException });
        return;
      }
      const onSpawn = () => {
        child.removeListener('error', onError);
        resolve({ child });
      };
      const onError = (err: NodeJS.ErrnoException) => {
        child.removeListener('spawn', onSpawn);
        resolve({ child: null, error: err });
      };
      child.once('spawn', onSpawn);
      child.once('error', onError);
    });
  }

  /** Spawn a managed `tobi-app-server --stdio` child idempotently. */
  async connectSpawn(command?: string, cwd?: string): Promise<TransportStatus> {
    if (!command && !cwd && this.status.connected && this.child) {
      return this.getStatus();
    }
    if (this.connecting) return this.connecting;
    const pending = this.spawnAndWire(command, cwd).finally(() => {
      if (this.connecting === pending) this.connecting = null;
    });
    this.connecting = pending;
    return pending;
  }

  private async spawnAndWire(command?: string, cwd?: string): Promise<TransportStatus> {
    this.disconnect();
    this.lastSpawnArgs = { command, cwd };
    const envBin = process.env.TOBI_APP_SERVER_BIN;
    const candidates = getAppServerCandidates(command, 'stdio');

    let spawnedChild: ChildProcessWithoutNullStreams | null = null;
    let spawnedCmd = '';
    let lastError: NodeJS.ErrnoException | undefined;
    let envBinEnoent = false;

    for (const [cmd, args] of candidates) {
      const attempt = await this.spawnCandidate(cmd, args, cwd);
      if (attempt.child) {
        spawnedChild = attempt.child;
        spawnedCmd = cmd;
        break;
      }
      lastError = attempt.error;
      if (!command && envBin && cmd === envBin && lastError?.code === 'ENOENT') {
        envBinEnoent = true;
      }
      if (lastError && lastError.code !== 'ENOENT') break;
    }

    if (!spawnedChild) {
      const msg = lastError ? (lastError.message || String(lastError)) : 'failed to spawn tobi-app-server';
      this.status = { connected: false, endpoint: undefined, mode: 'spawn', error: msg };
      return this.getStatus();
    }

    if (envBinEnoent && envBin) {
      process.stderr.write(`[tobi-main] TOBI_APP_SERVER_BIN=${envBin} not found (ENOENT); using ${spawnedCmd}\n`);
    }

    this.child = spawnedChild;
    const wiredChild = spawnedChild;
    wiredChild.stdout.setEncoding('utf8');
    wiredChild.stdout.on('data', (chunk: string) => {
      if (this.child === wiredChild) this.onStdout(chunk);
    });
    wiredChild.stderr.setEncoding('utf8');
    wiredChild.stderr.on('data', (chunk: string) => {
      process.stderr.write(`[tobi-app-server] ${chunk}`);
    });
    wiredChild.on('exit', (code, signal) => {
      if (this.child !== wiredChild) return;
      this.activeTurns.clear();
      this.status = {
        connected: false,
        endpoint: undefined,
        mode: 'spawn',
        error: `app-server exited (code=${code ?? 'null'}, signal=${signal ?? 'null'})`,
      };
      this.rejectAll(new Error(this.status.error ?? 'app-server exited'));
    });
    wiredChild.on('error', (err) => {
      if (this.child !== wiredChild) return;
      this.activeTurns.clear();
      this.status = { connected: false, endpoint: undefined, mode: 'spawn', error: String(err) };
    });

    this.status = { connected: true, endpoint: `stdio://pid-${wiredChild.pid}`, mode: 'spawn', error: null };
    return this.getStatus();
  }

  /** Restart the local spawned `tobi-app-server` child process. */
  async restartSpawn(): Promise<TransportStatus> {
    if (this.status.mode === 'attach') return this.getStatus();
    if (this.connecting) {
      await this.connecting.catch(() => undefined);
    }
    const pending = this.spawnAndWire(this.lastSpawnArgs.command, this.lastSpawnArgs.cwd).finally(() => {
      if (this.connecting === pending) this.connecting = null;
    });
    this.connecting = pending;
    return pending;
  }

  private normalizeEndpoint(endpoint: string): string {
    return endpoint.trim().replace(/\/$/, '');
  }

  /** Attach to an already-running `tobi-app-server` over HTTP+WebSocket. */
  async connectAttach(endpoint: string, pairingToken?: string): Promise<TransportStatus> {
    const normalized = this.normalizeEndpoint(endpoint);
    if (
      this.status.mode === 'attach' &&
      this.status.connected &&
      this.ws &&
      this.status.endpoint &&
      this.normalizeEndpoint(this.status.endpoint) === normalized
    ) {
      return this.getStatus();
    }
    if (this.connecting && this.connectingAttachEndpoint === normalized) {
      return this.connecting;
    }
    if (this.connecting) {
      await this.connecting.catch(() => undefined);
    }
    const pending = this.performConnectAttach(endpoint, pairingToken).finally(() => {
      if (this.connecting === pending) {
        this.connecting = null;
        this.connectingAttachEndpoint = null;
      }
    });
    this.connecting = pending;
    this.connectingAttachEndpoint = normalized;
    return pending;
  }

  private async performConnectAttach(endpoint: string, pairingToken?: string): Promise<TransportStatus> {
    this.disconnect();
    this.status = { connected: false, endpoint, mode: 'attach', error: null };
    let url: URL;
    try {
      url = new URL(endpoint);
    } catch (e) {
      this.status.error = e instanceof Error ? e.message : String(e);
      return this.getStatus();
    }
    if (url.protocol !== 'ws:' && url.protocol !== 'wss:' && url.protocol !== 'http:' && url.protocol !== 'https:') {
      this.status.error = `unsupported endpoint protocol: ${url.protocol}`;
      return this.getStatus();
    }
    return openWebSocketAttach(endpoint, pairingToken, (ws) => { this.ws = ws; }, {
      isCurrentWs: (ws) => this.ws === ws,
      setStatus: (s) => { this.status = s; },
      getStatus: () => this.getStatus(),
      setPending: (id, entry) => this.pending.set(id, entry),
      deletePending: (id) => { this.pending.delete(id); },
      sendRaw: (obj) => this.sendRaw(obj),
      onJsonLine: (line) => this.processJsonLine(line),
      onTransportClosed: () => this.rejectAll(new Error('transport closed')),
    });
  }

  private onStdout(chunk: string): void {
    this.buffer += chunk;
    let cursor = 0;
    let idx: number;
    while ((idx = this.buffer.indexOf('\n', cursor)) >= 0) {
      const line = this.buffer.slice(cursor, idx).trim();
      cursor = idx + 1;
      if (line) this.processJsonLine(line);
    }
    if (cursor > 0) {
      this.buffer = cursor >= this.buffer.length ? '' : this.buffer.slice(cursor);
    }
  }

  private processJsonLine(line: string): void {
    let msg: JsonRpcResponse | JsonRpcNotification;
    try {
      msg = JSON.parse(line);
    } catch {
      process.stderr.write(`[tobi-main] dropped non-JSON line: ${line.slice(0, 200)}\n`);
      return;
    }
    if ('id' in msg && ('result' in msg || 'error' in msg)) {
      const pending = this.pending.get((msg as JsonRpcResponse).id);
      if (pending) {
        clearTimeout(pending.timer);
        this.pending.delete((msg as JsonRpcResponse).id);
        pending.resolve(msg as JsonRpcResponse);
      }
      return;
    }
    if ('method' in msg) {
      const note = msg as JsonRpcNotification;
      this.trackTurnLifecycle(note);
      this.onNotification?.(note);
    }
  }

  private trackTurnLifecycle(note: JsonRpcNotification): void {
    if (note.method !== 'thread.event' || !note.params || typeof note.params !== 'object') return;
    const p = note.params as { thread_id?: string; event?: string };
    if (!p.thread_id) return;
    if (p.event === 'turn.started') {
      this.activeTurns.add(p.thread_id);
      return;
    }
    if (
      p.event === 'turn.completed' ||
      p.event === 'turn.cancelled' ||
      p.event === 'turn.failed' ||
      p.event === 'error'
    ) {
      this.activeTurns.delete(p.thread_id);
      if (this.activeTurns.size === 0 && this.deferredReloadFile && this.onDeferredReloadReady) {
        const file = this.deferredReloadFile;
        const cb = this.onDeferredReloadReady;
        this.deferredReloadFile = null;
        this.onDeferredReloadReady = null;
        queueMicrotask(() => cb(file));
      }
    }
  }

  private sendRaw(obj: unknown): void {
    const line = JSON.stringify(obj) + '\n';
    const ws = this.ws;
    if (this.status.mode === 'attach' && ws && ws.readyState === WS_OPEN) {
      ws.send(line);
    } else if (this.child?.stdin.writable) {
      this.child.stdin.write(line);
    }
  }

  /** Forward a renderer request to the server, returning the JSON-RPC response. */
  request(method: string, params: unknown, timeoutMs = 60_000): Promise<JsonRpcResponse> {
    const id = randomUUID();
    const req: JsonRpcRequest = { jsonrpc: '2.0', id, method, params };
    if (!this.status.connected) {
      return Promise.resolve({
        jsonrpc: '2.0',
        id,
        error: { code: -32001, message: this.status.error ?? 'transport not connected' },
      });
    }
    return new Promise<JsonRpcResponse>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        resolve({ jsonrpc: '2.0', id, error: { code: -32603, message: `timeout: ${method}` } });
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.sendRaw(req);
    });
  }

  private rejectAll(err: Error): void {
    for (const [, p] of this.pending) {
      clearTimeout(p.timer);
      p.reject(err);
    }
    this.pending.clear();
  }

  /** Tear down any active WebSocket or stdio child connection cleanly. */
  disconnect(): void {
    this.activeTurns.clear();
    this.deferredReloadFile = null;
    this.onDeferredReloadReady = null;
    this.buffer = '';
    const prevWs = this.ws;
    this.ws = null;
    if (prevWs) {
      try {
        prevWs.close();
      } catch {
        /* ignore */
      }
    }
    if (this.child) {
      try {
        this.child.stdin.end();
        this.child.kill();
      } catch {
        /* ignore */
      }
      this.child = null;
    }
    this.rejectAll(new Error('disconnected'));
    this.status = { connected: false, endpoint: undefined, mode: 'spawn', error: null };
  }
}
