/**
 * Provider, pricing, capability, and plugin-reload RPC protocol types.
 *
 * Re-exports command, task, subagent, and context types from `./commands`.
 */
import type { BillingMode, ModelProfile, PricingSource, ProviderProtocol } from './core';
import type { CredentialBackendName, CredentialBackendStatus } from './commands';

export * from './commands';

export type ProviderMode = 'native_adapter' | 'custom_transport' | 'agent_bridge';
export type ProviderAuthMode = 'oauth_pkce' | 'device_code' | 'api_key' | 'external_cli' | 'none';

export interface ProviderAuthState {
  authenticated: boolean;
  mode?: string | null;
  account_id?: string | null;
  account_label?: string | null;
  expires_at?: number | null;
  needs_reauth?: boolean;
  detail?: string | null;
}

export interface ProviderProtocolOption {
  id: string;
  label: string;
  source: 'builtin' | 'plugin';
  plugin_id?: string | null;
  plugin_name?: string | null;
  default_api_base?: string;
  requires_api_key?: boolean;
}

export interface ProviderSummary {
  name: string;
  label?: string;
  protocol: ProviderProtocol | string;
  api_base: string;
  default_model: string;
  profile: ModelProfile | string;
  billing_mode: BillingMode | string;
  is_default: boolean;
  disabled?: boolean;
  in_config: boolean;
  has_key: boolean;
  key_source: string;
  key_masked: string;
  docs_url?: string;
  source?: 'builtin' | 'custom' | 'plugin';
  plugin_id?: string | null;
  plugin_name?: string | null;
  plugin_icon?: string | null;
  mode?: ProviderMode;
  auth_modes?: ProviderAuthMode[];
  auth_state?: ProviderAuthState | null;
  supports_model_discovery?: boolean;
  requires_api_key?: boolean;
  missing_protocol_plugin?: boolean;
}

export interface ProviderPreset {
  name: string;
  label: string;
  protocol: string;
  api_base: string;
  default_model: string;
  requires_key: boolean;
  docs_url: string;
}

export interface ProviderListResult {
  default_provider: string | null;
  default_model: string | null;
  disabled_providers?: string[];
  config_path?: string;
  credentials_path?: string;
  credential_backend?: CredentialBackendName | CredentialBackendStatus;
  providers: ProviderSummary[];
  presets?: ProviderPreset[];
  protocols?: ProviderProtocolOption[];
}

export interface ProviderAuthStartResult {
  flow_id: string;
  provider_id: string;
  kind: ProviderAuthMode;
  status: 'pending' | 'completed' | 'failed' | 'expired';
  auth_url?: string | null;
  callback_mode?: 'loopback' | 'manual_paste' | 'both';
  callback_url?: string | null;
  verification_uri?: string | null;
  user_code?: string | null;
  interval_s?: number;
  expires_in_s?: number;
  cli_hint?: string | null;
  auth_state?: ProviderAuthState | null;
}

export interface ProviderAuthPollResult {
  flow_id: string;
  provider_id: string;
  status: 'pending' | 'completed' | 'failed' | 'expired';
  auth_state?: ProviderAuthState | null;
  error?: string | null;
  interval_s?: number;
}

export interface ProviderAuthCompleteResult {
  status: 'completed';
  auth_state: ProviderAuthState;
}

export interface ProviderAuthLogoutResult {
  logged_out: boolean;
  provider_id: string;
  status?: ProviderListResult;
}

export interface QuotaWindow {
  label: string;
  used_percent?: number | null;
  remaining_percent?: number | null;
  used?: number | null;
  limit?: number | null;
  unit?: string;
  reset_at?: number | null;
  detail?: string | null;
}

export interface ProviderQuotaResult {
  provider_id: string;
  supported: boolean;
  source?: 'plugin' | 'response_headers' | 'none' | string;
  plan_label?: string | null;
  windows: QuotaWindow[];
  note?: string | null;
  fetched_at?: number | null;
}

export interface ProviderSetParams {
  name: string;
  protocol?: ProviderProtocol | string;
  api_base?: string;
  default_model?: string;
  model?: string;
  profile?: ModelProfile | string;
  billing_mode?: BillingMode | string;
  api_key?: string;
  api_key_env?: string;
  set_default?: boolean;
  scope?: 'user' | 'workspace';
  workspace_root?: string;
}

export type CapabilitiesSource =
  | 'provider_models'
  | 'models_dev'
  | 'openrouter'
  | 'litellm'
  | 'remote_cache';

export interface ModelCapabilitiesSpec {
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
}

