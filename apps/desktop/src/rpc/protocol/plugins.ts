import type {
  SandboxPolicy,
} from './core';
import type {
  ProviderAuthMode,
  ProviderAuthState,
  ProviderMode,
} from './commands_providers';

// ---------------------------------------------------------------------------
// Plugins, Marketplace, Declarative UI, Sandboxed WebView & Sandbox Backends
// (docs/PLUGINS.md §§2, 5, 6, 7, 8)
// ---------------------------------------------------------------------------

export type PluginTier = 'stable' | 'kernel';
export type PluginTrustTier = 'official' | 'verified' | 'community' | 'local' | 'unverified';
export type PluginCapability =
  | 'backend'
  | 'sandbox'
  | 'frontend'
  | 'skills'
  | 'themes'
  | 'providers'
  | 'mcp'
  | 'hooks';

export interface PluginProviderSpec {
  entry?: string;
  provider_id?: string;
  label?: string;
  mode?: ProviderMode;
  protocol?: string;
  protocol_id?: string | null;
  protocol_label?: string;
  register_wire_format?: boolean;
  billing_mode?: string;
  profile?: string;
  auth_modes?: ProviderAuthMode[];
  default_model?: string;
  default_api_base?: string;
  requires_api_key?: boolean;
  docs_url?: string;
  supports_model_discovery?: boolean;
}

export interface PluginPermissions {
  fs_read?: boolean;
  fs_write?: boolean;
  network_hosts?: string[];
  spawn_subprocesses?: boolean;
  sandbox_exec?: boolean;
  rpc_read_thread?: boolean;
  rpc_write_thread?: boolean;
  kernel_in_process?: boolean;
  theme_override?: boolean;
  provider_register?: boolean;
  [key: string]: unknown;
}

export interface PluginSettingSchema {
  type: 'string' | 'integer' | 'number' | 'boolean';
  title?: string;
  description?: string;
  default?: unknown;
  enum?: Array<string | number>;
  minimum?: number;
  maximum?: number;
}

export interface PluginSecretSchema {
  title?: string;
  description?: string;
  required?: boolean;
  env_hint?: string;
}

export interface PluginSecretStatusEntry {
  key: string;
  configured: boolean;
  required: boolean;
  title?: string;
  description?: string;
  env_hint?: string;
}

export interface MarketplaceSource {
  alias: string;
  url: string;
  branch?: string;
  last_synced_at?: string | null;
  enabled: boolean;
  plugin_count?: number;
  error?: string | null;
}

export interface MarketplacePluginSummary {
  id: string;
  name: string;
  publisher: string;
  summary: string;
  description?: string;
  license?: string;
  trust_tier: PluginTrustTier;
  tier?: PluginTier;
  plugin_api?: string;
  capabilities: PluginCapability[];
  tags?: string[];
  homepage?: string;
  repository?: string;
  latest: string;
  source?: string;
  source_alias?: string;
  installed?: boolean;
  installed_version?: string | null;
  enabled?: boolean;
  permissions?: PluginPermissions;
  providers?: PluginProviderSpec[];
  icon?: string | null;
}

export interface MarketplaceVersionMeta {
  plugin_api: string;
  tier: PluginTier;
  python_requires?: string;
  sha256_manifest?: string;
  source?: Record<string, unknown>;
  permissions?: PluginPermissions;
}

export type PermissionDiffBucket = Record<string, boolean | string[]> | string[];

export interface PermissionDiff {
  added: PermissionDiffBucket;
  removed: PermissionDiffBucket;
  unchanged: PermissionDiffBucket;
  has_escalation?: boolean;
  is_upgrade?: boolean;
  previous_version?: string | null;
  target_version?: string | null;
}

export interface MarketplacePluginDetail {
  id: string;
  name: string;
  publisher: string;
  summary: string;
  description?: string;
  readme?: string;
  changelog?: string;
  license?: string;
  trust_tier: PluginTrustTier;
  tier?: PluginTier;
  plugin_api?: string;
  capabilities: PluginCapability[];
  tags?: string[];
  homepage?: string;
  repository?: string;
  icon?: string | null;
  latest: string;
  version?: string;
  versions?: string[];
  version_info?: MarketplaceVersionMeta;
  source?: string;
  source_alias?: string;
  permissions: PluginPermissions;
  permission_diff?: PermissionDiff | null;
  providers?: PluginProviderSpec[];
  settings?: Record<string, PluginSettingSchema>;
  secrets?: Record<string, PluginSecretSchema>;
  installed?: boolean;
  installed_version?: string | null;
  enabled?: boolean;
}

