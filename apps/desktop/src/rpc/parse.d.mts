/** Type declarations for `parse.mjs` (the dependency-free runtime implementation). */
import type {
  ApprovalDecision,
  Item,
  PendingApproval,
  Telemetry,
  ThreadEventParams,
} from './protocol';

export class ProtocolParseError extends Error {
  constructor(message: string, cause?: unknown);
}

export function parseJsonRpcMessage(
  input: string | unknown,
): { kind: 'request' | 'response' | 'notification'; message: Record<string, unknown> };

export function parseThreadEventParams(params: unknown): ThreadEventParams;

export function parseThreadEventNotification(input: string | unknown): ThreadEventParams;

export function parseThreadEventBatch(inputs: readonly unknown[]): ThreadEventParams[];

export function extractItem(payload: unknown): Item | null;

export function parsePendingApproval(raw: unknown): PendingApproval;

export function formatUsd(usd: number | null | undefined, pricingSource?: string): string;

export function parseTelemetry(raw: unknown): Telemetry;

export type { ApprovalDecision };
