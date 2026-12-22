/**
 * Wire protocol types for `tobi-app-server` JSON-RPC 2.0.
 *
 * These types mirror `docs/PROTOCOL.md` exactly. They are imported by BOTH the
 * Electron main/preload (Node context) and the renderer, but contain **only
 * type declarations and pure functions** — no `fs`, no `child_process`, no
 * Electron file APIs. This file is the single source of truth for the desktop
 * client's understanding of the wire format.
 *
 * @see docs/PROTOCOL.md
 */

// ---------------------------------------------------------------------------
// JSON-RPC 2.0 envelopes  (PROTOCOL.md §1, §3, §8)
// ---------------------------------------------------------------------------

export type JsonRpcId = number | string | null;

export interface JsonRpcRequest<P = unknown> {
  jsonrpc: '2.0';
  id: JsonRpcId;
  method: string;
  params?: P;
}

export interface JsonRpcSuccess<R = unknown> {
  jsonrpc: '2.0';
  id: JsonRpcId;
  result: R;
}

export interface JsonRpcErrorObject {
  code: number;
  message: string;
  data?: unknown;
}

export interface JsonRpcErrorResponse {
  jsonrpc: '2.0';
  id: JsonRpcId;
  error: JsonRpcErrorObject;
}

export type JsonRpcResponse<R = unknown> = JsonRpcSuccess<R> | JsonRpcErrorResponse;

/** Server -> client notification (e.g. `thread.event`, `approval.requested`). */
export interface JsonRpcNotification<P = unknown> {
  jsonrpc: '2.0';
  method: string;
  params: P;
}

export type JsonRpcMessage =
  | JsonRpcRequest
  | JsonRpcResponse
  | JsonRpcNotification;

/** Standard + tobi-app-server error codes (PROTOCOL.md §8). */
export const RpcErrorCode = {
  PARSE_ERROR: -32700,
  INVALID_REQUEST: -32600,
  METHOD_NOT_FOUND: -32601,
  INVALID_PARAMS: -32602,
  INTERNAL_ERROR: -32603,
  UNAUTHORIZED: -32001,
  THREAD_NOT_FOUND: -32002,
  TURN_ALREADY_RUNNING: -32003,
  PATH_OUTSIDE_WORKSPACE: -32004,
  TOOLSET_FROZEN: -32005,
  SANDBOX_SWITCH_FORBIDDEN: -32006,
  CHECKPOINT_NOT_FOUND: -32007,
  ARCHIVE_STEP_MISSING: -32008,
  PLUGIN_NOT_FOUND: -32009,
  PLUGIN_API_INCOMPATIBLE: -32010,
  PLUGIN_DEPENDENCY_CONFLICT: -32011,
  PLUGIN_PERMISSION_DENIED: -32012,
  PLUGIN_HOST_UNAVAILABLE: -32013,
  SANDBOX_BACKEND_NOT_FOUND: -32014,
  AUTOMATION_NOT_FOUND: -32015,
  AUTOMATION_UNTRUSTED: -32016,
  AUTOMATION_ALREADY_RUNNING: -32017,
  AUTOMATION_BUDGET_EXCEEDED: -32018,
  AUTOMATION_RUN_NOT_FOUND: -32019,
  SANDBOX_ENV_UNTRUSTED: -32031,
  SANDBOX_ENV_BUILD_FAILED: -32032,
  SANDBOX_CAPABILITY_UNSUPPORTED: -32033,
  SANDBOX_RUNTIME_UNAVAILABLE: -32034,
} as const;

export type RpcErrorCodeValue = (typeof RpcErrorCode)[keyof typeof RpcErrorCode];

/** A client-side error carrying the JSON-RPC error code from the server. */
export class TobiRpcError extends Error {
  readonly code: number;
  readonly data?: unknown;
  constructor(code: number, message: string, data?: unknown) {
    super(message);
    this.name = 'TobiRpcError';
    this.code = code;
    this.data = data;
  }
}
