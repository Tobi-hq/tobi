/**
 * Zero-dependency RFC 6455 WebSocket client for Electron main process.
 *
 * Electron 33 bundles Node 20.x where `globalThis.WebSocket` is undefined;
 * this minimal client uses `node:net`, `node:tls`, and `node:crypto` so
 * Tobi Desktop can attach to `tobi-app-server` over `/ws` without falling
 * back to an isolated `--stdio` subprocess.
 */
import { createHash, randomBytes } from 'node:crypto';
import net from 'node:net';
import tls from 'node:tls';

export const WS_CONNECTING = 0;
export const WS_OPEN = 1;
export const WS_CLOSING = 2;
export const WS_CLOSED = 3;

const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';
const OP_CONT = 0x0;
const OP_TEXT = 0x1;
const OP_BINARY = 0x2;
const OP_CLOSE = 0x8;
const OP_PING = 0x9;
const OP_PONG = 0xa;
const MAX_FRAME_BYTES = 64 * 1024 * 1024;
const MAX_HANDSHAKE_BYTES = 32 * 1024;
const EMPTY_BUF = Buffer.alloc(0);

export interface MainWebSocketLike {
  readonly readyState: number;
  onopen: (() => void) | null;
  onmessage: ((ev: { data: string }) => void) | null;
  onerror: ((err: Error) => void) | null;
  onclose: (() => void) | null;
  send(data: string): void;
  close(): void;
}

function buildMaskedFrame(opcode: number, payload: Buffer): Buffer {
  const len = payload.length;
  let headerLen = 2;
  if (len >= 126 && len < 65536) headerLen = 4;
  else if (len >= 65536) headerLen = 10;

  const out = Buffer.allocUnsafe(headerLen + 4 + len);
  out[0] = 0x80 | (opcode & 0x0f);
  if (len < 126) {
    out[1] = 0x80 | len;
  } else if (len < 65536) {
    out[1] = 0x80 | 126;
    out.writeUInt16BE(len, 2);
  } else {
    out[1] = 0x80 | 127;
    const hi = Math.floor(len / 0x100000000);
    const lo = len >>> 0;
    out.writeUInt32BE(hi, 2);
    out.writeUInt32BE(lo, 6);
  }

  const mask = randomBytes(4);
  mask.copy(out, headerLen);
  const bodyOffset = headerLen + 4;
  for (let i = 0; i < len; i += 1) {
    out[bodyOffset + i] = payload[i] ^ mask[i & 3];
  }
  return out;
}

/** Minimal RFC 6455 WebSocket client over `net.Socket` / `tls.TLSSocket`. */
export class NodeWebSocket implements MainWebSocketLike {
  readyState = WS_CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onerror: ((err: Error) => void) | null = null;
  onclose: (() => void) | null = null;

  private socket: net.Socket | tls.TLSSocket;
  private rxBuf: Buffer = EMPTY_BUF;
  private handshakeDone = false;
  private closeNotified = false;
  private expectedAccept = '';
  private fragmentedChunks: Buffer[] = [];
  private fragmentedOpcode: number | null = null;

  constructor(urlStr: string) {
    let parsed: URL;
    try {
      parsed = new URL(urlStr);
    } catch (err) {
      throw new Error(`Invalid WebSocket URL: ${err instanceof Error ? err.message : String(err)}`);
    }
    const isSecure = parsed.protocol === 'wss:' || parsed.protocol === 'https:';
    const isPlain = parsed.protocol === 'ws:' || parsed.protocol === 'http:';
    if (!isSecure && !isPlain) {
      throw new Error(`Unsupported WebSocket protocol: ${parsed.protocol}`);
    }

    const host = parsed.hostname;
    const port = parsed.port ? Number(parsed.port) : isSecure ? 443 : 80;
    const reqPath = `${parsed.pathname || '/ws'}${parsed.search || ''}`;
    const hostHeader = parsed.port ? `${host}:${port}` : host;

    const key = randomBytes(16).toString('base64');
    this.expectedAccept = createHash('sha1').update(`${key}${WS_GUID}`).digest('base64');

    const sock: net.Socket | tls.TLSSocket = isSecure
      ? tls.connect({ host, port, servername: net.isIP(host) ? undefined : host })
      : net.createConnection({ host, port });
    this.socket = sock;

    const sendUpgrade = () => {
      sock.setNoDelay(true);
      const req =
        `GET ${reqPath} HTTP/1.1\r\n` +
        `Host: ${hostHeader}\r\n` +
        `Upgrade: websocket\r\n` +
        `Connection: Upgrade\r\n` +
        `Sec-WebSocket-Key: ${key}\r\n` +
        `Sec-WebSocket-Version: 13\r\n\r\n`;
      sock.write(req, 'ascii');
    };

    if (isSecure) {
      sock.once('secureConnect', sendUpgrade);
    } else {
      sock.once('connect', sendUpgrade);
    }

    sock.on('data', (chunk: Buffer) => this.handleData(chunk));
    sock.on('error', (err: Error) => this.fail(err));
    sock.on('close', () => this.notifyClosed());
  }

  /** Send a UTF-8 text frame over the socket. */
  send(data: string): void {
    if (this.readyState !== WS_OPEN || this.socket.destroyed) return;
    this.socket.write(buildMaskedFrame(OP_TEXT, Buffer.from(data, 'utf8')));
  }

