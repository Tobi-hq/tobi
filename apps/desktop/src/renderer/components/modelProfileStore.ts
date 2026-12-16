/**
 * modelProfileStore — domain types, capability heuristics, token-limit presets,
 * profile merging, and backend pricing serialization for per-model settings.
 */
import type {
  CapabilitiesSource,
  ModelCapabilitiesSpec,
  PricingRates,
} from '../../rpc/protocol';
import { prettyDisplayName } from './modelProfileStorage';

export {
  loadLocalHiddenModels,
  loadLocalModelProfiles,
  loadLocalSyncedModels,
  modelProfileKey,
  normalizeStringListMap,
  persistLocalHiddenModels,
  persistLocalModelProfiles,
  persistLocalSyncedModels,
  prettyDisplayName,
  resolveModelDisplayName,
} from './modelProfileStorage';

// ---------------------------------------------------------------------------
// Types & Presets
// ---------------------------------------------------------------------------

/** Synced capability specification paired with its catalog source. */
export interface SyncedCapabilitiesEntry {
  spec: ModelCapabilitiesSpec;
  source: CapabilitiesSource | null;
}

export type SyncedCapabilitiesMap = Record<string, SyncedCapabilitiesEntry>;

/** Single input-threshold pricing tier inside `ModelProfileOverride`. */
export interface PricingTier {
  minInputTokens: number;
  input: string;
  output: string;
  cacheRead: string;
  cacheWrite: string;
}

/** Per-model UI & CostModel override configuration. */
export interface ModelProfileOverride {
  displayName: string;
  groupName: string;
  types: {
    text: boolean;
    embedding: boolean;
    rerank: boolean;
  };
  capabilities: {
    reasoning: boolean;
    tools: boolean;
  };
  modalities: {
    vision: boolean;
    audio: boolean;
    video: boolean;
  };
  contextWindow: number | null;
  maxInputTokens: number | null;
  maxOutputTokens: number | null;
  customTokenLimits?: boolean;
  customCapabilities?: boolean;
  reasoningEffort: '' | 'off' | 'low' | 'medium' | 'high' | 'max';
  streaming: boolean;
  currency: '$' | '¥' | '€';
  pricingUnit: '1M' | '1K';
  pricingTiers: PricingTier[];
}

export type ModelProfilesMap = Record<string, ModelProfileOverride>;
export type SyncedModelsMap = Record<string, string[]>;
export type HiddenModelsMap = Record<string, string[]>;

export const CONTEXT_PRESETS = [
  { label: '128K', value: 128_000 },
  { label: '200K', value: 200_000 },
  { label: '256K', value: 256_000 },
  { label: '400K', value: 400_000 },
  { label: '512K', value: 512_000 },
  { label: '1M', value: 1_048_576 },
] as const;

export const INPUT_PRESETS = [
  { label: '128K', value: 128_000 },
  { label: '200K', value: 200_000 },
  { label: '256K', value: 256_000 },
  { label: '512K', value: 512_000 },
  { label: '1M', value: 1_048_576 },
] as const;

export const OUTPUT_PRESETS = [
  { label: '16K', value: 16_384 },
  { label: '32K', value: 32_768 },
  { label: '64K', value: 65_536 },
  { label: '128K', value: 131_072 },
  { label: '256K', value: 262_144 },
] as const;

// ---------------------------------------------------------------------------
// Profile Defaults & Merging
// ---------------------------------------------------------------------------

/** Infer heuristic default capabilities, types, and empty pricing for a model ID. */
export function defaultModelProfile(providerName: string, modelId: string): ModelProfileOverride {
  const low = modelId.toLowerCase();
  const groupName = modelId.includes('/') ? modelId.split('/')[0] : providerName;
  const isEmbed = /embed|bge-|text-embedding/i.test(low);
  const isRerank = /rerank/i.test(low);
  const isChat = !isEmbed && !isRerank;

  const reasoning =
    isChat &&
    /r1|reasoner|thinking|\bo1\b|\bo3\b|\bo4\b|claude|deepseek|glm-5|kimi|gemini-2\.5|gemini-3|qwen3/i.test(
      low,
    );
  const vision =
    isChat && /claude|gpt-4|gpt-5|gemini|vision|\bvl\b|v4\.1|glm-5|kimi|qvq/i.test(low);
  const audio = /gemini|gpt-4o-audio|omni/i.test(low);
  const video = /gemini/i.test(low);

  return {
    displayName: prettyDisplayName(modelId),
    groupName,
    types: { text: isChat, embedding: isEmbed, rerank: isRerank },
    capabilities: { reasoning, tools: isChat },
    modalities: { vision, audio, video },
    contextWindow: null,
    maxInputTokens: null,
    maxOutputTokens: null,
    customTokenLimits: false,
    reasoningEffort: '',
    streaming: true,
    currency: '$',
    pricingUnit: '1M',
    pricingTiers: [{ minInputTokens: 0, input: '', output: '', cacheRead: '', cacheWrite: '' }],
  };
}

