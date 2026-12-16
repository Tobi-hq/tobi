/**
 * tomlConfigHelpers — deep-merging `config.get` / `config.set` RPC helpers
 * shared by the modular TOML-backed Settings cards.
 *
 * CRITICAL INVARIANT (`config_providers.py`): `config.set` replaces `cfg[key]`
 * at the top-level TOML section (`permissions`, `sandbox`, `agent`, `compaction`,
 * `shell`, `tools`, `retry`, `pricing`, `trace`). Every mutation MUST read the
 * existing top-level object on the target scope, deep-merge only the edited
 * nested fields (preserving sibling keys), and write back the merged section.
 */
import type { TobiRpcClient } from '../../../rpc/client';
import type { SettingsScope } from './model';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type TomlSectionObject = Record<string, unknown>;

export interface TomlSaveResult {
  ok: boolean;
  requiresNewThread: boolean;
  error?: string;
}

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

export function isPlainRecord(val: unknown): val is Record<string, unknown> {
  return Boolean(val) && typeof val === 'object' && !Array.isArray(val);
}

/** Deep-merge `patch` into `base`, preserving sibling keys while replacing arrays/scalars. */
export function deepMergeToml(
  base: Record<string, unknown>,
  patch: Record<string, unknown>,
): Record<string, unknown> {
  const out: Record<string, unknown> = { ...base };
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined) continue;
    if (isPlainRecord(v) && isPlainRecord(out[k])) {
      out[k] = deepMergeToml(out[k] as Record<string, unknown>, v);
    } else {
      out[k] = v;
    }
  }
  return out;
}

/** Coerce a TOML section field to a clean string array. */
export function asStringList(val: unknown): string[] {
  if (!Array.isArray(val)) return [];
  return val.map((item) => String(item ?? '').trim()).filter(Boolean);
}

/** Coerce a TOML field to a finite number or undefined. */
export function asFiniteNumber(val: unknown): number | undefined {
  if (typeof val === 'number' && Number.isFinite(val)) return val;
  if (typeof val === 'string' && val.trim()) {
    const n = Number(val);
    if (Number.isFinite(n)) return n;
  }
  return undefined;
}

// ---------------------------------------------------------------------------
// RPC Section Helpers
// ---------------------------------------------------------------------------

/** Read a single top-level TOML section object for the given scope. */
export async function readTomlSection(
  client: TobiRpcClient,
  sectionKey: string,
  scope: SettingsScope,
): Promise<TomlSectionObject> {
  try {
    const rpcScope = scope === 'user' ? 'user' : 'workspace';
    const res = await client.call('config.get', { key: sectionKey, scope: rpcScope });
    return isPlainRecord(res?.value) ? { ...res.value } : {};
  } catch {
    return {};
  }
}

/**
 * Read the current top-level TOML section on `scope`, deep-merge `patch`,
 * and write the merged object back via `config.set` without clobbering siblings.
 */
export async function mergeAndSaveTomlSection(
  client: TobiRpcClient,
  sectionKey: string,
  patch: Record<string, unknown>,
  scope: SettingsScope,
): Promise<TomlSaveResult> {
  const rpcScope = scope === 'user' ? 'user' : 'workspace';
  try {
    const current = await readTomlSection(client, sectionKey, scope);
    const merged = deepMergeToml(current, patch);
    const res = await client.call('config.set', {
      key: sectionKey,
      value: merged,
      scope: rpcScope,
    });
    return { ok: true, requiresNewThread: Boolean(res?.requires_new_thread) };
  } catch (e) {
    return {
      ok: false,
      requiresNewThread: false,
      error: e instanceof Error ? e.message : String(e),
    };
  }
}