  /** Initiate a clean WebSocket close and destroy the underlying socket. */
  close(): void {
    if (this.readyState === WS_CLOSED || this.readyState === WS_CLOSING) return;
    const wasOpen = this.readyState === WS_OPEN;
    this.readyState = WS_CLOSING;
    if (wasOpen && !this.socket.destroyed) {
      try {
        const closePayload = Buffer.alloc(2);
        closePayload.writeUInt16BE(1000, 0);
        this.socket.write(buildMaskedFrame(OP_CLOSE, closePayload));
      } catch {
        /* ignore write failure during close */
      }
    }
    try {
      this.socket.end();
      this.socket.destroy();
    } catch {
      /* ignore destroy error */
    }
    this.notifyClosed();
  }

  private notifyClosed(): void {
    if (this.closeNotified) return;
    this.closeNotified = true;
    this.readyState = WS_CLOSED;
    this.onclose?.();
  }

  private fail(err: Error): void {
    if (this.readyState !== WS_CLOSED && this.readyState !== WS_CLOSING) {
      this.readyState = WS_CLOSED;
      try {
        this.socket.destroy();
      } catch {
        /* ignore */
      }
      this.onerror?.(err);
    }
    this.notifyClosed();
  }

  private handleData(chunk: Buffer): void {
    if (this.readyState === WS_CLOSED) return;
    this.rxBuf = this.rxBuf.length === 0 ? chunk : Buffer.concat([this.rxBuf, chunk]);

    if (!this.handshakeDone) {
      const hdrEnd = this.rxBuf.indexOf('\r\n\r\n');
      if (hdrEnd < 0) {
        if (this.rxBuf.length > MAX_HANDSHAKE_BYTES) {
          this.fail(new Error('WebSocket handshake headers too large'));
        }
        return;
      }
      const headerText = this.rxBuf.subarray(0, hdrEnd).toString('latin1');
      this.rxBuf = this.rxBuf.subarray(hdrEnd + 4);
      const lines = headerText.split('\r\n');
      const statusLine = lines[0] ?? '';
      if (!/\s101(\s|$)/.test(statusLine)) {
        this.fail(new Error(`WebSocket upgrade rejected: ${statusLine}`));
        return;
      }
      let acceptHeader = '';
      for (let i = 1; i < lines.length; i += 1) {
        const colon = lines[i].indexOf(':');
        if (colon > 0 && lines[i].slice(0, colon).trim().toLowerCase() === 'sec-websocket-accept') {
          acceptHeader = lines[i].slice(colon + 1).trim();
          break;
        }
      }
      if (acceptHeader && acceptHeader !== this.expectedAccept) {
        this.fail(new Error('WebSocket Sec-WebSocket-Accept mismatch'));
        return;
      }
      this.handshakeDone = true;
      this.readyState = WS_OPEN;
      this.onopen?.();
    }

    this.drainFrames();
  }

  private drainFrames(): void {
    let pos = 0;
    const total = this.rxBuf.length;

    while (this.readyState === WS_OPEN && total - pos >= 2) {
      const b0 = this.rxBuf[pos];
      const b1 = this.rxBuf[pos + 1];
      const fin = (b0 & 0x80) !== 0;
      const opcode = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let length = b1 & 0x7f;
      let offset = pos + 2;

      if (length === 126) {
        if (total < offset + 2) break;
        length = this.rxBuf.readUInt16BE(offset);
        offset += 2;
      } else if (length === 127) {
        if (total < offset + 8) break;
        const hi = this.rxBuf.readUInt32BE(offset);
        const lo = this.rxBuf.readUInt32BE(offset + 4);
        length = hi * 0x100000000 + lo;
        offset += 8;
      }

      if (length > MAX_FRAME_BYTES) {
        this.rxBuf = EMPTY_BUF;
        this.fail(new Error(`WebSocket frame exceeds limit (${length} bytes)`));
        return;
      }

      const maskLen = masked ? 4 : 0;
      const frameEnd = offset + maskLen + length;
      if (total < frameEnd) break;

      let payload = this.rxBuf.subarray(offset + maskLen, frameEnd);
      if (masked) {
        const mask = this.rxBuf.subarray(offset, offset + 4);
        const unmasked = Buffer.allocUnsafe(length);
        for (let i = 0; i < length; i += 1) {
          unmasked[i] = payload[i] ^ mask[i & 3];
        }
        payload = unmasked;
      }
      pos = frameEnd;

      if (opcode === OP_CLOSE) {
        this.rxBuf = EMPTY_BUF;
        this.close();
        return;
      }
      if (opcode === OP_PING) {
        if (!this.socket.destroyed) {
          this.socket.write(buildMaskedFrame(OP_PONG, payload));
        }
        continue;
      }
      if (opcode === OP_PONG) continue;

      if (opcode === OP_TEXT || opcode === OP_BINARY) {
        if (fin) {
          this.onmessage?.({ data: payload.toString('utf8') });
        } else {
          this.fragmentedOpcode = opcode;
          this.fragmentedChunks = [payload];
        }
      } else if (opcode === OP_CONT && this.fragmentedOpcode !== null) {
        this.fragmentedChunks.push(payload);
        if (fin) {
          const combined = Buffer.concat(this.fragmentedChunks);
          this.fragmentedOpcode = null;
          this.fragmentedChunks = [];
          this.onmessage?.({ data: combined.toString('utf8') });
        }
      }
    }

    if (pos > 0) {
      this.rxBuf = pos >= total ? EMPTY_BUF : this.rxBuf.subarray(pos);
    }
  }
}
