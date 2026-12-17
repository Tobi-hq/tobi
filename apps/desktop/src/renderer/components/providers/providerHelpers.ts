/**
 * providerHelpers — wire formats, fallback presets, provider entry builder,
 * and localStorage persistence for hidden/disabled provider lists.
 */
import type {
  ProviderAuthMode,
  ProviderAuthState,
  ProviderMode,
  ProviderPreset,
  ProviderProtocolOption,
  ProviderSummary,
} from '../../../rpc/protocol';

export type WireFormat = string;

export const WIRE_FORMATS: WireFormat[] = [
  'openai_responses',
  'anthropic_messages',
  'openai_chat',
  'gemini',
];

export const FALLBACK_PROTOCOLS: ProviderProtocolOption[] = [
  { id: 'openai_responses', label: 'OpenAI Responses', source: 'builtin' },
  { id: 'anthropic_messages', label: 'Anthropic Messages', source: 'builtin' },
  { id: 'openai_chat', label: 'OpenAI Chat Completions', source: 'builtin' },
  { id: 'gemini', label: 'Google Gemini', source: 'builtin' },
];

export const FALLBACK_PRESETS: ProviderPreset[] = [
  {
    name: 'anthropic',
    label: 'Anthropic',
    protocol: 'anthropic_messages',
    api_base: 'https://api.anthropic.com',
    default_model: 'claude-sonnet-4-5',
    requires_key: true,
    docs_url: 'https://docs.anthropic.com/en/docs/about-claude/models',
  },
  {
    name: 'openai',
    label: 'OpenAI',
    protocol: 'openai_responses',
    api_base: 'https://api.openai.com/v1',
    default_model: 'gpt-5',
    requires_key: true,
    docs_url: 'https://platform.openai.com/docs/models',
  },
  {
    name: 'deepseek',
    label: 'DeepSeek',
    protocol: 'openai_chat',
    api_base: 'https://api.deepseek.com/v1',
    default_model: 'deepseek-chat',
    requires_key: true,
    docs_url: 'https://api-docs.deepseek.com/quick_start/pricing',
  },
  {
    name: 'gemini',
    label: 'Google Gemini',
    protocol: 'gemini',
    api_base: 'https://generativelanguage.googleapis.com/v1beta',
    default_model: 'gemini-2.5-pro',
    requires_key: true,
    docs_url: 'https://ai.google.dev/gemini-api/docs/models',
  },
  {
    name: 'openrouter',
    label: 'OpenRouter',
    protocol: 'openai_chat',
    api_base: 'https://openrouter.ai/api/v1',
    default_model: 'anthropic/claude-sonnet-4-5',
    requires_key: true,
    docs_url: 'https://openrouter.ai/models',
  },
  {
    name: 'opencode-go',
    label: 'OpenCode Go (Subscription)',
    protocol: 'openai_chat',
    api_base: 'https://opencode.ai/inference/go/v1',
    default_model: 'deepseek-v4.1-flash',
    requires_key: true,
    docs_url: 'https://opencode.ai/docs',
  },
  {
    name: 'opencode',
    label: 'OpenCode Inference (Pay-as-you-go)',
    protocol: 'openai_chat',
    api_base: 'https://opencode.ai/inference/v1',
    default_model: 'deepseek-v4.1-flash-free',
    requires_key: true,
    docs_url: 'https://opencode.ai/docs',
  },
  {
    name: 'local-vllm',
    label: 'Local vLLM / Ollama',
    protocol: 'openai_chat',
    api_base: 'http://127.0.0.1:8000/v1',
    default_model: 'Qwen/Qwen3.8-27B',
    requires_key: false,
    docs_url: 'https://docs.vllm.ai/en/latest/serving/openai_compatible_server.html',
  },
];

const PROVIDER_ICONS: Record<string, string> = {
  anthropic: 'psychology',
  openai: 'blur_on',
  deepseek: 'waves',
  gemini: 'sparkle',
  openrouter: 'hub',
  'opencode-go': 'code',
  opencode: 'code',
  'local-vllm': 'memory',
};

export interface ProviderEntry {
  name: string;
  label: string;
  icon: string;
  wire: WireFormat;
  host: string;
  defaultModel: string;
  enabled: boolean;
  isDefault: boolean;
  custom?: boolean;
  docsUrl: string;
  configured: boolean;
  hasKey: boolean;
  keyMasked?: string;
  source?: 'builtin' | 'custom' | 'plugin';
  pluginId?: string | null;
  pluginName?: string | null;
  pluginIcon?: string | null;
  mode?: ProviderMode;
  billingMode?: string;
  authModes?: ProviderAuthMode[];
  authState?: ProviderAuthState | null;
  missingProtocolPlugin?: boolean;
  supportsModelDiscovery?: boolean;
  requiresApiKey?: boolean;
}

export interface ModelGroup {
  family: string;
  models: { name: string; icon: string }[];
}

