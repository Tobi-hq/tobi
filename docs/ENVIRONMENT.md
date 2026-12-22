# Tobi Scalable Sandbox Environment Specification (Design RFC)

> **Status:** Design Draft (v1)  
> **Language:** English · [简体中文](zh-CN/ENVIRONMENT.md)

This document specifies **Tobi's Scalable Sandbox Environment**—a lightweight, OCI-based environment contract (`.tobi/env.yaml`), a **Three-Tier Storage Model**, a cross-platform local/remote OCI control layer (`sandbox-oci`), and additive-only **Scale APIs** (`env`, `snapshot`, `fork`, `artifact_relay`) on top of `tobi-plugin-sdk` (`plugin_api = "1"`).

It serves as the foundational infrastructure layer beneath interactive sandboxes and [Tobi Workflows](WORKFLOWS.md).

Related documents:
- [SANDBOX.md](SANDBOX.md) — Core provider-neutral Sandbox API & `tobi-agentd`
- [WORKFLOWS.md](WORKFLOWS.md) — Multi-stage agent workflows consuming this scalable sandbox layer
- [PLUGINS.md](PLUGINS.md) — Stable Tier `plugin_api = "1"` & `SandboxBackend` / `SandboxSession`
- [../AGENTS.md](../AGENTS.md) — Hard architectural invariants (Frozen Sandbox per Thread, Windows rules, Pure RPC Desktop)

---

## 1. Design Goals & Principles

1. **Fast Persistent Environments, Zero Heavy Ops**: Developers should configure a persistent, reproducible agent environment in under 5 minutes without maintaining Kubernetes clusters or custom Firecracker schedulers.
2. **One Common Currency — OCI Images + Git Checkpoints**: Local containers (Apple `container`, Docker, Podman), remote SSH Linux boxes, cloud sandboxes (InstaBox), and enterprise self-hosted platforms (OpenSandbox) all speak **OCI images** and **Git checkpoints**.
3. **No Redundant Full-Repo Copies**: Source code stays single-copy on local machines; heavy build artifacts and dependencies live in native Linux volumes and copy-on-write (CoW) image layers.
4. **Seamless Scale (1 → N) Across Local & Cloud**: The exact same `.tobi/env.yaml` runs as 1 cheap local container during daily coding and scales out to N parallel sandboxes locally, on an internal SSH Docker host, or in the cloud for heavy builds and verification.
5. **100% Additive `plugin_api = "1"` Compatibility**: Existing `SandboxBackend` plugins continue working unmodified; new scale capabilities are capability-gated with explicit degradation.

---

## 2. Three-Tier Storage Model

Tobi separates every project's filesystem into **three explicit tiers**:

| Tier | Contents | Backing Storage | Lifecycle & Scale Semantics |
|---|---|---|---|
| **Tier 1 (Source)** | Project source code (`/workspace`) | **Local (single)**: host bind mount (1 authoritative copy, negligible I/O overhead).<br>**Local (parallel writes)**: independent Git worktree bind mounts sharing `.git` objects.<br>**Cloud / Remote**: Git repo checkout or lightweight delta sync. | Authoritative source of truth. Never duplicated with `node_modules` or build caches. |
| **Tier 2 (Artifacts & Build State)** | Build outputs & runtime caches (`dist/`, `target/`, `.next/`, test DBs) | **Native persistent volume** inside the container/sandbox (full Linux ext4/overlay speed). Copied out to the host only on demand. | When scaling out to N downstream test sandboxes, copied/distributed via a **Shared Artifact Relay Volume** so test sandboxes skip redundant recompilation. |
| **Tier 3 (System & Dependencies)** | OS runtime, CLI tools, language packages (`node_modules`, `.venv`, cargo cache) | **Baked into the base OCI Image / Cloud Snapshot** alongside system files, keyed by `lockfiles` SHA-256 hash. | Rebuilt automatically when lockfiles change; **old Tier-3 images/snapshots are automatically garbage-collected (GC)**. |

