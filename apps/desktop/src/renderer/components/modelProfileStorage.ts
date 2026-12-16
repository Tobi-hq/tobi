/**
 * modelProfileStorage — localStorage persistence, key helpers, and display-name
 * resolution for per-model overrides, synced model lists, and hidden models.
 */
import type { ModelProfilesMap, SyncedModelsMap, HiddenModelsMap } from './modelProfileStore';

const MODEL_PROFILES_STORAGE_KEY = 'tobi.desktop.modelProfiles.v1';
const SYNCED_MODELS_STORAGE_KEY = 'tobi.desktop.syncedModels.v1';
const HIDDEN_MODELS_STORAGE_KEY = 'tobi.desktop.hiddenModels.v1';

/** Build the composite storage key `providerName::modelId`. */
export function modelProfileKey(providerName: string, modelId: string): string {
  return `${providerName}::${modelId}`;
}

/** Deduplicate and trim string arrays in a provider-keyed dictionary. */
export function normalizeStringListMap(raw: unknown): Record<string, string[]> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  const out: Record<string, string[]> = {};
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    if (!k || !Array.isArray(v)) continue;
    const cleaned = Array.from(
      new Set(
        v
          .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
          .map((s) => s.trim()),
      ),
    );
    if (cleaned.length > 0) out[k] = cleaned;
  }
  return out;
}

/** Load cached per-model profile overrides from localStorage. */
export function loadLocalModelProfiles(): ModelProfilesMap {
  try {
    const raw = window.localStorage.getItem(MODEL_PROFILES_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as ModelProfilesMap)
      : {};
  } catch {
    return {};
  }
}

/** Persist per-model profile overrides to localStorage. */
export function persistLocalModelProfiles(map: ModelProfilesMap): void {
  try {
    window.localStorage.setItem(MODEL_PROFILES_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage errors */
  }
}

/** Load cached synced model IDs per provider from localStorage. */
export function loadLocalSyncedModels(): SyncedModelsMap {
  try {
    const raw = window.localStorage.getItem(SYNCED_MODELS_STORAGE_KEY);
    if (!raw) return {};
    return normalizeStringListMap(JSON.parse(raw));
  } catch {
    return {};
  }
}

/** Persist synced model IDs per provider to localStorage. */
export function persistLocalSyncedModels(map: SyncedModelsMap): void {
  try {
    window.localStorage.setItem(SYNCED_MODELS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage errors */
  }
}

/** Load cached hidden model IDs per provider from localStorage. */
export function loadLocalHiddenModels(): HiddenModelsMap {
  try {
    const raw = window.localStorage.getItem(HIDDEN_MODELS_STORAGE_KEY);
    if (!raw) return {};
    return normalizeStringListMap(JSON.parse(raw));
  } catch {
    return {};
  }
}

/** Persist hidden model IDs per provider to localStorage. */
export function persistLocalHiddenModels(map: HiddenModelsMap): void {
  try {
    window.localStorage.setItem(HIDDEN_MODELS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage errors */
  }
}

/** Strip provider namespace prefixes (`org/model` -> `model`) for display. */
export function prettyDisplayName(modelId: string): string {
  const leaf = modelId.includes('/') ? modelId.split('/').slice(1).join('/') : modelId;
  return leaf || modelId;
}

/** Resolve a human-readable model display name using profile overrides when present. */
export function resolveModelDisplayName(
  providerName: string | null | undefined,
  modelId: string,
  profiles?: ModelProfilesMap,
): string {
  const cleanId = modelId.trim();
  if (!cleanId) return '';
  if (profiles) {
    if (providerName) {
      const custom = profiles[modelProfileKey(providerName, cleanId)]?.displayName?.trim();
      if (custom) return custom;
    } else {
      const suffix = `::${cleanId}`;
      for (const [k, v] of Object.entries(profiles)) {
        if (k.endsWith(suffix) && v?.displayName?.trim()) {
          return v.displayName.trim();
        }
      }
    }
  }
  return prettyDisplayName(cleanId);
}