/** Merge heuristic defaults, synced capabilities, and user overrides cleanly. */
export function mergeModelProfile(
  providerName: string,
  modelId: string,
  override?: Partial<ModelProfileOverride> | null,
  syncedCaps?: ModelCapabilitiesSpec | null,
): ModelProfileOverride {
  const base = defaultModelProfile(providerName, modelId);
  const resolvedBase: ModelProfileOverride = syncedCaps
    ? {
        ...base,
        types: { ...syncedCaps.types },
        capabilities: { ...syncedCaps.capabilities },
        modalities: { ...syncedCaps.modalities },
      }
    : base;
  if (!override) return resolvedBase;
  const rawUnit = override.pricingUnit as string | undefined;
  const pricingUnit: '1M' | '1K' = rawUnit === '1K' ? '1K' : '1M';
  const keepOverrideCaps = !syncedCaps || override.customCapabilities === true;
  return {
    ...resolvedBase,
    ...override,
    pricingUnit,
    types: keepOverrideCaps
      ? {
          text: override.types?.text ?? resolvedBase.types.text,
          embedding: override.types?.embedding ?? resolvedBase.types.embedding,
          rerank: override.types?.rerank ?? resolvedBase.types.rerank,
        }
      : { ...resolvedBase.types },
    capabilities: keepOverrideCaps
      ? { ...resolvedBase.capabilities, ...(override.capabilities ?? {}) }
      : { ...resolvedBase.capabilities },
    modalities: keepOverrideCaps
      ? { ...resolvedBase.modalities, ...(override.modalities ?? {}) }
      : { ...resolvedBase.modalities },
    pricingTiers:
      Array.isArray(override.pricingTiers) && override.pricingTiers.length > 0
        ? override.pricingTiers
        : resolvedBase.pricingTiers,
  };
}

/** Return true when a model profile contains explicit user-customized token limits. */
export function hasCustomTokenLimits(profile: ModelProfileOverride): boolean {
  const hasAnyValue =
    profile.contextWindow != null ||
    profile.maxInputTokens != null ||
    profile.maxOutputTokens != null;
  if (!hasAnyValue) return false;
  if (profile.customTokenLimits === true) return true;
  if (profile.customTokenLimits === false) return false;
  // Legacy profiles saved before backend limit sync treated 200k / 65536 as defaults.
  if (
    profile.contextWindow === 200000 &&
    profile.maxInputTokens == null &&
    profile.maxOutputTokens === 65536
  ) {
    return false;
  }
  return true;
}

// ---------------------------------------------------------------------------
// Pricing Conversion
// ---------------------------------------------------------------------------

/** Serialize USD pricing tiers and custom token limits into a backend `pricing` entry. */
export function buildBackendPricingEntry(
  profile: ModelProfileOverride,
): Record<string, number> | null {
  const entry: Record<string, number> = {};

  if (profile.currency === '$') {
    const first = profile.pricingTiers[0];
    if (first) {
      const parseRate = (raw: string): number | null => {
        const trimmed = raw.trim();
        if (!trimmed) return null;
        const n = Number(trimmed);
        return Number.isFinite(n) && n >= 0 ? n : null;
      };

      const inRate = parseRate(first.input);
      const outRate = parseRate(first.output);
      if (inRate !== null || outRate !== null) {
        const mult = profile.pricingUnit === '1K' ? 1000 : 1;
        const pUncached = (inRate ?? 0) * mult;
        const pOutput = (outRate ?? 0) * mult;
        const crRate = parseRate(first.cacheRead);
        const cwRate = parseRate(first.cacheWrite);

        entry.p_uncached = Number(pUncached.toFixed(6));
        entry.p_output = Number(pOutput.toFixed(6));
        entry.p_cached = Number((crRate !== null ? crRate * mult : pUncached).toFixed(6));
        entry.p_cache_write = Number((cwRate !== null ? cwRate * mult : pUncached).toFixed(6));

        const second = profile.pricingTiers[1];
        if (second && second.minInputTokens > 0 && pUncached > 0) {
          const sIn = parseRate(second.input);
          if (sIn !== null && sIn > 0) {
            entry.long_context_threshold = Math.round(second.minInputTokens);
            entry.long_context_multiplier = Number(((sIn * mult) / pUncached).toFixed(4));
          }
        }
      }
    }
  }

  if (hasCustomTokenLimits(profile)) {
    if (profile.contextWindow != null && profile.contextWindow >= 1024) {
      entry.context_window = Math.round(profile.contextWindow);
    }
    if (profile.maxInputTokens != null && profile.maxInputTokens >= 1024) {
      entry.max_input_tokens = Math.round(profile.maxInputTokens);
    }
    if (profile.maxOutputTokens != null && profile.maxOutputTokens >= 64) {
      entry.max_output_tokens = Math.round(profile.maxOutputTokens);
    }
  }

  return Object.keys(entry).length > 0 ? entry : null;
}

/** Return true when at least one pricing tier has a non-empty rate string. */
export function hasAnyTierRate(tiers: PricingTier[]): boolean {
  return tiers.some(
    (t) =>
      t.input.trim() !== '' ||
      t.output.trim() !== '' ||
      t.cacheRead.trim() !== '' ||
      t.cacheWrite.trim() !== '',
  );
}

/** Format a numeric rate with up to 6 significant decimal digits. */
export function formatRate(n: number): string {
  return String(Number(n.toFixed(6)));
}

/** Convert backend `PricingRates` into editable UI `PricingTier[]` rows. */
export function ratesToPricingTiers(rates: PricingRates): PricingTier[] {
  const tiers: PricingTier[] = [
    {
      minInputTokens: 0,
      input: formatRate(rates.p_uncached),
      output: formatRate(rates.p_output),
      cacheRead: formatRate(rates.p_cached),
      cacheWrite: formatRate(rates.p_cache_write),
    },
  ];
  if (
    rates.long_context_threshold &&
    rates.long_context_threshold > 0 &&
    rates.long_context_multiplier &&
    rates.long_context_multiplier > 1
  ) {
    const m = rates.long_context_multiplier;
    tiers.push({
      minInputTokens: rates.long_context_threshold,
      input: formatRate(rates.p_uncached * m),
      output: formatRate(rates.p_output * m),
      cacheRead: formatRate(rates.p_cached * m),
      cacheWrite: formatRate(rates.p_cache_write * m),
    });
  }
  return tiers;
}