export interface PluginInspectResult {
  id: string;
  name: string;
  version: string;
  summary: string;
  description?: string;
  license?: string;
  icon?: string | null;
  tier: PluginTier;
  plugin_api: string;
  spec_format?: 'tobi' | 'agent-plugins';
  spec_version?: string | null;
  warnings?: string[];
  trust_tier: PluginTrustTier;
  capabilities: PluginCapability[];
  permissions: PluginPermissions;
  permission_diff?: PermissionDiff | null;
  tools: string[];
  commands: string[];
  providers?: PluginProviderSpec[];
  secrets: Record<string, PluginSecretSchema>;
  install_target_path: string;
}

export interface InstalledPluginInfo {
  plugin_id: string;
  id?: string;
  name?: string;
  publisher?: string;
  version: string;
  tier: PluginTier;
  plugin_api: string;
  spec_format?: 'tobi' | 'agent-plugins';
  spec_version?: string | null;
  enabled: boolean;
  trust_tier?: PluginTrustTier;
  capabilities: PluginCapability[];
  health?:
    | 'healthy'
    | 'degraded'
    | 'error'
    | 'disabled'
    | 'stopped'
    | string
    | { ok?: boolean; host_running?: boolean; status?: string; error?: string | null }
    | null;
  status?: string;
  error?: string | null;
  source?: string;
  install_path?: string;
  license?: string;
  summary?: string;
  description?: string;
  homepage?: string;
  icon?: string | null;
  requires_new_thread?: boolean;
  permissions?: PluginPermissions;
  settings_schema?: Record<string, PluginSettingSchema>;
  settings?: Record<string, unknown>;
  secrets_schema?: Record<string, PluginSecretSchema>;
  tools?: string[];
  commands?: string[];
  rpc_namespace?: string | null;
  providers?: PluginProviderSpec[];
  provider_auth_states?: Record<string, ProviderAuthState>;
}

export type PluginUiShortSlot =
  | 'inspector_tab'
  | 'thread_item'
  | 'left_rail_view'
  | 'status_hud'
  | 'settings_panel'
  | 'side_panel'
  | 'settings_section'
  | 'composer_companion'
  | 'floating_widget'
  | 'companion_window';

export type PluginUiCanonicalSlot =
  | 'workbench.left_rail'
  | 'workbench.right_rail'
  | 'workbench.side_panel'
  | 'workbench.header.actions'
  | 'workbench.overlay'
  | 'workbench.companion_window'
  | 'conversation.header'
  | 'conversation.composer.above'
  | 'conversation.composer.actions'
  | 'conversation.item'
  | 'conversation.tool_call'
  | 'inspector.tabs'
  | 'settings.sections'
  | 'settings.section'
  | 'status_bar.left'
  | 'status_bar.right'
  | `ext.${string}`;

export type PluginUiSlot = PluginUiShortSlot | PluginUiCanonicalSlot;

export type PluginUiLayer = 'declarative' | 'webview';
export type SlotCompositionMode = 'list' | 'keyed' | 'single' | 'chain';
export type SettingsGroup = 'plugins' | 'appearance' | 'sandbox';

export interface PluginUiViewDescriptor {
  plugin_id: string;
  view_id: string;
  slot: PluginUiSlot;
  canonical_slot?: string;
  raw_slot?: string;
  layer: PluginUiLayer;
  kind?: PluginUiLayer;
  title: string;
  icon?: string;
  plugin_icon?: string | null;
  entry_html?: string;
  slot_mode?: SlotCompositionMode;
  slot_key?: string | null;
  order?: number;
  default_pinned?: boolean;
  settings_group?: SettingsGroup;
}

export interface PluginUiEntry extends PluginUiViewDescriptor {
  canonical_slot: string;
  slot_mode: SlotCompositionMode;
  order: number;
}

