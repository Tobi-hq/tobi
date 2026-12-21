/**
 * Unified JSON-RPC method signature map for `TobiRpcClient.call()`.
 *
 * Composes domain-scoped method maps so `RpcMethod`, `RpcParams`, and
 * `RpcResult` preserve full compile-time type safety across the renderer.
 */
import type { AutomationRpcMethodMap } from './methodsAutomations';
import type { PlatformRpcMethodMap } from './methodsPlatform';
import type { ThreadRpcMethodMap } from './methodsThreads';

export type {
  StorageCategoryId,
  StorageCategoryInfo,
  StorageCleanResult,
  StorageCleanTarget,
  StorageInspectResult,
} from './methodsPlatform';

export interface RpcMethodMap
  extends ThreadRpcMethodMap,
    PlatformRpcMethodMap,
    AutomationRpcMethodMap {}

/** Namespaced plugin extension RPC method pattern (`ext.<publisher>.<name>.*`). */
export type ExtensionRpcMethod = `ext.${string}.${string}.${string}`;

export type RpcMethod = keyof RpcMethodMap | ExtensionRpcMethod;

export type RpcParams<M extends RpcMethod> = M extends keyof RpcMethodMap
  ? RpcMethodMap[M]['params']
  : Record<string, unknown>;

export type RpcResult<M extends RpcMethod> = M extends keyof RpcMethodMap
  ? RpcMethodMap[M]['result']
  : unknown;
