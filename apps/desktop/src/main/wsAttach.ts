/**
 * WebSocket attach handshake and pairing-token authentication helper for
 * `StdioRpcTransport`.
 */
import { randomUUID } from 'node:crypto';
import type { TransportStatus } from '../rpc/client';
import type { JsonRpcResponse } from '../rpc/protocol';
import { NodeWebSocket } from './ws-client.js';

export interface WsPendingAuth {
  resolve: (res: JsonRpcResponse) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

export interface WsAttachCallbacks {
  isCurrentWs: (ws: NodeWebSocket) => boolean;
  setStatus: (status: TransportStatus) => void;
  getStatus: () => TransportStatus;
  setPending: (id: string, entry: WsPendingAuth) => void;
  deletePending: (id: string) => void;
  sendRaw: (obj: unknown) => void;
  onJsonLine: (line: string) => void;
  onTransportClosed: () => void;
}

/** Normalize an HTTP/WS endpoint URL and attach a `NodeWebSocket` client. */
export function openWebSocketAttach(
  endpoint: string,
  pairingToken: string | undefined,
  setWs: (ws: NodeWebSocket) => void,
  cb: WsAttachCallbacks,
): Promise<TransportStatus> {
  let wsUrl = endpoint.replace(/^http/, 'ws');
  try {
    const u = new URL(wsUrl);
    if (!u.pathname || u.pathname === '/') {
      u.pathname = '/ws';
      wsUrl = u.toString();
    }
  } catch {
    if (!/\/ws(\?|$)/.test(wsUrl)) wsUrl = wsUrl.replace(/\/$/, '') + '/ws';
  }

  let ws: NodeWebSocket;
  try {
    ws = new NodeWebSocket(wsUrl);
  } catch (e) {
    cb.setStatus({
      connected: false,
      endpoint,
      mode: 'attach',
      error: e instanceof Error ? e.message : String(e),
    });
    return Promise.resolve(cb.getStatus());
  }
  setWs(ws);

  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (!settled) {
        settled = true;
        resolve(cb.getStatus());
      }
    };

    ws.onopen = () => {
      if (!cb.isCurrentWs(ws)) return finish();
      if (!pairingToken) {
        cb.setStatus({ connected: true, endpoint, mode: 'attach', error: null });
        return finish();
      }
      const authId = randomUUID();
      const timer = setTimeout(() => {
        cb.deletePending(authId);
        if (!cb.isCurrentWs(ws)) return finish();
        cb.setStatus({ connected: false, endpoint, mode: 'attach', error: 'authentication timeout' });
        try {
          ws.close();
        } catch {
          /* ignore */
        }
        finish();
      }, 10_000);
      cb.setPending(authId, {
        resolve: (res) => {
          if (!cb.isCurrentWs(ws)) return finish();
          if ('error' in res && res.error) {
            cb.setStatus({ connected: false, endpoint, mode: 'attach', error: res.error.message });
            try {
              ws.close();
            } catch {
              /* ignore */
            }
          } else {
            cb.setStatus({ connected: true, endpoint, mode: 'attach', error: null });
          }
          finish();
        },
        reject: (err) => {
          if (!cb.isCurrentWs(ws)) return finish();
          cb.setStatus({ connected: false, endpoint, mode: 'attach', error: err.message });
          finish();
        },
        timer,
      });
      cb.sendRaw({ jsonrpc: '2.0', id: authId, method: 'session.authenticate', params: { token: pairingToken } });
    };

    ws.onmessage = (ev: { data: unknown }) => {
      if (!cb.isCurrentWs(ws)) return;
      const data = typeof ev.data === 'string' ? ev.data.trim() : '';
      if (data) cb.onJsonLine(data);
    };

    ws.onerror = (err: Error) => {
      if (!cb.isCurrentWs(ws)) return finish();
      cb.setStatus({
        connected: false,
        endpoint,
        mode: 'attach',
        error: err?.message || 'websocket error',
      });
      finish();
    };

    ws.onclose = () => {
      if (!cb.isCurrentWs(ws)) return finish();
      const cur = cb.getStatus();
      if (!settled || cur.connected) {
        cb.setStatus({
          connected: false,
          endpoint,
          mode: 'attach',
          error: cur.error ?? 'websocket closed',
        });
      }
      cb.onTransportClosed();
      finish();
    };
  });
}