export interface SlotConflict {
  slot: string;
  slot_mode: SlotCompositionMode | string;
  slot_key?: string | null;
  winner?: { plugin_id: string; view_id: string; [key: string]: unknown };
  shadowed?: Array<{ plugin_id: string; view_id: string; [key: string]: unknown }>;
  message?: string;
}

export type ActivityAgentState =
  | 'idle'
  | 'thinking'
  | 'running_tool'
  | 'awaiting_approval'
  | 'folding'
  | 'completed'
  | 'error';

export type ActivityToolKind = 'read' | 'edit' | 'shell' | 'search' | 'other';

/** Sanitized coarse activity pulse bridged to companion/pet WebViews (`tobi:activity`). */
export interface ActivityEvent {
  agent_state: ActivityAgentState;
  tool_kind?: ActivityToolKind | null;
  kv_hit_rate?: number | null;
  ttl_expired?: boolean;
}

export type ThemeAppearance = 'light' | 'dark';
export type ThemeWallpaperRotationMode = 'fixed' | 'sequential' | 'random';

export interface ThemeWallpaperEntry {
  file: string;
  label?: string;
  kind: 'image' | 'video';
  mime_type: string;
  url: string;
}

export interface ThemeWallpaper {
  file: string;
  kind: 'image' | 'video';
  mime_type: string;
  opacity: number;
  blur: number;
  glass?: boolean;
  url: string;
}

export interface PluginThemeDefinition {
  id: string;
  theme_id?: string;
  plugin_id?: string | null;
  name: string;
  appearance: ThemeAppearance;
  description?: string;
  source?: 'plugin' | 'user';
  removable?: boolean;
  wallpaper?: ThemeWallpaper | null;
  wallpapers?: ThemeWallpaperEntry[];
  active_wallpaper_index?: number;
  rotation_mode?: ThemeWallpaperRotationMode;
  rotation_minutes?: number;
  opacity?: number;
  blur?: number;
  glass?: boolean;
  preview_tokens?: Record<string, string>;
  token_count?: number;
  tokens?: Record<string, string>;
  ansi?: Record<string, string>;
  syntax?: Record<string, string>;
}

export interface ThemeExportBundle {
  format: 'tobi-theme-bundle';
  version: number;
  theme: Record<string, unknown>;
  assets: Record<string, { mime_type: string; data_base64: string }>;
  skipped_assets?: string[];
}

export type PluginUiNodeType =
  | 'stack'
  | 'row'
  | 'card'
  | 'tabs'
  | 'divider'
  | 'text'
  | 'markdown'
  | 'code_block'
  | 'diff_view'
  | 'table'
  | 'badge'
  | 'key_value'
  | 'progress'
  | 'empty_state'
  | 'input'
  | 'select'
  | 'toggle'
  | 'button'
  | 'action_bar';

export interface PluginUiNode {
  type: PluginUiNodeType;
  id?: string;
  props?: Record<string, unknown>;
  children?: PluginUiNode[];
  // stack / row
  gap?: number | 'none' | 'xs' | 'sm' | 'md' | 'lg';
  align?: 'start' | 'center' | 'end' | 'stretch';
  justify?: 'start' | 'center' | 'end' | 'between';
  wrap?: boolean;
  // card / section / tabs
  title?: string;
  subtitle?: string;
  tabs?: { id: string; label: string; content: PluginUiNode[] | PluginUiNode }[];
  active?: string;
  default_tab?: string;
  // text / markdown / badge
  text?: string;
  content?: string;
  value?: string | number | boolean;
  variant?: string;
  tone?: string;
  // code_block / diff_view
  code?: string;
  lang?: string;
  language?: string;
  diff?: string;
  filename?: string;
  // table
  columns?: Array<string | { key: string; label: string; align?: 'left' | 'center' | 'right' }>;
  rows?: Array<Array<string | number | boolean | null> | Record<string, unknown>>;
  // key_value
  items?: Array<{ key: string; label?: string; value: string | number | boolean | null }>;
  entries?: Record<string, unknown>;
  // progress
  percent?: number;
  max?: number;
  label?: string;
  // empty_state
  icon?: string;
  description?: string;
  // input / select / toggle / button
  name?: string;
  placeholder?: string;
  input_type?: 'text' | 'password' | 'number' | 'url' | 'search';
  options?: Array<string | { value: string; label: string }>;
  checked?: boolean;
  disabled?: boolean;
  action_id?: string;
  [key: string]: unknown;
}

