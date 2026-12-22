/**
 * JSON-RPC method map for config, providers, pricing, MCP, plugins,
 * marketplace, themes, sandboxes, projects, worktrees, and diagnostics.
 */
import type { BillingMode } from './core';
import type { ProjectContextBudgetResult, ProjectFolder, ProjectSummary } from './threads';
import type {
  DoctorResult,
  ImportApplyParams,
  ImportApplyResult,
  ImportScanResult,
  InstalledSkillRecord,
  McpServerRecord,
  PluginReloadResult,
  PricingCapabilitiesResult,
  PricingGetResult,
  PricingRefreshResult,
  ProviderAuthCompleteResult,
  ProviderAuthLogoutResult,
  ProviderAuthPollResult,
  ProviderAuthStartResult,
  ProviderAuthState,
  ProviderListResult,
  ProviderModelsResult,
  ProviderQuotaResult,
  ProviderSetParams,
} from './commands_providers';
import type {
  InstalledPluginInfo,
  MarketplacePluginDetail,
  MarketplacePluginSummary,
  MarketplaceSource,
  PluginCapability,
  PluginInspectResult,
  PluginProviderSpec,
  PluginSecretStatusEntry,
  PluginThemeDefinition,
  ThemeExportBundle,
  ThemeWallpaperRotationMode,
  PluginTrustTier,
  PluginUiActionResult,
  PluginUiEntry,
  PluginUiSlot,
  PluginUiTokenResult,
  PluginUiTree,
  PluginUiViewDescriptor,
  SandboxBackendInfo,
  SandboxSessionStatus,
  SandboxTargetInfo,
  SlotConflict,
} from './plugins';
import type {
  SandboxArtifactExportResult,
  SandboxArtifactImportResult,
  SandboxEnvBuildResult,
  SandboxEnvGcResult,
  SandboxEnvPackagesListResult,
  SandboxEnvPackagesMutateResult,
  SandboxEnvStatus,
  SandboxEnvTrustResult,
  SandboxForkResult,
  SandboxForkWorkspaceMode,
  SandboxPackageAction,
  SandboxSnapshotDeleteResult,
  SandboxSnapshotListResult,
  SandboxSnapshotSaveResult,
} from './sandboxEnv';