### 2.1 Preventing Tier-1 Mounts from Shadowing Tier-3 Dependencies

Many toolchains default to placing dependencies inside the source tree (e.g., `/workspace/node_modules` or `/workspace/.venv`). If Tier 1 bind-mounts the host directory onto `/workspace`, it would shadow Tier-3 dependencies baked into the image or pollute the host folder.

**Normative rule**:
- Tier-3 dependencies MUST be installed into an **out-of-tree path under the sandbox's persistent root** (default: `/data/tobi-deps/`, resolved dynamically from `SandboxCapabilities.persistent_root` or `${TOBI_PERSISTENT_ROOT}/tobi-deps`, e.g., `/data/tobi-deps/.venv`, `/data/tobi-deps/node_modules`) and wired via standard runtime environment variables (`VIRTUAL_ENV`, `UV_PROJECT_ENVIRONMENT`, `PATH`, `NODE_PATH`, `CARGO_HOME`).
- Sandbox plugins that use a non-standard persistent directory (e.g., `/home/sandbox` instead of `/data`) declare `persistent_root` in `SandboxCapabilities` / `SandboxSessionInfo`, so `.tobi/env.yaml` stays portable without hardcoded paths.
- This guarantees the host working tree stays clean while Tier-3 dependencies survive suspend/resume on cloud sandboxes and share CoW layers on local containers.

---

## 3. Declarative Environment Contract (`.tobi/env.yaml`)

A minimal, version-controlled file at `<workspace_root>/.tobi/env.yaml` (protected by **SHA-256 trust pinning** in SQLite—never auto-executed from untrusted repos):

```yaml
id: tobi-dev
# Standard OCI image OR relative path to an existing Dockerfile / .devcontainer/devcontainer.json
base: python:3.12-slim
# dockerfile: ./Dockerfile

# Tier-3 dependency install (runs once per lockfile hash -> baked into OCI image / Snapshot)
# Defaults to "${TOBI_PERSISTENT_ROOT}/tobi-deps" (typically /data/tobi-deps; reported by the sandbox backend)
deps_dir: ${TOBI_PERSISTENT_ROOT}/tobi-deps
lockfiles:
  - pyproject.toml
  - uv.lock
setup:
  - name: Create isolated virtualenv
    run: uv venv ${TOBI_DEPS_DIR}/.venv
  - name: Install Python dev dependencies
    run: uv pip install --python ${TOBI_DEPS_DIR}/.venv -e '.[dev]'

# Tier-2 persistent build/artifact paths (stored in native volume, relayable to test sandboxes)
artifacts:
  - dist
  - build
  - .pytest_cache

# Optional default runtime environment variables (overridable at runtime/GUI without rebuilding Tier-3)
vars:
  VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/local/bin:/usr/bin:/bin

# Optional default secret key NAMES (never plaintext; runtime keys can be added/changed later in GUI)
secrets:
  build: [NPM_TOKEN]         # Allowed only during Tier-3 setup/build phase
  runtime: [OPENAI_API_KEY]  # Default runtime keys; dynamically overridable per session/GUI

# Optional default ports & companion services (ports can be added/removed live via port forwarding)
network:
  ports: [3000, 8000]

gc:
  keep_previous_bases: 1     # Automatically prune older Tier-3 images/snapshots after successful rebuild
```

### 3.1 Lockfile Hash & Automatic Tier-3 GC

