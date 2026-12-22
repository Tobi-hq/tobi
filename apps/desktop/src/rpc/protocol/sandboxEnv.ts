/**
 * Wire types for the Scale API RPCs (`docs/ENVIRONMENT.md` §5.2):
 * `sandbox.env.*`, `sandbox.snapshot.*`, `sandbox.fork`, and `sandbox.artifact.*`.
 *
 * Pure type declarations — field names mirror the `tobi-app-server` handlers in
 * `packages/tobi-harness/src/tobi_harness/app_server/methods/sandbox_env.py`.
 */

export type SandboxEnvTrustState = 'trusted' | 'untrusted' | 'stale' | string;

export interface SandboxEnvCapabilities {
  env_build: boolean;
  snapshots: boolean;
  fork: boolean;
  artifact_relay: boolean;
  persistent_root: string;
}

export interface SandboxEnvRuntimeInfo {
  available: boolean | null;
  engine: string | null;
  version: string | null;
}

export interface SandboxEnvBaseInfo {
  up_to_date?: boolean | null;
  image_ref?: string | null;
  [key: string]: unknown;
}

export interface SandboxEnvSecretKeys {
  build: string[];
  runtime: string[];
}

export interface SandboxEnvStatus {
  workspace_root: string;
  backend_id: string;
  env_file: string;
  present: boolean;
  trusted: boolean;
  trust_state: SandboxEnvTrustState;
  sha256: string | null;
  recorded_sha256: string | null;
  changed: boolean;
  validation_error: string | null;
  env_hash: string;
  base_image: string | null;
  dockerfile: string | null;
  deps_dir: string;
  lockfiles: string[];
  artifacts: string[];
  full_vars: Record<string, string>;
  secret_keys: SandboxEnvSecretKeys;
  ports: number[];
  keep_previous_bases: number;
  capabilities: SandboxEnvCapabilities;
  runtime: SandboxEnvRuntimeInfo;
  base: SandboxEnvBaseInfo;
  stale: boolean;
  gc_candidates: string[];
}

export interface SandboxEnvTrustResult {
  workspace_root: string;
  sha256: string;
  trusted: boolean;
  trusted_at: string | null;
}

export interface SandboxEnvBuildResult {
  workspace_root: string;
  backend_id: string;
  env_hash: string;
  ok: boolean;
  image_ref: string | null;
  logs: string;
  gc_removed: string[];
}

export interface SandboxEnvGcResult {
  removed_images: string[];
  removed_containers: string[];
  removed_volumes: string[];
  skipped: string[];
}

export interface SandboxSnapshotInfo {
  snapshot_id: string;
  name?: string | null;
  created_at?: string | null;
  env_hash?: string | null;
  includes_tier2?: boolean | null;
  [key: string]: unknown;
}

export interface SandboxSnapshotListResult {
  backend_id: string;
  snapshots: SandboxSnapshotInfo[];
}

export interface SandboxSnapshotSaveResult {
  snapshot_id: string;
  name: string;
  backend_id: string;
  thread_id: string;
  created_at?: string | null;
  env_hash?: string | null;
  includes_tier2: boolean;
}

export interface SandboxSnapshotDeleteResult {
  backend_id: string;
  snapshot_id: string;
  deleted: boolean;
}

export type SandboxForkWorkspaceMode = 'worktree' | 'readonly' | 'git_clone';

export interface SandboxForkInstance {
  instance_id?: string;
  workspace_mode?: string;
  [key: string]: unknown;
}

export interface SandboxForkResult {
  backend_id: string;
  count: number;
  workspace_mode: string;
  instances: SandboxForkInstance[];
  relay_id?: string;
}

export interface SandboxArtifactFile {
  path?: string;
  size_bytes?: number;
  [key: string]: unknown;
}

export interface SandboxArtifactExportResult {
  thread_id: string;
  backend_id: string;
  destination: string;
  files: SandboxArtifactFile[];
  total_bytes: number;
  relay_id?: string;
}

export interface SandboxArtifactImportResult {
  thread_id: string;
  backend_id: string;
  relay_id: string;
  files_imported: number;
  bytes_imported: number;
  paths: string[];
}

export interface SandboxPackageEntry {
  name: string;
  version?: string | null;
  [key: string]: unknown;
}

export interface SandboxPackageManagerInfo {
  manager: string;
  packages?: SandboxPackageEntry[];
  [key: string]: unknown;
}

export interface SandboxEnvPackagesListResult {
  workspace_root: string;
  backend_id: string;
  managers: SandboxPackageManagerInfo[];
}

export type SandboxPackageAction = 'add' | 'remove' | 'upgrade';

export interface SandboxEnvPackagesMutateResult {
  workspace_root: string;
  manager: string;
  action: string;
  ok: boolean;
  changed: string[];
  lockfiles: string[];
  logs: string;
  error?: string;
  build?: {
    env_hash?: string | null;
    image_ref?: string | null;
    gc_removed?: string[];
  };
}