export interface PlatformRpcMethodMap {
  'config.get': {
    params: { key?: string; scope?: 'effective' | 'user' | 'workspace' };
    result: Record<string, unknown>;
  };
  'config.set': {
    params: { key: string; value: unknown; scope?: 'user' | 'workspace' };
    result: { key: string; value: unknown; requires_new_thread: boolean };
  };
  'provider.list': { params: { workspace_root?: string }; result: ProviderListResult };
  'provider.set': {
    params: ProviderSetParams;
    result: { saved: Record<string, unknown>; status: ProviderListResult };
  };
  'provider.remove': {
    params: { name: string; remove_credential?: boolean; scope?: 'user' | 'workspace' | 'all'; workspace_root?: string };
    result: { removed: boolean; status: ProviderListResult };
  };
  'provider.models': {
    params: {
      provider?: string;
      protocol?: string;
      api_base?: string;
      api_key?: string;
      workspace_root?: string;
    };
    result: ProviderModelsResult;
  };
  'provider.auth.start': {
    params: { provider: string; mode?: string };
    result: ProviderAuthStartResult;
  };
  'provider.auth.poll': {
    params: { flow_id: string };
    result: ProviderAuthPollResult;
  };
  'provider.auth.complete': {
    params: { flow_id: string; code?: string; redirect_url?: string };
    result: ProviderAuthCompleteResult;
  };
  'provider.auth.cancel': {
    params: { flow_id: string };
    result: { cancelled: boolean; flow_id: string };
  };
  'provider.auth.logout': {
    params: { provider: string; workspace_root?: string };
    result: ProviderAuthLogoutResult;
  };
  'provider.auth.status': {
    params: { provider: string };
    result: ProviderAuthState & { provider_id: string };
  };
  'provider.quota': {
    params: { provider?: string; thread_id?: string; force_refresh?: boolean; workspace_root?: string };
    result: ProviderQuotaResult;
  };
  'pricing.get': {
    params: {
      model: string;
      provider?: string;
      auto_fetch?: boolean;
      workspace_root?: string;
      billing_mode?: BillingMode;
    };
    result: PricingGetResult;
  };
  'pricing.refresh': {
    params: { model?: string; provider?: string; workspace_root?: string };
    result: PricingRefreshResult;
  };
  'pricing.capabilities': {
    params: { provider?: string; models: string[]; auto_fetch?: boolean };
    result: PricingCapabilitiesResult;
  };
  'mcp.list': {
    params: { thread_id?: string };
    result: McpServerRecord[] | { servers: McpServerRecord[] };
  };
  'mcp.add': {
    params: {
      name: string;
      transport: 'stdio' | 'http' | 'sse';
      command?: string;
      args?: string[];
      url?: string;
      env?: Record<string, string>;
      scope?: 'user' | 'project';
      workspace_root?: string;
      enabled?: boolean;
    };
    result: {
      name: string;
      scope?: string;
      requires_new_thread: boolean;
      apply_hint?: string;
      servers: McpServerRecord[];
    };
  };
  'mcp.remove': {
    params: { name: string; scope?: 'user' | 'project'; workspace_root?: string };
    result: {
      name: string;
      removed: boolean;
      requires_new_thread: boolean;
      apply_hint?: string;
      servers: McpServerRecord[];
    };
  };
  'mcp.toggle': {
    params: { name: string; enabled: boolean; scope?: 'user' | 'project'; workspace_root?: string };
    result: {
      name: string;
      enabled: boolean;
      requires_new_thread: boolean;
      apply_hint?: string;
      servers: McpServerRecord[];
    };
  };
  'import.scan': {
    params: Record<string, never>;
    result: ImportScanResult;
  };
  'import.apply': {
    params: ImportApplyParams;
    result: ImportApplyResult;
  };
  'skills.list': {
    params: { thread_id?: string; workspace_root?: string };
    result: { skills: InstalledSkillRecord[] };
  };
  'skills.remove': {
    params: { name: string; thread_id?: string; workspace_root?: string };
    result: {
      name: string;
      removed: boolean;
      requires_new_thread: boolean;
      skills: InstalledSkillRecord[];
    };
  };
  'plugin.list': {
    params: { thread_id?: string };
    result: InstalledPluginInfo[] | { plugins: InstalledPluginInfo[]; requires_new_thread?: boolean };
  };
  'plugin.inspect': {
    params: { local_path?: string; url?: string; commit?: string };
    result: PluginInspectResult;
  };
  'plugin.install': {
    params: {
      plugin_id?: string;
      source?: string;
      version?: string;
      url?: string;
      local_path?: string;
      accepted_permissions: boolean;
    };
    result: {
      plugin_id: string;
      version: string;
      requires_new_thread: boolean;
      providers?: PluginProviderSpec[];
      plugin?: InstalledPluginInfo;
    };
  };
  'plugin.uninstall': {
    params: { plugin_id: string };
    result: { uninstalled: boolean; plugin_id: string; requires_new_thread?: boolean };
  };
  'plugin.enable': {
    params: { plugin_id: string };
    result: { enabled: boolean; plugin_id: string; requires_new_thread: boolean };
  };
  'plugin.disable': {
    params: { plugin_id: string };
    result: { enabled: boolean; plugin_id: string; requires_new_thread: boolean };
  };
  'plugin.configure': {
    params: { plugin_id: string; settings: Record<string, unknown> };
    result: { plugin_id: string; settings: Record<string, unknown>; requires_new_thread?: boolean };
  };
  'plugin.secrets.set': {
    params: { plugin_id: string; secrets: Record<string, string> };
    result: { plugin_id: string; updated_keys: string[] };
  };
  'plugin.secrets.delete': {
    params: { plugin_id: string; keys: string[] };
    result: { plugin_id: string; removed_keys: string[] };
  };
  'plugin.secrets.status': {
    params: { plugin_id: string };
    result: { plugin_id?: string; keys: PluginSecretStatusEntry[] };
  };
  'plugin.reload': { params: { plugins_dir?: string }; result: PluginReloadResult };
  'marketplace.source.list': {
    params: Record<string, never>;
    result: { sources: MarketplaceSource[] };
  };
  'marketplace.source.add': {
    params: { alias: string; url: string; branch?: string; enabled?: boolean };
    result: { source: MarketplaceSource };
  };
  'marketplace.source.remove': {
    params: { alias: string };
    result: { removed: boolean; alias: string };
  };
  'marketplace.sync': {
    params: { alias?: string };
    result: { synced: MarketplaceSource[]; errors?: { alias: string; error: string }[] };
  };
  'marketplace.search': {
    params: {
      query?: string;
      capability?: PluginCapability;
      trust_tier?: PluginTrustTier;
      source?: string;
      limit?: number;
      cursor?: string | null;
    };
    result: { plugins: MarketplacePluginSummary[]; next_cursor?: string | null; sources_count?: number };
  };
  'marketplace.detail': {
    params: { plugin_id: string; source?: string; version?: string };
    result: MarketplacePluginDetail;
  };
  'plugin.ui.list': {
    params: { slot?: PluginUiSlot | string; slot_key?: string; thread_id?: string };
    result: {
      views: PluginUiViewDescriptor[];
      entries?: PluginUiEntry[];
      conflicts?: SlotConflict[];
    };
  };
  'plugin.ui.render': {
    params: { plugin_id: string; view_id: string; thread_id?: string; params?: Record<string, unknown> };
    result: { tree: PluginUiTree; plugin_id?: string; view_id?: string };
  };
  'plugin.ui.action': {
    params: {
      plugin_id: string;
      view_id: string;
      action_id: string;
      values?: Record<string, unknown>;
      thread_id?: string;
    };
    result: PluginUiActionResult;
  };
  'plugin.ui.token': {
    params: { plugin_id: string; view_id: string; thread_id?: string };
    result: PluginUiTokenResult;
  };
  'theme.list': {
    params: Record<string, never>;
    result: { themes: PluginThemeDefinition[]; overrides?: Record<string, string> };
  };
  'theme.get': {
    params: { theme_id: string };
    result: { theme: PluginThemeDefinition; overrides?: Record<string, string> };
  };
  'theme.override': {
    params: { tokens: Record<string, string>; plugin_id?: string; replace?: boolean; thread_id?: string };
    result: { overrides: Record<string, string>; plugin_id?: string | null };
  };
  'theme.clear_override': {
    params: { plugin_id?: string; thread_id?: string };
    result: { cleared?: boolean; overrides: Record<string, string> };
  };
  'theme.delete': {
    params: { theme_id: string };
    result: {
      deleted: boolean;
      theme_id: string;
      was_active?: boolean;
      fallback_appearance?: 'light' | 'dark';
      removed_assets?: string[];
    };
  };
  'theme.save': {
    params: {
      id?: string;
      theme_id?: string;
      name: string;
      appearance: 'light' | 'dark';
      description?: string;
      tokens?: Record<string, string>;
      ansi?: Record<string, string>;
      syntax?: Record<string, string>;
      wallpapers?: Array<{ file: string; label?: string }>;
      active_wallpaper_index?: number;
      rotation_mode?: ThemeWallpaperRotationMode;
      rotation_minutes?: number;
      opacity?: number;
      blur?: number;
      glass?: boolean;
    };
    result: {
      theme: PluginThemeDefinition;
      summary: PluginThemeDefinition;
    };
  };
  'theme.wallpaper.add': {
    params: {
      theme_id?: string;
      filename?: string;
      data_base64: string;
      label?: string;
    };
    result: {
      file: string;
      label: string;
      kind: 'image' | 'video';
      mime_type: string;
      theme?: PluginThemeDefinition | null;
    };
  };
  'theme.wallpaper.remove': {
    params: {
      theme_id: string;
      index?: number;
      file?: string;
    };
    result: {
      theme: PluginThemeDefinition;
      removed_files: string[];
      cleaned_assets?: string[];
    };
  };
  'theme.export': {
    params: {
      theme_id: string;
      include_assets?: boolean;
    };
    result: {
      bundle: ThemeExportBundle;
    };
  };
  'theme.import': {
    params: {
      bundle: ThemeExportBundle | Record<string, unknown>;
      overwrite?: boolean;
    };
    result: {
      theme: PluginThemeDefinition;
      summary: PluginThemeDefinition;
    };
  };
  'sandbox.backend.list': {
    params: { workspace_root?: string };
    result: {
      backends: SandboxBackendInfo[];
      default_backend?: string;
      default_config?: Record<string, unknown>;
    };
  };
  'sandbox.backend.targets': {
    params: { backend_id: string; workspace_root?: string };
    result: {
      backend_id: string;
      supports_targets: boolean;
      targets: SandboxTargetInfo[];
    };
  };
  'memory.list': {
    params: { scope?: 'all' | 'project' | 'global'; workspace_root?: string; thread_id?: string };
    result: {
      workspace_root: string;
      dirs: { project: string; global: string };
      files: Array<{
        scope: 'project' | 'global';
        name: string;
        path: string;
        lines: number;
        size_bytes: number;
        updated_at: number;
      }>;
    };
  };
  'memory.read': {
    params: { scope: 'project' | 'global'; name: string; workspace_root?: string; thread_id?: string };
    result: {
      scope: 'project' | 'global';
      name: string;
      path: string;
      content: string;
      lines: number;
      size_bytes: number;
      exists: boolean;
    };
  };
  'memory.write': {
    params: {
      scope: 'project' | 'global';
      name: string;
      content: string;
      workspace_root?: string;
      thread_id?: string;
    };
    result: {
      ok: boolean;
      scope: 'project' | 'global';
      name: string;
      path: string;
      lines: number;
      size_bytes: number;
      requires_new_thread: boolean;
    };
  };
  'memory.delete': {
    params: { scope: 'project' | 'global'; name: string; workspace_root?: string; thread_id?: string };
    result: {
      ok: boolean;
      deleted: boolean;
      scope: 'project' | 'global';
      name: string;
      path: string;
      requires_new_thread: boolean;
    };
  };
  'sandbox.env.status': {
    params: { workspace_root: string; backend_id?: string };
    result: SandboxEnvStatus;
  };
  'sandbox.env.trust': {
    params: { workspace_root: string; sha256: string };
    result: SandboxEnvTrustResult;
  };
  'sandbox.env.build': {
    params: {
      workspace_root: string;
      backend_id?: string;
      force?: boolean;
      gc_old?: boolean;
    };
    result: SandboxEnvBuildResult;
  };
  'sandbox.env.gc': {
    params: { workspace_root?: string; backend_id?: string; prune_orphans?: boolean };
    result: SandboxEnvGcResult;
  };
  'sandbox.snapshot.list': {
    params: { backend_id: string; workspace_root?: string };
    result: SandboxSnapshotListResult;
  };
  'sandbox.snapshot.save': {
    params: { thread_id: string; name: string; include_tier2?: boolean };
    result: SandboxSnapshotSaveResult;
  };
  'sandbox.snapshot.delete': {
    params: { backend_id: string; snapshot_id: string };
    result: SandboxSnapshotDeleteResult;
  };
  'sandbox.fork': {
    params: {
      source_thread_id?: string;
      snapshot_id?: string;
      count?: number;
      workspace_mode?: SandboxForkWorkspaceMode;
      relay_artifacts?: boolean;
    };
    result: SandboxForkResult;
  };
  'sandbox.artifact.export': {
    params: { thread_id: string; paths?: string[]; destination?: 'host' | 'relay' };
    result: SandboxArtifactExportResult;
  };
  'sandbox.artifact.import': {
    params: { thread_id: string; relay_id: string; paths?: string[] };
    result: SandboxArtifactImportResult;
  };
  'sandbox.env.packages.list': {
    params: { workspace_root: string; backend_id?: string };
    result: SandboxEnvPackagesListResult;
  };
  'sandbox.env.packages.mutate': {
    params: {
      workspace_root: string;
      backend_id?: string;
      manager: string;
      action: SandboxPackageAction;
      packages: string[];
      dev?: boolean;
      rebuild_base?: boolean;
    };
    result: SandboxEnvPackagesMutateResult;
  };
  'sandbox.session.status': {
    params: { thread_id: string };
    result: SandboxSessionStatus;
  };
  'sandbox.session.suspend': {
    params: { thread_id: string };
    result: SandboxSessionStatus & { suspended?: boolean };
  };
  'sandbox.session.resume': {
    params: { thread_id: string };
    result: SandboxSessionStatus & { resumed?: boolean };
  };
  'sandbox.metrics': {
    params: { thread_id: string };
    result: {
      thread_id: string;
      backend_id: string;
      fs_mode: string;
      state: string;
      sampled_at: string;
      probe_latency_ms: number;
      cpu_percent: number | null;
      cpu_count: number | null;
      load_avg: number[] | null;
      mem_used_bytes: number | null;
      mem_total_bytes: number | null;
      mem_percent: number | null;
      disk_used_bytes: number | null;
      disk_total_bytes: number | null;
      disk_percent: number | null;
      uptime_s: number | null;
      process_count: number | null;
    };
  };
  'sandbox.port.list': {
    params: { thread_id: string };
    result: {
      thread_id: string;
      backend_id: string;
      supports_port_forward: boolean;
      ports: import('./plugins').SandboxPortForwardInfo[];
    };
  };
  'sandbox.port.forward': {
    params: {
      thread_id: string;
      remote_port: number;
      local_port?: number;
      protocol?: 'http' | 'https' | 'tcp';
      label?: string;
      public_preview?: boolean;
    };
    result: import('./plugins').SandboxPortForwardInfo & {
      thread_id: string;
      port: import('./plugins').SandboxPortForwardInfo;
    };
  };
  'sandbox.port.unforward': {
    params: { thread_id: string; forward_id?: string; remote_port?: number };
    result: { thread_id: string; forward_id: string; unforwarded: boolean };
  };
  'sandbox.sync.status': {
    params: { thread_id: string };
    result: import('./plugins').SandboxFileSyncStatus;
  };
  'sandbox.sync.start': {
    params: {
      thread_id: string;
      local_path?: string;
      remote_path?: string;
      direction?: 'bidirectional' | 'upload' | 'download';
      watch?: boolean;
      ignore?: string[];
      delete?: boolean;
      interval_ms?: number;
      conflict?: 'newer' | 'local' | 'remote';
      concurrency?: number;
    };
    result: import('./plugins').SandboxFileSyncStatus;
  };
  'sandbox.sync.stop': {
    params: { thread_id: string; sync_id?: string };
    result: { thread_id: string; sync_id: string; stopped: boolean };
  };
  'sandbox.sync.now': {
    params: {
      thread_id: string;
      sync_id?: string;
      direction?: 'bidirectional' | 'upload' | 'download';
      concurrency?: number;
    };
    result: import('./plugins').SandboxFileSyncStatus;
  };
  'remote.info': { params: { thread_id?: string }; result: Record<string, unknown> };
  'worktree.list': { params: { workspace_root?: string }; result: unknown[] | { worktrees: unknown[] } };
  'worktree.create': {
    params: { workspace_root: string; branch?: string; name?: string; thread_id?: string };
    result: { worktree_id: string; path: string; branch: string };
  };
  'worktree.apply': {
    params: { worktree_id: string; workspace_root?: string; dry_run?: boolean };
    result: {
      applied: boolean;
      worktree_id: string;
      patch_bytes: number;
      dry_run?: boolean;
      clean?: boolean;
      message?: string;
    };
  };
  'worktree.remove': {
    params: { worktree_id: string; workspace_root?: string; force?: boolean };
    result: { removed: boolean; worktree_id: string };
  };
  'doctor.check': { params: { fix?: boolean }; result: DoctorResult };
  'project.list': {
    params: Record<string, never>;
    result: { projects: ProjectSummary[] };
  };
  'project.create': {
    params: {
      name?: string;
      folders?: ProjectFolder[];
      workspace_root?: string;
      project_id?: string;
      adopt_workspace_roots?: string[];
    };
    result: { project: ProjectSummary };
  };
  'project.update': {
    params: {
      project_id: string;
      name?: string;
      folders?: ProjectFolder[];
      primary_path?: string;
      adopt_workspace_roots?: string[];
    };
    result: { project: ProjectSummary };
  };
  'project.delete': {
    params: { project_id: string };
    result: { deleted: boolean };
  };
  'project.context_budget': {
    params: {
      project_id?: string;
      folders?: Array<string | ProjectFolder>;
      workspace_root?: string;
    };
    result: ProjectContextBudgetResult;
  };
  'storage.inspect': {
    params: Record<string, never>;
    result: StorageInspectResult;
  };
  'storage.clean': {
    params: { targets: StorageCleanTarget[] };
    result: StorageCleanResult;
  };
  'sandbox.global.list': {
    params: { include_snapshots?: boolean };
    result: SandboxGlobalListResult;
  };
  'sandbox.fork.destroy': {
    params: { instance_id: string; backend_id?: string };
    result: { instance_id: string; backend_id: string; destroyed: boolean };
  };
}