1. `tobi-app-server` computes `env_hash = sha256(build_relevant_fields(.tobi/env.yaml) + lockfiles_contents)[:12]`. Only Tier-3 build inputs (`base`, `dockerfile`, `deps_dir`, `setup`, `secrets.build`, and `lockfiles`) affect `env_hash`; changing `network.ports`, `vars`, or `secrets.runtime` applies dynamically in the GUI/session without triggering a Tier-3 rebuild.
2. The Tier-3 image/snapshot tag is deterministic: `tobi-env/<workspace_slug>:<env_hash>` (labeled with `tobi.managed=true`, `tobi.workspace_id=<id>`, `tobi.env_hash=<hash>`).
3. When lockfiles change:
   - A new Tier-3 image/snapshot is built and verified;
   - Once healthy (and no active session references the old hash), older `tobi-env/<workspace_slug>:*` images beyond `keep_previous_bases` are pruned automatically.

---

## 4. Cross-Platform Local & Self-Hosted Runtime Strategy

All platforms consume the exact same OCI image format and Three-Tier Storage Model. The built-in `sandbox-oci` backend selects the best available local or remote engine automatically:

| Platform | Auto-Detection Priority | Key Engineering Details |
|---|---|---|
| **macOS** | 1. User explicit config (`engine` / `DOCKER_HOST`)<br>2. **Apple `container`** (`v1.0+`, macOS 26+ Apple Silicon, Apache-2.0)<br>3. `docker` / `podman` (OrbStack, Colima, Lima, Docker Desktop) | Apple `container` provides **VM-per-container** hardware isolation with sub-second boot and native OCI support without Docker Desktop. Older macOS / Intel Macs fall back cleanly to `Virtualization.framework`-backed Docker/Colima/OrbStack. |
| **Windows** | 1. User explicit config (`DOCKER_HOST=ssh://...`, `engine`, `wsl_distro`)<br>2. **Host `docker` / `podman` CLI** (Docker Desktop, Rancher Desktop, Podman Desktop)<br>3. **Native `docker` / `podman` inside a user WSL2 distro** | Docker Desktop runs in its own WSL2 distro (`docker-desktop`) and exposes the engine directly to the Windows host CLI—no extra `wsl -d` wrapper needed. When falling back to step 3 (`wsl -l -q`), Tobi **explicitly skips `docker-desktop` and `docker-desktop-data`**. In both cases, Tier-2 named volumes and Tier-3 images live on native WSL2 `ext4.vhdx` storage, avoiding slow `/mnt/c` 9P I/O. All subprocesses route through `tobi_harness.sandbox.subproc` with `CREATE_NO_WINDOW` (never `cmd.exe` / `powershell.exe`). |
| **Linux** | 1. User explicit config (`DOCKER_HOST=ssh://...`, `--runtime=runsc`)<br>2. Local `docker` / rootless `podman` | Zero virtualization overhead; native OverlayFS CoW. Optionally supports `--runtime=runsc` (gVisor) or `--runtime=kata` when installed on the host. |

### 4.1 Scaling to Internal Servers, Cloud & Enterprise Clusters

- **Internal Team Box (Zero SaaS)**: Set `DOCKER_HOST=ssh://user@internal-linux-box` on `sandbox-oci`—laptops stay cool while builds and parallel containers run on an internal Linux server.
- **Managed Cloud (InstaBox, E2B, etc.)**: `SandboxBackend` plugins map Tier-3 `env.build` to cloud snapshots (e.g., `instabox snapshot import` / `save`) and `sandbox.fork` to `create --snapshot` / `fork`.
- **Enterprise Self-Hosted (OpenSandbox)**: Large organizations that cannot send code outside their intranet can self-host Apache-2.0 **OpenSandbox** (supporting Docker, `kubernetes-sigs/agent-sandbox`, and pre-warmed Firecracker microVMs) behind a thin `sandbox-opensandbox` plugin implementing the exact same `SandboxBackend` contract.

---

## 5. Additive Scale API (`tobi-plugin-sdk` v1 & `tobi-app-server` RPC)

### 5.1 `SandboxCapabilities` Additions (Backward-Compatible Defaults)

