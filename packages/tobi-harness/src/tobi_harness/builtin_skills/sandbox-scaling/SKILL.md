---
name: sandbox-scaling
description: Author `.tobi/env.yaml` persistent sandbox environments (Three-Tier Storage) and decide when/how to snapshot, fork/scale isolated sandboxes, relay Tier-2 build artifacts, and clean up temporary instances using `sandbox_manage`.
---

# Sandbox Environment Authoring & Scaling Playbook

## Part 1: Authoring `.tobi/env.yaml` for a Project

When the user asks to configure, initialize, or fix a project's sandbox environment, inspect the repository first (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `Dockerfile`, `.devcontainer/devcontainer.json`, lockfiles, `.env.example`) and write `<workspace_root>/.tobi/env.yaml` following Tobi's **Three-Tier Storage Model**:

1. **Tier 1 (Source)**: Mounted at `/workspace` (single host copy or worktree). Never bake source code into the image.
2. **Tier 2 (Build Artifacts)**: Put heavy build outputs (`dist`, `build`, `target`, `.next`, `.pytest_cache`) under `artifacts:` so they live in native Linux volumes and can be relayed to test sandboxes.
3. **Tier 3 (System & Dependencies)**: **Always install dependencies out-of-tree under `${TOBI_DEPS_DIR}`** (defaults to `${TOBI_PERSISTENT_ROOT}/tobi-deps`, typically `/data/tobi-deps`) so Tier-1 host bind mounts never shadow image-baked dependencies or pollute the host workspace.

### Canonical `.tobi/env.yaml` Template

```yaml
id: my-project-dev
# Standard OCI image OR relative path via `dockerfile: ./Dockerfile`
base: python:3.12-slim

# Out-of-tree Tier-3 dependency root (portable across local OCI & cloud sandboxes)
deps_dir: ${TOBI_PERSISTENT_ROOT}/tobi-deps
lockfiles:
  - pyproject.toml
  - uv.lock
setup:
  - name: Create isolated virtualenv
    run: uv venv ${TOBI_DEPS_DIR}/.venv
  - name: Install dependencies
    run: uv pip install --python ${TOBI_DEPS_DIR}/.venv -e '.[dev]'

# Tier-2 persistent build/artifact directories (native volume + relayable)
artifacts:
  - dist
  - build
  - .pytest_cache

# Optional default runtime env vars (editable later in GUI without rebuilding Tier-3)
vars:
  VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/local/bin:/usr/bin:/bin

# Secret key NAMES only — NEVER write plaintext secret values!
secrets:
  build: []      # Used only during Tier-3 setup
  runtime: []    # Default runtime secret keys; overridable in GUI

network:
  ports: [3000, 8000]

gc:
  keep_previous_bases: 1
```

### Toolchain Recipes (Out-of-Tree Tier-3)
- **Python (`uv` / `pip`)**: `deps_dir: ${TOBI_PERSISTENT_ROOT}/tobi-deps`, create venv at `${TOBI_DEPS_DIR}/.venv`, set `VIRTUAL_ENV` and prepend `${TOBI_DEPS_DIR}/.venv/bin` to `PATH`.
- **Node.js (`npm` / `pnpm` / `bun`)**: install into `${TOBI_DEPS_DIR}/node_modules` (e.g., `npm ci --prefix ${TOBI_DEPS_DIR}` or `pnpm --store-dir ${TOBI_DEPS_DIR}/.pnpm-store`) and set `NODE_PATH: ${TOBI_DEPS_DIR}/node_modules` + prepend `${TOBI_DEPS_DIR}/node_modules/.bin` to `PATH`.
- **Rust (`cargo`)**: set `CARGO_HOME: ${TOBI_DEPS_DIR}/cargo`, `CARGO_TARGET_DIR: ${TOBI_PERSISTENT_ROOT}/tobi-artifacts/target`, and add `target` to `artifacts:`.
- **Existing `Dockerfile`**: set `dockerfile: ./Dockerfile` instead of `base:` when the repo already maintains a custom image.

### Mandatory Post-Authoring Handoff
- After writing `.tobi/env.yaml`, remind the user to open the **Sandbox** tab in Tobi Desktop (or run `sandbox.env.trust` + `sandbox.env.build`) to **explicitly trust the SHA-256 hash** and build the Tier-3 base image. Never attempt to bypass trust pinning or put plaintext secrets in `.tobi/env.yaml`.

---

## Part 2: Scaling & Snapshots with `sandbox_manage`

Use `sandbox_manage` deliberately—never spin up extra sandboxes for trivial single-file edits, and always clean up temporary forks when done.

### When NOT to Scale
- Small single-line fixes, reading code, or linear single-agent debugging -> stay in the current sandbox.
- Never attempt to switch the current thread's bound sandbox backend mid-thread (forbidden by invariant).

### When to Use `sandbox_manage`
1. **Before Risky Changes (Snapshots)**:
   - Before major dependency upgrades, schema migrations, or broad refactors, call `sandbox_manage(action="snapshot_save", name="pre-refactor")`.
2. **Parallel Write Subagents (`worktree` Fork)**:
   - When delegating 2–4 concurrent editing subagents that might touch overlapping build/test environments or ports, call `sandbox_manage(action="fork", count=N, workspace_mode="worktree")`.
3. **Parallel Read-Only Verification with Build Relay**:
   - After building artifacts once, call `sandbox_manage(action="artifact_export", destination="relay")` followed by `sandbox_manage(action="fork", count=N, workspace_mode="readonly", relay_artifacts=true)` so test/QA runners skip redundant compilation.
4. **A/B Implementation Comparison**:
   - Fork 2 isolated instances (`workspace_mode="worktree"`), benchmark both approaches independently, merge the winner, and destroy the other.

### Mandatory Cleanup
- Always call `sandbox_manage(action="destroy_fork", instance_id=...)` once temporary forked instances finish so host/cloud resources are reclaimed promptly.
- Keep `count` conservative (`<= 4`). If `sandbox_manage(action="status")` shows the backend lacks `supports_fork` or `supports_snapshots`, fall back cleanly to standard single-sandbox or Git worktree workflows.