export interface SandboxGlobalSessionItem {
  thread_id: string;
  title: string;
  workspace_root: string;
  backend_id: string;
  policy: string;
  state: string;
  active_turn: boolean;
  is_subagent: boolean;
}

export interface SandboxGlobalForkItem {
  instance_id: string;
  backend_id: string;
  mode: string;
  source_root: string;
  workspace_root: string;
  session_id: string;
  snapshot_id?: string | null;
  image_ref?: string | null;
}

export interface SandboxGlobalEnvItem {
  workspace_root: string;
  trust_state?: string | null;
  trusted: boolean;
  env_hash?: string | null;
  env_id?: string | null;
  base?: string | null;
}

export interface SandboxGlobalSnapshotItem {
  snapshot_id: string;
  name?: string;
  kind?: string;
  env_hash?: string;
  workspace_root: string;
  backend_id: string;
}

export interface SandboxGlobalListResult {
  sessions: SandboxGlobalSessionItem[];
  forks: SandboxGlobalForkItem[];
  environments: SandboxGlobalEnvItem[];
  snapshots: SandboxGlobalSnapshotItem[];
  backends: Record<string, unknown>[];
  runtime: {
    available: boolean;
    engine?: string | null;
    version?: string;
    mode?: string;
    reason?: string;
  } | null;
}

export type StorageCategoryId =
  | 'orphan_sessions'
  | 'caches_logs'
  | 'archived_sessions'
  | 'active_step_archives'
  | 'active_attachments'
  | 'state_db'
  | 'themes_assets'
  | 'plugins'
  | 'other';

export type StorageCleanTarget =
  | 'orphan_sessions'
  | 'caches_logs'
  | 'archived_sessions'
  | 'active_step_archives'
  | 'vacuum_db';

export interface StorageCategoryInfo {
  id: StorageCategoryId;
  bytes: number;
  file_count: number;
  path: string;
  cleanable: boolean;
  safe_auto: boolean;
  action?: StorageCleanTarget;
}

export interface StorageInspectResult {
  root_path: string;
  total_bytes: number;
  total_files: number;
  reclaimable_bytes: number;
  safe_reclaimable_bytes: number;
  categories: StorageCategoryInfo[];
}

export interface StorageCleanResult {
  ok: boolean;
  targets: StorageCleanTarget[];
  freed_bytes: number;
  deleted_files: number;
  errors: string[];
  snapshot: StorageInspectResult;
}