```python
class SandboxCapabilities(SdkModel):
    # ... existing fields unchanged ...
    supports_env_build: bool = False       # Can build & GC Tier-3 base image/snapshot from .tobi/env.yaml
    supports_snapshots: bool = False       # Can save/list/restore/delete named snapshots
    supports_fork: bool = False            # Can clone/scale a running session or snapshot to N instances
    supports_artifact_relay: bool = False  # Can export/import Tier-2 artifacts via host or shared relay volume
    persistent_root: str = "/data"         # Provider-reported persistent root (resolved as ${TOBI_PERSISTENT_ROOT})
```

### 5.2 New `sandbox.*` JSON-RPC 2.0 Methods

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `sandbox.env.status` | `{ workspace_root, backend_id? }` | Parses `.tobi/env.yaml`, reports `trust_state`, current `env_hash`, whether the Tier-3 base image/snapshot exists or is stale, detected local OCI engine, and reclaimable old images. |
| `sandbox.env.trust` | `{ workspace_root, sha256 }` | Pins `.tobi/env.yaml` SHA-256 hash in SQLite (`env_trust`). |
| `sandbox.env.build` | `{ workspace_root, backend_id?, force?: bool = false, gc_old?: bool = true }` | Builds the Tier-3 base image/snapshot for `env_hash` (streaming progress events) and prunes superseded images when `gc_old=true`. |
| `sandbox.env.gc` | `{ workspace_root?, backend_id?, prune_orphans?: bool = true }` | Removes superseded Tier-3 bases and orphaned containers/volumes labeled with `tobi.managed=true`. |
| `sandbox.snapshot.list` | `{ backend_id, workspace_root? }` | Lists available Tier-3 bases and manual/stage snapshots. |
| `sandbox.snapshot.save` | `{ thread_id, name, include_tier2?: bool = true }` | Captures a reusable snapshot of the active sandbox session. |
| `sandbox.snapshot.delete` | `{ backend_id, snapshot_id }` | Deletes an unused snapshot. |
| `sandbox.fork` | `{ source_thread_id? \| snapshot_id?, count: int = 1, workspace_mode?: "worktree" \| "readonly" \| "git_clone", relay_artifacts?: bool = false }` | Scales out `count` isolated sandbox instances from a snapshot or active session, optionally attaching the shared Tier-2 Artifact Relay Volume. |
| `sandbox.artifact.export` | `{ thread_id, paths?: list[str], destination?: "host" \| "relay" }` | Copies Tier-2 build outputs from the sandbox native volume to the host workspace or into a named Relay Volume (`relay_id`). |
| `sandbox.artifact.import` | `{ thread_id, relay_id, paths?: list[str] }` | Copies Tier-2 build outputs from a Relay Volume into the target sandbox's native volume. |
| `sandbox.env.packages.list` | `{ workspace_root, backend_id? }` | Auto-detects active toolchains (`uv`/`pip`, `npm`/`pnpm`/`bun`, `cargo`, and system packages in `.tobi/env.yaml`) and lists installed/declared Tier-3 packages and versions. |
| `sandbox.env.packages.mutate` | `{ workspace_root, manager, action: "add" \| "remove" \| "upgrade", packages: list[str], dev?: bool = false, rebuild_base?: bool = true }` | Updates the project's native manifest/lockfile (or `.tobi/env.yaml` system packages) and optionally triggers Tier-3 base rebuild + old image GC. |

### 5.3 Error Codes (`-32031` .. `-32034`)

Continuing past Workflow error codes (`-32025 .. -32030` in [WORKFLOWS.md](WORKFLOWS.md)):

| Code | Name | Meaning |
|---|---|---|
| `-32031` | `SANDBOX_ENV_UNTRUSTED` | `.tobi/env.yaml` has not been trusted or its SHA-256 changed on disk. |
| `-32032` | `SANDBOX_ENV_BUILD_FAILED` | Tier-3 base image/snapshot build failed (logs attached in `data`). |
| `-32033` | `SANDBOX_CAPABILITY_UNSUPPORTED` | Target backend does not advertise the required capability (`supports_snapshots`, `supports_fork`, or `supports_artifact_relay`). |
| `-32034` | `SANDBOX_RUNTIME_UNAVAILABLE` | No usable local OCI runtime (`container`/`docker`/`podman`/WSL2) or remote daemon is reachable. |