export interface ProviderModelsResult {
  provider: string | null;
  protocol: string;
  api_base: string;
  models: {
    id?: string;
    name?: string;
    owned_by?: string;
    context_window?: number | null;
    max_input_tokens?: number | null;
    max_output_tokens?: number | null;
    capabilities_spec?: ModelCapabilitiesSpec | null;
    capabilities_source?: CapabilitiesSource | null;
    [k: string]: unknown;
  }[];
  error: string | null;
}

export interface PricingCapabilitiesResult {
  capabilities: Record<
    string,
    {
      spec: ModelCapabilitiesSpec | null;
      source: CapabilitiesSource | null;
    }
  >;
}

export type LimitsSource =
  | 'user_override'
  | 'provider_models'
  | 'remote_cache'
  | 'well_known'
  | 'default';

export interface ModelTokenLimits {
  context_window: number | null;
  max_input_tokens: number | null;
  max_output_tokens: number | null;
}

export interface PricingRates {
  p_cached: number;
  p_uncached: number;
  p_cache_write: number;
  p_output: number;
  cache_ttl_s?: number;
  long_context_threshold?: number | null;
  long_context_multiplier?: number;
  billing_mode?: BillingMode | string;
}

export interface PricingGetResult {
  model: string;
  pricing_source: PricingSource;
  rates: PricingRates;
  has_user_override: boolean;
  user_override_key?: string | null;
  user_override_rates?: PricingRates | null;
  synced_source: PricingSource;
  synced_rates: PricingRates | null;
  context_window?: number | null;
  max_input_tokens?: number | null;
  max_output_tokens?: number | null;
  limits_source?: LimitsSource;
  has_user_limits_override?: boolean;
  user_limits_override_key?: string | null;
  user_override_limits?: ModelTokenLimits | null;
  synced_limits_source?: LimitsSource | null;
  synced_limits?: ModelTokenLimits | null;
  synced_capabilities?: ModelCapabilitiesSpec | null;
  capabilities_source?: CapabilitiesSource | null;
}

export interface PricingRefreshResult {
  entries: number;
  info: string | null;
  model?: string;
  pricing_source?: PricingSource;
  rates?: PricingRates;
  has_user_override?: boolean;
  user_override_key?: string | null;
  user_override_rates?: PricingRates | null;
  synced_source?: PricingSource;
  synced_rates?: PricingRates | null;
  context_window?: number | null;
  max_input_tokens?: number | null;
  max_output_tokens?: number | null;
  limits_source?: LimitsSource;
  has_user_limits_override?: boolean;
  user_limits_override_key?: string | null;
  user_override_limits?: ModelTokenLimits | null;
  synced_limits_source?: LimitsSource | null;
  synced_limits?: ModelTokenLimits | null;
  synced_capabilities?: ModelCapabilitiesSpec | null;
  capabilities_source?: CapabilitiesSource | null;
}

export interface PluginReloadResult {
  plugins: Record<string, unknown>[];
  count: number;
  errors: { plugin: string; error: string }[];
  generation?: number;
  requires_new_thread: boolean;
}

export type ExternalImportSourceId = 'claude_code' | 'codex';

export interface ExternalImportSource {
  id: ExternalImportSourceId;
  label: string;
  detected: boolean;
  mcp_count: number;
  skill_count: number;
}

export interface ExternalMcpCandidate {
  id: string;
  source: ExternalImportSourceId;
  name: string;
  transport: 'stdio' | 'http' | 'sse';
  command?: string;
  args?: string[];
  url?: string;
  env_keys: string[];
  has_env_secrets: boolean;
  already_exists: boolean;
  origin_path: string;
}

export interface ExternalSkillCandidate {
  id: string;
  source: ExternalImportSourceId;
  name: string;
  description: string;
  already_exists: boolean;
  origin_path: string;
}

export interface ImportScanResult {
  sources: ExternalImportSource[];
  mcp_servers: ExternalMcpCandidate[];
  skills: ExternalSkillCandidate[];
}

export interface ImportApplyParams {
  mcp_ids: string[];
  skill_ids: string[];
  overwrite?: boolean;
}

export interface ImportApplyResult {
  imported_mcp: string[];
  skipped_mcp: string[];
  imported_skills: string[];
  skipped_skills: string[];
  requires_new_thread: boolean;
  apply_hint?: string;
}

export interface InstalledSkillRecord {
  name: string;
  ref: string;
  description: string;
  scope: string;
  path: string;
  plugin_id?: string | null;
  removable: boolean;
}