export interface PluginUiTree {
  schema_version?: '1' | string;
  view_id?: string;
  title?: string | null;
  root?: PluginUiNode;
  nodes?: PluginUiNode[];
  state?: Record<string, unknown>;
  /** For `chain` slot handlers: `false` delegates to the next handler / built-in fallback. */
  handled?: boolean;
  [key: string]: unknown;
}

export interface PluginUiEffect {
  kind?: 'notify' | 'toast' | 'open_external' | 'refresh' | string;
  type?: string;
  payload?: Record<string, unknown>;
  message?: string;
  level?: 'info' | 'success' | 'warn' | 'error';
  url?: string;
  [key: string]: unknown;
}

export interface PluginUiActionResult {
  tree?: PluginUiTree | null;
  effects?: PluginUiEffect[];
  ok?: boolean;
}

export interface PluginUiTokenResult {
  token: string;
  url: string;
  expires_at?: string | number;
  plugin_id?: string;
  view_id?: string;
  permissions?: PluginPermissions;
}

export type SandboxBackendKind = 'local_os' | 'local_container' | 'docker' | 'remote_cloud';
export type SandboxFsMode = 'host_shared' | 'proxied';
export type SandboxIsolationLevel = 'os_enforced' | 'process_job_only' | 'none';

export interface SandboxEnforcementInfo {
  enforced?: boolean;
  backend?: string;
  isolation_level?: SandboxIsolationLevel;
  reason?: string;
  [key: string]: unknown;
}

export interface SandboxPortForwardInfo {
  forward_id: string;
  remote_port: number;
  local_host: string;
  local_port?: number | null;
  protocol: 'http' | 'https' | 'tcp' | string;
  local_url?: string | null;
  preview_url?: string | null;
  label?: string;
  state: 'active' | 'starting' | 'stopped' | 'error' | string;
  error?: string | null;
}

export interface SandboxFileSyncChange {
  path: string;
  action: 'uploaded' | 'downloaded' | 'deleted_local' | 'deleted_remote' | string;
  size: number;
  ts?: number | null;
}

export interface SandboxFileSyncStatus {
  sync_id: string;
  session_id: string;
  thread_id: string;
  backend_id: string;
  engine: 'native' | 'core_fallback' | string;
  state: 'idle' | 'syncing' | 'watching' | 'paused' | 'error' | 'stopped' | string;
  direction: 'bidirectional' | 'upload' | 'download' | string;
  conflict: 'newer' | 'local' | 'remote' | string;
  watch: boolean;
  delete: boolean;
  interval_ms: number;
  concurrency?: number;
  local_path: string;
  remote_path: string;
  ignore: string[];
  files_uploaded: number;
  files_downloaded: number;
  files_deleted: number;
  last_sync_at?: number | null;
  last_error?: string | null;
  recent_changes?: SandboxFileSyncChange[];
}

export interface SandboxBackendInfo {
  backend_id: string;
  plugin_id?: string | null;
  name?: string;
  description?: string;
  kind: SandboxBackendKind;
  fs_mode: SandboxFsMode;
  supported_policies: SandboxPolicy[];
  supports_ro_git: boolean;
  supports_network_isolation: boolean;
  supports_native_checkpoint: boolean;
  supports_suspend_resume: boolean;
  supports_port_forward?: boolean;
  supports_file_sync?: boolean;
  supports_pty?: boolean;
  supports_targets?: boolean;
  configured: boolean;
  missing_secrets?: string[];
  sandbox_enforcement?: SandboxEnforcementInfo;
}

export interface SandboxTargetInfo {
  target_id: string;
  label: string;
  description?: string | null;
  status?: string | null;
  config: Record<string, unknown>;
  is_default?: boolean;
}

export interface SandboxSessionStatus {
  thread_id: string;
  backend_id: string;
  session_id: string;
  state: 'ready' | 'starting' | 'suspended' | 'error' | string;
  fs_mode: SandboxFsMode;
  supports_port_forward?: boolean;
  supports_file_sync?: boolean;
  health?: Record<string, unknown>;
  sandbox_enforcement?: SandboxEnforcementInfo;
}
