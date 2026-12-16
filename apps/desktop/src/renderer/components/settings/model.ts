/**
 * Settings model — unified entry point for the Settings catalog, persistence
 * layer (`config.get` / `config.set` over RPC with a local mirror), automation
 * default resolution, and settings search.
 */
import type { TobiRpcClient } from '../../../rpc/client';
import { DEFAULT_VALUES, resolveAutomationDefaultsFromValues } from './settingsDefaults';
import { GENERAL_AND_WORKSPACE_SETTINGS } from './settingsDefinitionsGeneral';
import { RUNTIME_AND_AUTOMATION_SETTINGS } from './settingsDefinitionsRuntime';
import type {
  ResolvedAutomationDefaults,
  SettingDef,
  SettingValue,
  SettingsScope,
} from './settingsTypes';

// ---------------------------------------------------------------------------
// Re-exports & Constants
// ---------------------------------------------------------------------------

export {
  CATEGORY_META,
  SETTINGS_CATEGORY_ORDER,
  type AppliesTo,
  type ResolvedAutomationDefaults,
  type SettingDef,
  type SettingValue,
  type SettingsCategory,
  type SettingsScope,
} from './settingsTypes';
export { DEFAULT_VALUES } from './settingsDefaults';

export const SETTINGS: SettingDef[] = [
  ...GENERAL_AND_WORKSPACE_SETTINGS,
  ...RUNTIME_AND_AUTOMATION_SETTINGS,
];

const LOCAL_KEY = 'tobi.desktop.settings';

// ---------------------------------------------------------------------------
// Persistence & Search Helpers
// ---------------------------------------------------------------------------

/** Load locally mirrored desktop settings merged over factory defaults. */
export function loadLocalSettings(): Record<string, SettingValue> {
  try {
    const raw = window.localStorage.getItem(LOCAL_KEY);
    if (!raw) return { ...DEFAULT_VALUES };
    const parsed = JSON.parse(raw) as Record<string, SettingValue>;
    return { ...DEFAULT_VALUES, ...parsed };
  } catch {
    return { ...DEFAULT_VALUES };
  }
}

/** Persist the settings map into the local mirror for fast startup. */
export function persistLocalSettings(values: Record<string, SettingValue>): void {
  try {
    window.localStorage.setItem(LOCAL_KEY, JSON.stringify(values));
  } catch {
    /* ignore storage errors */
  }
}

/**
 * Push a single setting to the server. Returns whether the change requires a
 * new thread / restart, and any server-side error so the UI can show it.
 */
export async function pushSetting(
  client: TobiRpcClient,
  key: string,
  value: SettingValue,
  scope: SettingsScope,
): Promise<{ ok: boolean; requiresNewThread: boolean; error?: string }> {
  try {
    const res = await client.call('config.set', {
      key,
      value,
      scope: scope === 'user' ? 'user' : 'workspace',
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

/** Read the effective config from the server, merged over local defaults. */
export async function pullSettings(
  client: TobiRpcClient,
  scope: SettingsScope = 'user',
): Promise<Record<string, SettingValue>> {
  const base = loadLocalSettings();
  try {
    const res = await client.call('config.get', {
      scope: scope === 'user' ? 'user' : 'workspace',
    });
    const rawCfg =
      res && typeof res === 'object' && 'config' in res && typeof res.config === 'object' && res.config !== null
        ? (res.config as Record<string, unknown>)
        : (res ?? {});
    const merged: Record<string, SettingValue> = { ...base };
    for (const [k, v] of Object.entries(rawCfg)) {
      if (
        typeof v === 'string' ||
        typeof v === 'number' ||
        typeof v === 'boolean' ||
        Array.isArray(v)
      ) {
        merged[k] = v as SettingValue;
      }
    }
    return merged;
  } catch {
    return base;
  }
}

/** Resolve automation defaults using optional explicit values or local settings. */
export function resolveAutomationDefaults(
  values?: Record<string, SettingValue>,
): ResolvedAutomationDefaults {
  return resolveAutomationDefaultsFromValues(values ?? loadLocalSettings());
}

/** Search declarative settings by matching all whitespace-separated tokens. */
export function searchSettings(
  query: string,
  extraTextByKey?: Record<string, string>,
): SettingDef[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return [];
  return SETTINGS.filter((s) => {
    const optText = s.control.type === 'select' ? s.control.options.join(' ') : '';
    const hay = [
      s.label,
      s.section,
      s.key,
      s.category,
      s.hint ?? '',
      optText,
      ...(s.keywords ?? []),
      extraTextByKey?.[s.key] ?? '',
    ]
      .join(' ')
      .toLowerCase();
    return tokens.every((tok) => hay.includes(tok));
  });
}
