import { RpcErrorCode } from '../../../../rpc/protocol';
import type { I18n, MsgKey } from '../../../i18n';

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(0)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb.toFixed(1)} MB`;
  return `${(mb / 1024).toFixed(2)} GB`;
}

/** Split a comma/whitespace separated input into a deduplicated token list. */
export function splitList(text: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const token of text.split(/[\s,]+/)) {
    const trimmed = token.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

const SANDBOX_ERROR_KEYS: Record<number, MsgKey> = {
  [RpcErrorCode.SANDBOX_ENV_UNTRUSTED]: 'workbench.sandboxEnvErrUntrusted',
  [RpcErrorCode.SANDBOX_ENV_BUILD_FAILED]: 'workbench.sandboxEnvErrBuild',
  [RpcErrorCode.SANDBOX_CAPABILITY_UNSUPPORTED]: 'workbench.sandboxEnvErrUnsupported',
  [RpcErrorCode.SANDBOX_RUNTIME_UNAVAILABLE]: 'workbench.sandboxEnvErrRuntime',
};

/** Format an RPC failure honestly, surfacing the server message alongside code hints. */
export function sandboxErrorMessage(
  err: unknown,
  t: I18n['t'],
  fallbackKey: MsgKey,
): string {
  const raw = err instanceof Error ? err.message : String(err);
  const code = (err as { code?: unknown } | null)?.code;
  if (typeof code === 'number' && SANDBOX_ERROR_KEYS[code]) {
    return `${t(SANDBOX_ERROR_KEYS[code])} (${raw})`;
  }
  return t(fallbackKey, { error: raw });
}