---

## 6. `Tobi Desktop` Sandbox Page Upgrade (`InspectorSandboxTab`)

Building directly on the standalone **Sandbox** Inspector tab (`InspectorSandboxTab.tsx`, pure RPC):

1. **Environment & Tier-3 Base Card**:
   - Displays detected runtime badge (`Apple container` / `Docker (WSL2)` / `SSH Docker` / `InstaBox`), `.tobi/env.yaml` trust status, current `env_hash`, and freshness (`Up to date` vs. `Lockfile changed`).
   - One-click **Build / Rebuild Base** (with live log drawer) and **Prune Old Images (GC)**.
2. **Snapshots & Quick Scale Section**:
   - Lists Tier-3 base and saved snapshots; one-click **Save Snapshot**.
   - **Scale / Fork** control: pick instance count (`1..8`), choose mode (`Read-Only Test` / `Git Worktree`), optionally toggle **Relay Tier-2 Artifacts**, and inspect/destroy spawned instances live.
3. **Tier-3 Package Manager Panel**:
   - Unified visual package manager for the active sandbox environment (auto-detecting Python `uv`/`pip`, Node `npm`/`pnpm`/`bun`, Rust `cargo`, and `.tobi/env.yaml` system packages).
   - Add, upgrade, or remove packages directly from the GUI; automatically updates the native lockfile and triggers Tier-3 base rebuild + old-image GC via `sandbox.env.packages.*`.
4. **Tier-2 Artifacts Section**:
   - Shows configured Tier-2 artifact paths and volume size, with one-click **Copy to Host** (`sandbox.artifact.export`).
5. **Existing Live Metrics, Sync & Ports**:
   - Retains the 3s CPU/Memory sparklines, Disk bar, Suspend/Resume, multi-concurrency File Sync, and Port Forwarding.

---

## 7. Four-Phase Implementation Roadmap

1. **Phase 1 — Scale API & `.tobi/env.yaml` Core**:
   - Implement `.tobi/env.yaml` parser, lockfile hash calculator, and SQLite SHA-256 `env_trust`.
   - Extend `tobi-plugin-sdk` (`SandboxCapabilities`, `SandboxBackend`, `SandboxSession`) and `tobi-harness` `sandbox.*` RPCs (`env.*`, `snapshot.*`, `fork`, `artifact.*`) with full backward compatibility and unit tests.
2. **Phase 2 — Cross-Platform `sandbox-oci` Control Layer**:
   - Implement macOS (`apple/container` → `docker`), Windows (host `docker`/`podman` → user WSL2 distro skipping `docker-desktop*`), Linux (`docker`/`podman` + optional `runsc` + `DOCKER_HOST=ssh://...`).
   - Implement Three-Tier Storage (Tier-1 bind/worktree, Tier-2 native volume + Relay Volume, Tier-3 out-of-tree deps image build + automatic GC) and orphan reaper.
3. **Phase 3 — `InspectorSandboxTab` GUI Upgrade**:
   - Wire Environment Base card, Snapshots & Fork/Scale controls, and Tier-2 Artifact export into `Tobi Desktop` (`en`/`zh` i18n parity, pure RPC).
4. **Phase 4 — Cloud & Enterprise Alignment**:
   - Wire InstaBox plugin to `env.build`, `snapshot.*`, and `fork`; optionally add `sandbox-opensandbox` for enterprise self-hosted clusters.
   - Only after Phases 1–4 are battle-tested: build [Tobi Workflows](WORKFLOWS.md) cleanly on top.