/** Normalize a provider name into a lowercase underscore-delimited slug. */
export function slug(name: string): string {
  return name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_');
}

function normalizeWire(raw: string | undefined): WireFormat {
  const clean = (raw ?? '').trim();
  return clean || 'openai_chat';
}

/** Merge server presets and configured provider summaries into UI entries. */
export function buildEntries(
  presetsInput: ProviderPreset[] | undefined,
  liveList: ProviderSummary[] | undefined,
): ProviderEntry[] {
  const presets = presetsInput && presetsInput.length > 0 ? presetsInput : FALLBACK_PRESETS;
  const configured = new Map((liveList ?? []).map((p) => [p.name, p]));
  const presetNames = new Set<string>();
  const entries: ProviderEntry[] = [];

  for (const p of presets) {
    presetNames.add(p.name);
    const conf = configured.get(p.name);
    entries.push({
      name: p.name,
      label: p.label,
      icon: PROVIDER_ICONS[p.name] ?? 'extension',
      wire: normalizeWire(conf?.protocol || p.protocol),
      host: conf?.api_base || p.api_base,
      defaultModel: conf?.default_model || p.default_model || '',
      enabled: Boolean(conf?.in_config) || Boolean(conf?.has_key),
      isDefault: Boolean(conf?.is_default),
      docsUrl: p.docs_url,
      configured: Boolean(conf?.in_config),
      hasKey: Boolean(conf?.has_key),
      keyMasked: conf?.key_masked,
      source: 'builtin',
      billingMode: conf?.billing_mode,
      authModes: conf?.auth_modes ?? (p.requires_key ? ['api_key'] : ['none']),
      authState: conf?.auth_state ?? null,
      requiresApiKey: p.requires_key,
    });
  }

  for (const conf of liveList ?? []) {
    if (presetNames.has(conf.name)) continue;
    const isPlugin = conf.source === 'plugin';
    entries.push({
      name: conf.name,
      label: conf.label || conf.name,
      icon: isPlugin ? 'hub' : 'dns',
      wire: normalizeWire(conf.protocol),
      host: conf.api_base || '',
      defaultModel: conf.default_model || '',
      enabled: isPlugin
        ? !conf.disabled
        : Boolean(conf.in_config) || Boolean(conf.has_key),
      isDefault: Boolean(conf.is_default),
      custom: !isPlugin,
      docsUrl: conf.docs_url || '',
      configured: Boolean(conf.in_config),
      hasKey: Boolean(conf.has_key),
      keyMasked: conf.key_masked,
      source: isPlugin ? 'plugin' : 'custom',
      pluginId: conf.plugin_id ?? null,
      pluginName: conf.plugin_name ?? null,
      pluginIcon: conf.plugin_icon ?? null,
      mode: conf.mode,
      billingMode: conf.billing_mode,
      authModes: conf.auth_modes ?? ['api_key'],
      authState: conf.auth_state ?? null,
      missingProtocolPlugin: Boolean(conf.missing_protocol_plugin),
      supportsModelDiscovery: conf.supports_model_discovery ?? true,
      requiresApiKey: conf.requires_api_key,
    });
  }

  return entries;
}

const HIDDEN_PROVIDERS_STORAGE_KEY = 'tobi.hiddenProviders.v1';
const DISABLED_PROVIDERS_STORAGE_KEY = 'tobi.disabledProviders.v1';

/** Deduplicate and trim a list of provider names from storage/config. */
export function normalizeProviderNameList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  return Array.from(
    new Set(
      raw
        .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
        .map((s) => s.trim()),
    ),
  );
}

/** Load locally cached hidden provider IDs. */
export function loadLocalHiddenProviders(): string[] {
  try {
    const raw = window.localStorage.getItem(HIDDEN_PROVIDERS_STORAGE_KEY);
    if (!raw) return [];
    return normalizeProviderNameList(JSON.parse(raw));
  } catch {
    return [];
  }
}

/** Persist hidden provider IDs to localStorage. */
export function persistLocalHiddenProviders(names: string[]): void {
  try {
    window.localStorage.setItem(HIDDEN_PROVIDERS_STORAGE_KEY, JSON.stringify(names));
  } catch {
    /* ignore storage errors */
  }
}

/** Load locally cached disabled provider IDs. */
export function loadLocalDisabledProviders(): string[] {
  try {
    const raw = window.localStorage.getItem(DISABLED_PROVIDERS_STORAGE_KEY);
    if (!raw) return [];
    return normalizeProviderNameList(JSON.parse(raw));
  } catch {
    return [];
  }
}

/** Persist disabled provider IDs to localStorage. */
export function persistLocalDisabledProviders(names: string[]): void {
  try {
    window.localStorage.setItem(DISABLED_PROVIDERS_STORAGE_KEY, JSON.stringify(names));
  } catch {
    /* ignore storage errors */
  }
}

