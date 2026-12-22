# Tobi Plugin, Sandbox, UI & Marketplace Specification

> **Language:** English · [简体中文](zh-CN/PLUGINS.md)

This document specifies Tobi's unified extension architecture across **Backend Plugins**, **Sandbox Plugins** (local OS, local containers, and remote/cloud execution environments), **Frontend UI Plugins** (pure-Python Declarative UI and sandboxed `iframe` WebViews), and the **Federated Git-Hosted Plugin Marketplace**.

Related documents:
- [plugins/index.md](plugins/index.md) · [plugins/reference.md](plugins/reference.md) — Multi-page Plugin Developer Guide & API Reference
- [zh-CN/plugins/index.md](zh-CN/plugins/index.md) — 插件开发文档（简体中文多页面指南）
- [../skills/tobi-plugin-dev/SKILL.md](../skills/tobi-plugin-dev/SKILL.md) — Agent Skill for AI coding assistants building Tobi plugins
- [../ARCHITECTURE.md](../ARCHITECTURE.md) — System topology, `tobi-core` service seams, `CompactContextEngine`, and security model
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 wire schemas (`Thread`/`Turn`/`Item`, workspace RPCs, and plugin/marketplace methods)
- [COMMANDS.md](COMMANDS.md) — Universal Command Registry, CLI flags, and Claude Code-compatible slash commands
- [../README.md](../README.md) — Project overview and quick start
- [../AGENTS.md](../AGENTS.md) — Hard invariants and contributor rules
- [../LICENSE](../LICENSE) / [../NOTICE](../NOTICE) — Apache-2.0 license and third-party notices

---

## 1. Design Goals, Backward-Compatibility Contract & Invariants

Tobi's extension ecosystem is built around one overarching requirement: **upgrading Tobi MUST minimize breakage for community plugins**. Rather than coupling plugins to `tobi-harness` internals or creating a fragile virtual environment per plugin, Tobi enforces a strict separation between the microkernel and the plugin runtime.

### 1.1 Four Defenses for Community Plugin Stability

1. **Process & Dependency Boundary (`tobi-plugin-host`)**:
   Tobi maintains **two Python environments total**—never one venv per plugin:
   - **Core Runtime Environment**: Services `tobi-app-server` and the Python microkernel (`tobi-core`, `tobi-harness`, `tobi-cli`). Tobi can upgrade its own internal dependencies freely.
   - **Single Shared Plugin Environment (`~/.tobi/plugin-env/`)**: Services third-party Stable Tier plugins inside an isolated `tobi-plugin-host` worker subprocess. Core upgrades do not disturb community plugin dependencies, and plugin dependencies (e.g., cloud SDKs, `boto3`, `docker`) cannot pollute `tobi-app-server`.
2. **Thin Versioned SDK (`tobi-plugin-sdk`)**:
   Community plugins import **only** `tobi_plugin_sdk` (stdlib + `pydantic` v2) and never import `tobi_harness.*` internals. Physical process isolation prevents Hyrum's Law coupling to internal `ServerKernel` or `ThreadState` classes.
3. **Versioned Additive-Only Wire Protocol (`plugin_api = "1"`)**:
   `tobi-app-server` and `tobi-plugin-host` communicate over a versioned JSON-RPC 2.0 contract (`plugin_api = "1"`). Within a major `plugin_api` version:
   - New request/response fields and methods are **strictly additive** (existing field semantics never change).
   - Both sides parse payloads with unknown-field tolerance (`extra="ignore"`).
   - Handshake capability negotiation enables graceful degradation when an older plugin omits newer optional methods (e.g., `grep`, `glob`, or native checkpoints).
   - Any deprecated v1 field emits structured deprecation warnings across multiple minor releases before removal in a future `plugin_api = "2"`.
4. **CI Golden Plugin Conformance Suite**:
   Frozen v1 reference plugins (covering Backend tools/commands, Sandbox session proxying, Declarative UI, and `iframe` WebViews) live in-repo and are executed in CI against every Tobi PR and release without modifying the frozen plugin source. Breaking v1 compatibility blocks merge.

### 1.2 Two Explicit Runtime Tiers

| Tier | `tier` value | Runtime Location | Allowed Capabilities | Compatibility Contract |
|---|---|---|---|---|
| **Stable Tier** *(Default, ~95% of plugins)* | `"stable"` | Isolated `tobi-plugin-host` subprocess (shared `~/.tobi/plugin-env/`) | Backend tools, slash commands, `ext.*` RPCs, Sandbox backends (OS / container / remote cloud), Frontend UI (Declarative & WebView), Skills | **Strong cross-version backward compatibility** under `plugin_api = "1"` via `tobi-plugin-sdk`. |
| **Kernel Tier** *(Opt-in, ~5% of plugins)* | `"kernel"` | In-process inside `tobi-app-server` via `PluginScope` (`async def apply(ctx)`) | Deep `tobi-core` seams (`ContextEngine`, `GoalSignalProvider`, `CostModel`, `ModelCapabilityProfile`, `ProviderTransport`, synchronous `llm/*` hooks) | Pinned to explicit `tobi-core` version ranges (`[plugin].tobi_core_requires`); requires elevated user trust approval. |

### 1.3 Alignment with Tobi Hard Invariants

| Tobi Invariant | Enforcement in Plugin, Sandbox, UI & Marketplace Design |
|---|---|
| **KV-Prefix Stability & Frozen Toolset** | Installing, enabling, disabling, or reloading plugins (`plugin.reload` / `/reload`) never mutates an active `Thread`'s frozen tool schema or static prefix (zero KV penalty); changes apply only to newly created threads, after `/clear`, or via `/reload --apply` (`thread.reload`, which forks a continuation thread preserving history and compacted context state). |
| **No Mid-Task Sandbox Switching** | `SandboxBackend` selection and `SandboxSession` binding occur once at `thread.create` and remain immutable for the thread's lifetime (`-32006 SANDBOX_SWITCH_FORBIDDEN`). |
| **Pure-RPC Desktop & Remote Parity** | `apps/desktop` never accesses local `~/.tobi/plugins/`, `~/.tobi/marketplaces/`, or remote sandboxes via Node `fs`. All marketplace, plugin config, UI, and proxied `fs.*`/`git.*` calls flow through `tobi-app-server`, giving Desktop, CLI, and Remote-Control identical behavior. |
| **Zero Node/Electron for Python** | All plugins are authored in Python (`>= 3.11`). Declarative UI requires zero JavaScript; optional WebView plugins ship pre-built static `ui_dist/` bundles so neither users nor Python contributors need Node/Electron. |
| **Windows First-Class Safety** | `tobi-plugin-host` and local subprocesses spawn via `tobi_harness.sandbox.subproc` (`stdin=DEVNULL`, `CREATE_NO_WINDOW`, Windows Job Objects / `psutil` tree cleanup) and never invoke blacklisted `powershell.exe` (5.1) or `cmd.exe`. |
| **Apache-2.0 Compliance** | Core, `tobi-plugin-sdk`, and official marketplace metadata maintain Apache-2.0 compatibility; every plugin manifest declares its `license` explicitly. |

---

## 2. Unified Plugin Package & Manifest (`tobi-plugin.toml`)

Users, CLI subcommands, and the Marketplace manage a single artifact type: a **Tobi Plugin** identified by a `tobi-plugin.toml` manifest at the package root. A single plugin package is authored in **Python (`>= 3.11`)** and may compose one or more orthogonal capability slices (`backend`, `sandbox`, `frontend`, `skills`).

### 2.1 Canonical `tobi-plugin.toml` Example

```toml
[plugin]
id = "acme/cloud-devbox"
name = "Acme Cloud DevBox"
version = "1.2.0"
description = "Ephemeral cloud microVM sandbox with live port inspector and devbox tools."
icon = "assets/logo.svg"          # Relative SVG/PNG path, HTTPS URL, data URI, or Material icon name
license = "Apache-2.0"
homepage = "https://github.com/acme/tobi-cloud-devbox"
repository = "https://github.com/acme/tobi-cloud-devbox"
tier = "stable"                  # "stable" (default) | "kernel"
plugin_api = "1"                 # Wire protocol version for Stable Tier
min_tobi_version = "0.2.0"
python_requires = ">=3.11"
dependencies = [
  "tobi-plugin-sdk>=1.0,<2.0",
  "httpx>=0.27,<1.0",
]

[capabilities.backend]
entry = "acme_devbox.plugin:app"
tools = ["devbox_ports", "devbox_snapshot"]
commands = ["devbox"]
rpc_namespace = "ext.acme.cloud-devbox"

[capabilities.sandbox]
entry = "acme_devbox.sandbox:CloudDevboxBackend"
backend_id = "acme-cloud-devbox"
kind = "remote_cloud"            # "local_os" | "local_container" | "remote_cloud"
fs_mode = "proxied"              # "host_shared" | "proxied"
supported_policies = ["read-only", "workspace-write", "danger-full-access"]
supports_network_isolation = true
supports_ro_git = true
supports_native_checkpoint = true
supports_suspend_resume = true
supports_port_forward = true
supports_file_sync = true
supports_pty = true
supports_targets = true

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "devbox-status"
slot = "inspector.tabs"          # Canonical dotted path or short alias (see §6.1)
slot_mode = "list"               # "list" | "keyed" | "single" | "chain"
# slot_key = "devbox_ports"      # Required when slot_mode = "keyed" (e.g. conversation.tool_call)
order = 100
title = "DevBox"
icon = "cloud"
default_pinned = false
settings_group = "plugins"       # "plugins" | "appearance" | "sandbox" (for settings.section)

[[capabilities.frontend.webview_slots]]
id = "devbox-topology"
slot = "inspector_tab"
title = "Topology"
assets_dir = "acme_devbox/ui_dist"
entry_html = "index.html"

[[capabilities.themes]]
id = "devbox-night"
name = "DevBox Night"
appearance = "dark"              # "light" | "dark"
file = "themes/devbox-night.json"
description = "Optional pure-data Design Token theme bundled with the plugin."

[[capabilities.mentions]]
prefix = "devbox"
title = "DevBox Instances"
description = "Search running microVMs via @devbox:<query>."
icon = "cloud"

[capabilities.skills]
paths = ["skills/cloud-debugging/SKILL.md"]

[[capabilities.providers]]
entry = "acme_provider.plugin:AcmeOAuthProvider"
provider_id = "acme-sub"
label = "Acme Subscription"
mode = "native_adapter"                     # "native_adapter" | "custom_transport" | "agent_bridge" (Phase 2)
protocol = "openai_responses"
billing_mode = "subscription"               # "subscription" | "pay_as_you_go" | "self_hosted"
profile = "frontier-cloud"
auth_modes = ["oauth_pkce", "device_code"]
default_model = "gpt-5.4"
default_api_base = "https://api.acme.example/v1"
requires_api_key = false

[permissions]
fs_read = false
fs_write = false
network_hosts = ["api.devbox.acme.example"]
spawn_subprocesses = false
sandbox_exec = true
rpc_read_thread = true
rpc_write_thread = false
kernel_in_process = false
theme_override = false
provider_register = true

[settings.region]
type = "string"
title = "Default Region"
default = "us-east-1"
enum = ["us-east-1", "eu-central-1", "ap-northeast-1"]

[settings.auto_suspend_minutes]
type = "integer"
title = "Idle Auto-Suspend (minutes)"
default = 15
minimum = 1
maximum = 240

[secrets.ACME_API_KEY]
title = "Acme DevBox API Key"
description = "Used to provision and manage remote microVM sandboxes."
required = true
env_hint = "ACME_DEVBOX_API_KEY"
```

### 2.2 Manifest Section Reference

| Section / Field | Required | Semantics |
|---|---|---|
| `[plugin].id` | Yes | Globally unique `<publisher>/<name>` identifier (lowercase `[a-z0-9-]+/[a-z0-9-]+`). |
| `[plugin].version` | Yes | SemVer string (`MAJOR.MINOR.PATCH`). |
| `[plugin].icon` | No | Optional plugin logo: package-relative image path (`.svg`/`.png`/`.webp`/`.jpg`/`.gif`/`.ico`, max 256 KiB), `https://` URL, safe `data:image/...;base64,...` URI, or Material icon name. |
| `[plugin].tier` | No | `"stable"` (default, runs in `tobi-plugin-host`) or `"kernel"` (in-process `PluginScope`). |
| `[plugin].plugin_api` | Yes (stable) | Target Plugin Wire Protocol major version (`"1"`). |
| `[plugin].dependencies` | No | PEP 508 dependency list resolved into `~/.tobi/plugin-env/` (pure-Python zero-dep plugins omit or only list `tobi-plugin-sdk`). |
| `[capabilities.backend]` | No | Registers Python tools, server slash commands, and namespaced RPCs (`ext.<publisher>.<name>.*`). |
| `[capabilities.sandbox]` | No | Registers a `SandboxBackend` (`local_os`, `local_container`, or `remote_cloud`) with explicit `fs_mode` and security capability flags. |
| `[capabilities.frontend]` | No | Declares pure-Python `declarative_views`, pre-built `webview_slots` (`ui_dist/`), and/or pluggable `tui_frontends` (`python` or `native`), including `default_pinned` (`side_panel`) and `settings_group` (`settings_section`). |
| `[capabilities.themes]` | No | Array of pure-data `[[capabilities.themes]]` token bundles (`id`, `name`, `appearance`, `file`, `description`); runs with zero Python host overhead. |
| `[[capabilities.mentions]]` | No | Array of `[[capabilities.mentions]]` `@prefix:` providers (`prefix`, `title`, `description`, `icon`) wired to `@app.mention_provider`. |
| `[[capabilities.providers]]` | No | Array of custom LLM providers and/or wire-format adapters (`entry`, `provider_id`, `label`, `mode`: `"native_adapter"` \| `"custom_transport"` \| `"agent_bridge"`, `protocol`, `protocol_id`, `protocol_label`, `register_wire_format`, `billing_mode`, `profile`, `auth_modes`, `default_model`, `default_api_base`, `requires_api_key`, `supports_model_discovery`). Rejects collisions with built-in presets/protocols. |
| `[capabilities.skills]` | No | Relative paths to bundled `SKILL.md` instruction files. |
| `[permissions]` | Yes | Explicit capability request surface reviewed by the user prior to installation or upgrade expansion (includes `theme_override` for live token overrides and `provider_register` for declaring `[[capabilities.providers]]`). |
| `[settings.*]` | No | JSON-Schema-like typed configuration fields stored in Tobi config and rendered automatically by Desktop/CLI. |
| `[secrets.*]` | No | Named secret declarations; values are never stored in `config.toml` or plain plugin directories. |

### 2.3 Centralized Allowlisted Secrets & Environment Scrubbing

Plugins—especially cloud Sandbox drivers and external API integrations—must never read arbitrary host environment variables (which may contain LLM API keys, SSH agent pointers, or unrelated cloud credentials).

1. **Managed Secret Storage**: `tobi-app-server` stores plugin secrets in `0600` credential storage (`~/.tobi/credentials.json` or platform keychain) keyed by `(plugin_id, secret_key)`.
2. **Allowlist Injection**: When initializing a plugin inside `tobi-plugin-host`, `tobi-app-server` passes **only** the `secrets` keys declared in that plugin's `[secrets]` manifest and explicitly configured by the user.
3. **Host Environment Scrubbing**: `tobi-plugin-host` strips sensitive global host environment variables (e.g., `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `AWS_*`, `GITHUB_TOKEN`, unless explicitly allowlisted for that specific plugin) before executing plugin code.

---

## 3. Runtime Topology, `tobi-plugin-host` & Single Shared Plugin Environment

```mermaid
flowchart LR
    subgraph Clients["Pure RPC Clients"]
        Desktop["apps/desktop\nTobi Desktop"]
        CLI["packages/tobi-cli\n`tobi` CLI"]
        Remote["Remote-Control Web"]
    end

    subgraph Core["tobi-app-server (Core Python Env)"]
        Router["JSON-RPC 2.0 Router\n+ /plugin-ui Static Host"]
        Kernel["ServerKernel\n(Thread, Frozen ToolRegistry, ArchiveStore)"]
        KernelPlugins["Kernel Tier PluginScope\n(ContextEngine, CostModel, llm/* hooks)"]
        HostMgr["PluginHost Supervisor\n(subproc + Job Object / Process Group)"]
    end

    subgraph PluginHost["tobi-plugin-host (Shared Env: ~/.tobi/plugin-env/)"]
        SDK["tobi-plugin-sdk (v1)"]
        Backend["Stable Backend Plugins\n(Tools, Commands, ext.* RPCs)"]
        Sandbox["Sandbox Plugins\n(OS / Container / Remote Cloud)"]
        DeclUI["Declarative UI Handlers\n(Pure Python Views)"]
        WebAssets["Pre-built ui_dist/ Bundles"]
    end

    Desktop --> Router
    CLI --> Router
    Remote --> Router
    Router --> Kernel
    Kernel --> KernelPlugins
    Kernel --> HostMgr
    HostMgr <-->|"Plugin Wire Protocol v1\n(JSON-RPC 2.0 over stdio/pipe)"| SDK
    SDK --> Backend
    SDK --> Sandbox
    SDK --> DeclUI
    Router -. "Short-lived plugin token\nCSP + sandbox=allow-scripts" .- WebAssets
```

### 3.1 On-Disk Directory Layout

```text
~/.tobi/
├── config.toml                       # Configured marketplace sources + non-secret plugin settings
├── credentials.json                  # 0600 secret storage (per-plugin allowlisted secrets)
├── plugin-env/                       # Single shared Python environment for Stable Tier plugins
├── marketplaces/
│   └── <alias>/                      # Shallow Git clones of federated marketplace index repos
│       └── index.json
└── plugins/
    ├── installed/
    │   └── <publisher>/<name>/<version>/
    │       ├── tobi-plugin.toml
    │       └── ...                   # Plugin Python package + optional ui_dist/ + skills/
    └── registry.json                 # Installed versions, commit/SHA-256 provenance, enabled flags
```

### 3.2 Single Shared Plugin Environment Management

- **Zero-Dependency Fast Path**: Plugins whose `dependencies` contain only `tobi-plugin-sdk` load directly onto `tobi-plugin-host`'s `sys.path` with zero package-manager overhead.
- **Dry-Run Conflict Guard**: When installing or upgrading a plugin with third-party PEP 508 `dependencies`, `tobi-app-server` resolves against `~/.tobi/plugin-env/` using `uv pip install --dry-run` (falling back to `pip install --dry-run`) constrained by all currently enabled plugins' declared requirements and `tobi-plugin-sdk`'s pinned major range.
- **Atomic Rejection on Conflict**: If any dependency conflict is detected, installation aborts cleanly with `-32011 PLUGIN_DEPENDENCY_CONFLICT` and reports the conflicting packages/plugins without modifying `~/.tobi/plugin-env/` or breaking existing plugins.
- **Core Isolation**: `tobi-plugin-sdk` is the **only** Tobi package installed inside `~/.tobi/plugin-env/`; `tobi-core` and `tobi-harness` remain strictly in the Core Runtime Environment.

### 3.3 `tobi-plugin-host` Process Lifecycle & Clean Hot Reload

1. **Cross-Platform Spawning**: `tobi-app-server` launches `tobi-plugin-host` via `tobi_harness.sandbox.subproc` (`stdin=PIPE`, `stdout=PIPE`, `stderr` forwarded to structured logs, `CREATE_NO_WINDOW` on Windows) under a Windows Job Object / POSIX process group.
2. **Handshake & Health**: Startup executes `host.initialize` (reporting `plugin_api` version, core capabilities, and active plugin list) followed by periodic `host.ping` health checks.
3. **Crash Isolation & Recovery**: If a Stable Tier plugin triggers a blocking native crash or `sys.exit()`, `tobi-app-server` stays online, marks affected pending plugin calls failed, preserves all user `Thread`s, and restarts `tobi-plugin-host` with bounded exponential backoff (re-binding active `SandboxSession`s via `sandbox.session.resume` / `status` where supported).
4. **Clean Hot Reload (`plugin.reload` / `/reload` & `thread.reload`)**: Instead of fragile `importlib.reload()` over mutated module globals, reloading Stable Tier plugins drains in-flight calls, terminates the old `tobi-plugin-host` process tree cleanly, and starts a fresh `tobi-plugin-host`—guaranteeing clean memory and fresh module state while still honoring **Frozen Toolset per Thread** (existing threads keep their frozen tool definitions with zero KV-cache penalty). When users want newly installed tools or updated `AGENTS.md` applied mid-conversation, `/reload --apply` (`thread.reload`) forks a continuation thread carrying over history, compacted context state, and the active `SandboxSession` (with `kv_penalty_free = true` when provider KV TTL has expired).

---

## 4. `tobi-plugin-sdk` & Plugin Wire Protocol v1

### 4.1 `packages/tobi-plugin-sdk` Authoring Surface

`tobi-plugin-sdk` is a lightweight pure-Python package (`>= 3.11`, minimal dependencies: stdlib + `pydantic` v2) exposing declarative registration decorators and typed DTO contracts:

- `PluginApp`: Top-level container instantiated by a plugin module (e.g., `app = PluginApp()`).
- `@app.tool(name, description, input_schema)`: Registers an async tool handler accepting validated arguments and returning `ToolResult`.
- `@app.command(name, description, args_schema=None, aliases=())`: Registers a slash command surfaced automatically via `command.list` / `command.execute` across CLI, Desktop, Remote-Control, and ACP.
- `@app.rpc(method)`: Registers a handler under `ext.<publisher>.<name>.<method>` for frontend/plugin RPC calls.
- `@app.sandbox_backend(backend_id)`: Registers a `SandboxBackend` implementation producing `SandboxSession` instances.
- `@app.view(view_id, slot)`: Registers a Declarative UI view handler (`render(ctx) -> PluginUiTree`, `on_action(ctx, action) -> PluginUiTree | None`).
- `@app.mention_provider(prefix, *, title="", description="", icon="alternate_email")`: Registers a `@prefix:` search/resolve provider (`search(ctx, query) -> list[MentionItem]`, `resolve(ctx, item_id) -> MentionContent`).
- `ProviderPlugin` *(from `tobi_plugin_sdk.provider`)*: Base class for Model Provider & Wire Format plugins (`auth_start`, `auth_complete`, `auth_poll`, `auth_refresh`, `auth_revoke`, `auth_status`, `resolve_request` [metadata-only, never receives `messages`], `list_models`, and `stream_complete` with `emit_text_delta` / `emit_reasoning_delta` for Tier B `custom_transport`).
- `HostClient` *(passed via context)*: Narrow, capability-gated async client allowing plugins to read their own `settings`/`secrets`, emit logs/progress chunks, push UI updates (`notify_ui_updated`), or request host-approved thread metadata (`rpc_read_thread` permission required)—**never** raw `ServerKernel` or `ThreadState` memory references.

### 4.2 Plugin Wire Protocol v1 (`tobi-app-server` <-> `tobi-plugin-host`)

All messages use JSON-RPC 2.0 over newline-delimited JSON (`stdio`/pipes). Every request/response model uses Pydantic `ConfigDict(extra="ignore")` so additive fields never break older or newer peers.

| Category | Method | Direction | Purpose |
|---|---|---|---|
| **Host Lifecycle** | `host.initialize` | Server -> Host | Negotiate `plugin_api` (`"1"`), server version, and feature flags. |
| | `host.ping` | Server -> Host | Liveness check and memory/worker diagnostics. |
| | `host.load_plugin` | Server -> Host | Load a plugin package with validated `settings`, allowlisted `secrets`, and granted `permissions`. |
| | `host.unload_plugin` | Server -> Host | Run plugin cleanup hooks and remove plugin handlers. |
| | `host.shutdown` | Server -> Host | Graceful drain and process exit. |
| **Backend** | `tool.invoke` | Server -> Host | Execute a registered plugin tool (`thread_id`, `turn_id`, `call_id`, `args`). |
| | `command.invoke` | Server -> Host | Execute a registered plugin slash command. |
| | `rpc.invoke` | Server -> Host | Dispatch an `ext.<publisher>.<name>.*` RPC call. |
| | `mention.search` / `mention.resolve` | Server -> Host | Query and resolve `@prefix:` items from a `@app.mention_provider` plugin. |
| **Provider** | `plugin.provider.auth_start` / `complete` / `poll` / `refresh` / `revoke` / `status` | Server -> Host | Orchestrate PKCE / Device Code / API-key login, single-flight token refresh, revocation, and auth status checks. |
| | `plugin.provider.resolve_request` | Server -> Host | Tier A (`native_adapter`) metadata-only request resolution (`protocol`, `api_base`, `headers`, `extra_body`, `protocol_options`; **no `messages`**) reusing Core native transports and preserving prompt KV caches. |
| | `plugin.provider.list_models` | Server -> Host | Discover supported models and capabilities for a plugin provider or registered `protocol_id`. |
| | `plugin.provider.get_quota` | Server -> Host | Query subscription / rate-limit usage windows (`ProviderQuotaResult`), receiving cached credentials and latest captured HTTP response headers. |
| | `plugin.provider.stream_complete` | Server -> Host | Tier B (`custom_transport`) custom wire-format execution, streaming `provider_llm` deltas via `stream.chunk`. |
| **Sandbox** | `sandbox.backend.targets` | Server -> Host | Optional target discovery (`SandboxBackend.list_targets`) returning selectable `SandboxTarget[]` instances/profiles and their `sandbox_config` payloads for UI pickers. |
| | `sandbox.session.create` | Server -> Host | Instantiate & start a `SandboxSession` bound to a new `Thread`. |
| | `sandbox.session.status` / `suspend` / `resume` / `destroy` | Server -> Host | Manage remote/container/local session lifecycle. |
| | `sandbox.exec.start` / `sandbox.exec.cancel` | Server -> Host | Execute commands inside the sandbox with streaming output and tree cancellation. |
| | `sandbox.fs.list` / `stat` / `read` / `write` / `delete` | Server -> Host | Base filesystem proxy operations (`fs_mode = "proxied"`). |
| | `sandbox.fs.apply_patch` / `grep` / `glob` | Server -> Host | High-level single-RTT batch workspace operations inside the sandbox. |
| | `sandbox.git.status` / `git.diff` | Server -> Host | Workspace VCS inspection inside the sandbox. |
| | `sandbox.checkpoint.create` / `checkpoint.restore` | Server -> Host | Pre-turn checkpoint capture and deterministic `turn.rollback` restore. |
| | `sandbox.port.forward` / `port.unforward` / `port.list` | Server -> Host | Map sandbox ports cleanly to loopback `127.0.0.1:<local_port>` (or managed HTTPS preview URLs) and tear down tunnels on `destroy`. |
| | `sandbox.sync.start` / `sync.stop` / `sync.now` / `sync.status` | Server -> Host | Optional native file-sync hooks (when omitted on `proxied` sessions, Tobi Core supplies `WorkspaceFileSyncEngine`). |
| | `sandbox.pty.open` / `pty.write` / `pty.resize` / `pty.close` | Server -> Host | Optional interactive PTY forwarding (`PtyOpenRequest` -> `PtyInfo`) so the built-in terminal attaches directly to the sandbox shell. |
| | `sandbox.env.build` / `sandbox.env.gc` | Server -> Host | Optional Scale API tier-3 environment build (with correlated `stream.chunk` progress) and conservative GC. |
| | `sandbox.snapshot.list` / `snapshot.save` / `snapshot.delete` | Server -> Host | Optional snapshot listing, save (session override preferred when present), and deletion. |
| | `sandbox.fork` | Server -> Host | Optional isolated instance/session fork from a source thread/session or snapshot. |
| | `sandbox.artifact.export` / `artifact.import` | Server -> Host | Optional tier-2 artifact export to host or relay and import from a relay volume. |
| | `sandbox.packages.list` / `sandbox.packages.mutate` | Server -> Host | Optional package discovery and native toolchain mutation (public app-server names: `sandbox.env.packages.list` / `sandbox.env.packages.mutate`). |
| **Frontend UI** | `ui.render` | Server -> Host | Render initial/refreshed `PluginUiTree` for a Declarative UI slot. |
| | `ui.action` | Server -> Host | Dispatch user button/form/tab interaction and receive updated UI tree/effects. |
| **Reverse Streams** | `stream.chunk` | Host -> Server | Stream `stdout`/`stderr`/progress chunks for active `exec` or `tool.invoke`, plus `stream_kind = "provider_llm"` (`text` / `reasoning` deltas) for Tier B `custom_transport`. |
| | `stream.chunk` (`stream = "progress"`) | Host -> Server | For `sandbox.env.build`, carries `{ plugin_id, backend_id, env_hash, request_id, chunk }` so the supervisor can forward build log lines to the active `on_log` listener. |
| | `ui.updated` | Host -> Server | Push reactive `PluginUiTree` updates to attached clients. |
| | `sandbox.sync.updated` | Host -> Server | Push reactive `FileSyncStatus` updates during background file synchronization. |
| | `sandbox.pty.output` / `sandbox.pty.exit` | Host -> Server | Push live interactive PTY terminal output and process exit codes (`HostClient.notify_sandbox_pty_output` / `notify_sandbox_pty_exit`). |
| | `log.emit` | Host -> Server | Structured plugin diagnostics routed to `tobi-app-server` logs. |
| | `host.thread.read` | Host -> Server | Permission-gated read of thread metadata (requires `rpc_read_thread = true`). |

---

## 5. Sandbox Plugin Specification (Local OS, Containers & Remote/Cloud)

Because Tobi supports **remote and cloud containers from day one** alongside native OS sandboxes (`sandbox-exec`, `bwrap`, Windows Write-Restricted Token) and local Docker/Podman containers, the legacy shell-only `SandboxLauncher` seam expands into a two-level **`SandboxBackend` + `SandboxSession`** architecture.

### 5.1 Two-Level Seam (`SandboxBackend` & `SandboxSession`)

1. **`SandboxBackend` (Global Descriptor & Factory)**:
   - Registered by built-in OS backends or by `[capabilities.sandbox]` plugins.
   - Declares `backend_id`, `kind` (`"local_os" | "local_container" | "remote_cloud"`), `fs_mode` (`"host_shared" | "proxied"`), `supported_policies`, `supports_network_isolation`, `supports_ro_git`, `supports_native_checkpoint`, `supports_suspend_resume`, `supports_port_forward`, `supports_file_sync`, `supports_pty`, `supports_targets`, and optional config/secret requirements.
   - May optionally override `async def list_targets(self, workspace_root: str | None = None) -> list[SandboxTarget]` (automatically setting `supports_targets = true`) so users can select a specific remote machine/instance/profile directly in New Conversation and Automations pickers; the chosen target's `config` dict is forwarded as `sandbox_config` on `thread.create`.
2. **`SandboxSession` (Bound to `ThreadState`)**:
   - Created once during `thread.create` using the chosen `sandbox_backend` (defaulting to the local OS backend) and `sandbox_policy`.
   - Frozen for the lifetime of the `Thread`. Any attempt to change `sandbox_policy` or `sandbox_backend` mid-task fails with `-32006 SANDBOX_SWITCH_FORBIDDEN`.

### 5.2 Four `SandboxSession` Sub-Protocols

1. **Lifecycle (`create`, `status`, `suspend`, `resume`, `destroy`, `health`)**:
   - `create(thread_id, workspace_root, policy, config)` provisions or attaches to the execution environment (e.g., booting a remote container/microVM, cloning or mounting workspace state, returning `session_id`, `state`: `"ready" | "starting" | "suspended" | "error"`, and optional `workspace_handle`).
   - `suspend` / `resume` enable idle auto-pause and seamless wake-up on the next `turn.start` or `fs.*` inspection without losing thread state.
   - `destroy` tears down ephemeral containers/VMs cleanly on thread deletion or explicit cleanup.
2. **Command Execution (`exec`, `cancel`)**:
   - Accepts `ExecRequest` (`command` or `argv`, `cwd`, `env`, `timeout_s`, `stream`) and returns `ExecResult` (`exit_code`, `stdout`, `stderr`, `timed_out`, `duration_s`, `blocked`).
   - Streaming execution emits `stream.chunk` events mapped to `tool_call` `item.delta` notifications.
   - `turn.cancel` invokes `cancel(exec_id)` (and full process-tree cleanup locally via Windows Job Objects / POSIX process groups, or container/remote signal propagation).
3. **Filesystem Proxy (`fs_mode`: `"host_shared"` vs. `"proxied"`)**:
   - **`host_shared` Fast Path**: Local OS sandboxes and bind-mounted local containers share `workspace_root` directly with the host. Tobi's pure-Python core tools (`read_file`, `apply_patch`, `grep`, `glob`) and `fs.list`/`fs.read` execute directly in `tobi-harness` with zero extra RPC hops.
   - **`proxied` Remote/Container Path**: Isolated containers and remote/cloud sandboxes own the canonical workspace filesystem. `tobi-harness` routes both agent core tools (`read_file`, `apply_patch`, `grep`, `glob`) **and** client RPCs (`fs.list`, `fs.read`) through `SandboxSession.fs`:
     - **Base primitives**: `list_dir`, `stat`, `read_bytes`, `write_bytes`, `delete`.
     - **High-level batch primitives**: `apply_patch`, `grep`, `glob`. Remote plugins implement these so multi-file searches and atomic patches complete in a **single network round-trip** inside the container.
     - **Graceful Capability Fallback**: If an older or minimal `proxied` plugin omits `grep`, `glob`, or `apply_patch`, `tobi-harness` automatically falls back to executing a helper script or composing base `fs` primitives without failing the Turn.
4. **Git & Turn Checkpoints (`git` & `checkpoint`)**:
   - `git_status` and `git_diff` route `git.*` RPCs into the active `SandboxSession`, ensuring `Tobi Desktop`, `tobi` CLI, Remote-Control, and `tobi acp` view accurate remote diffs.
   - `checkpoint_create(turn_id)` and `checkpoint_restore(checkpoint_id)` power pre-turn snapshots and `turn.rollback`:
     - Default strategy: lightweight Git tree/ref snapshots (`git write-tree` + `refs/tobi/checkpoints/<thread_id>/<turn_id>`) executed inside the sandbox.
     - Native strategy (when `supports_native_checkpoint = true`): container/disk/microVM snapshots that capture uncommitted files **and** environment/dependency changes together.
5. **Port Forwarding (`port_forward`, `port_unforward`, `port_list`)**:
   - When `supports_port_forward = true` (or `SandboxSession.port_forward` is overridden), cloud/container sandboxes map remote listening ports cleanly back to local loopback (`127.0.0.1` / `localhost` / `::1`) via `PortForwardRequest` -> `PortForwardInfo` (`forward_id`, `remote_port`, `local_host`, `local_port`, `protocol`, `local_url`, `preview_url`, `label`, `state`).
   - **Loopback-Only Security Invariant**: `tobi-harness` rejects any non-loopback `local_host` (such as `"0.0.0.0"`) or non-`http(s)` `preview_url` with `-32012 PLUGIN_PERMISSION_DENIED`.
   - **Leak-Free Lifecycle Cleanup**: `tobi-plugin-host` automatically calls `port_unforward` on active tunnels before `sandbox.session.destroy` and plugin unload.
6. **Real-Time Workspace File Sync (`sync_start`, `sync_stop`, `sync_now`, `sync_status`)**:
   - **Hybrid Native + Core Fallback Architecture**: Remote/cloud plugins that override `SandboxSession.sync_start` / `sync_stop` / `sync_now` (or declare `supports_file_sync = true`) execute native fast-sync drivers (`engine = "native"`, optionally pushing updates via `HostClient.notify_sandbox_sync_updated`). Any `proxied` sandbox plugin that omits these methods automatically inherits Tobi Core's pure-Python `WorkspaceFileSyncEngine` (`engine = "core_fallback"`), which watches and diffs `workspace_root` against `fs_list` / `fs_read` / `fs_write` / `fs_delete` with path-traversal guards and default ignores (`.git`, `node_modules`, `__pycache__`, `.venv`).
   - **Lifecycle Cleanup**: Background watchers stop automatically on `suspend`, `destroy`, and `tobi-plugin-host` session teardown.
7. **Interactive Terminal PTY Forwarding (`pty_open`, `pty_write`, `pty_resize`, `pty_close`)**:
   - When `supports_pty = true` (or `SandboxSession.pty_open` is overridden), `tobi-harness` routes `pty.open` / `pty.write` / `pty.resize` / `pty.close` for threads bound to that sandbox into the plugin's `SandboxSession` (`PtyOpenRequest` -> `PtyInfo`), allowing the Tobi Desktop integrated terminal to attach directly to the remote/container shell instead of the local host shell.
   - Plugins stream live terminal bytes and termination events back to the host via `await self.emit_pty_output(pty_id, data)` and `await self.emit_pty_exit(pty_id, exit_code)` (backed by `HostClient.notify_sandbox_pty_output` / `notify_sandbox_pty_exit`).
   - **Graceful Fallback**: When `supports_pty = false` (default), `pty.open` falls back to the local host PTY without breaking existing plugins.

### 5.3 Honest 3-Tier Security Enforcement

A Sandbox Plugin MUST truthfully declare its enforcement capabilities rather than silently ignoring policy constraints:
- If a user creates a `Thread` requesting `read-only` or `workspace-write` (`.git` RO + network isolation), and the chosen `SandboxBackend` does not support that `SandboxPolicy` or `supports_ro_git = false` / `supports_network_isolation = false`, `tobi-app-server` MUST either reject creation with `-32012 PLUGIN_PERMISSION_DENIED` (or explicit policy incompatibility error) or require explicit user acknowledgment before degrading—never pretending an unisolated remote shell is sandboxed.

---

## 6. Frontend Plugin Specification (Declarative UI, Sandboxed `iframe` & Pure-Data Themes)

Tobi's frontend extensibility supports **two coexisting UI layers** routed strictly through `tobi-app-server` plus **pure-data Theme bundles**, preserving **Pure-RPC Desktop**, **Remote-Control Web parity**, and **zero Node/Electron requirement** for Python contributors.

### 6.1 Hierarchical Slot Tree, Composition Modes & Protected Core Slots

Plugins mount UI into a **Hierarchical Slot Tree** modeled with dotted canonical paths (`SlotRegistry`, `normalize_slot_path`). Short v1 aliases remain fully supported and normalize automatically to their canonical paths:

| Canonical Slot Path | Short Alias | Host Placement | Supported Layers | Default / Typical Mode |
|---|---|---|---|---|
| `workbench.left_rail` | `left_rail_view` | Top-level navigation view in Left Rail | Declarative UI, Sandboxed `iframe` | `list` |
| `workbench.right_rail` | — | Right-edge activity rail entry | Declarative UI, Sandboxed `iframe` | `list` |
| `workbench.side_panel` | `side_panel` | Right-edge pinnable side panel (`default_pinned`) | Declarative UI, Sandboxed `iframe` | `list` |
| `workbench.header.actions` | — | Top workbench header action buttons | Declarative UI | `list` |
| `workbench.overlay` | `floating_widget` | Bounded corner widget inside workspace frame | Declarative UI, Sandboxed `iframe` | `list` |
| `workbench.companion_window` | `companion_window` | Optional Electron host-managed frameless sandbox window | Sandboxed `iframe` | `list` |
| `conversation.header` | — | Thread conversation header banner/strip | Declarative UI, Sandboxed `iframe` | `list` |
| `conversation.composer.above` | `composer_companion` | Compact strip immediately above the composer (pets & companions) | Declarative UI, Sandboxed `iframe` | `list` |
| `conversation.composer.actions` | — | Compact action button/chip inside the composer toolbar | Declarative UI | `list` |
| `conversation.item` | `thread_item` | Inline card in the `Thread` stream (`Item.kind = "plugin_ui"`) | Declarative UI, Sandboxed `iframe` | `list` |
| `conversation.tool_call` | — | Custom renderer for a named tool (`slot_key = <tool_name>`) | Declarative UI, Sandboxed `iframe` | `keyed` / `chain` |
| `inspector.tabs` | `inspector_tab` | Right-hand Inspector panel tab | Declarative UI, Sandboxed `iframe` | `list` |
| `settings.sections` | `settings_panel` | Dedicated plugin settings/secrets section in Tobi Settings | Auto-generated `[settings]`/`[secrets]` + Declarative UI / WebView | `list` |
| `settings.section` | `settings_section` | Keyed row/subsection injected into an existing Settings group (`settings_group`: `"plugins"` \| `"appearance"` \| `"sandbox"`) | Declarative UI, Sandboxed `iframe` | `list` / `keyed` |
| `status_bar.left` | — | Left side of the thread status bar | Declarative UI | `list` |
| `status_bar.right` | `status_hud` | Right side of the thread status bar (compact telemetry/status badge) | Declarative UI | `list` |
| `ext.<publisher>.<name>.*` | — | Plugin-owned custom slot namespace (enforced to match owning `plugin_id`) | Declarative UI, Sandboxed `iframe` | `list` / `keyed` |

#### Four Safe Composition Modes (`slot_mode`) & Conflict Detection

Every view declaration specifies `slot_mode` (`"list"` by default), optional `slot_key`, and numeric `order` (default `100`):

1. **`list`** *(default)*: Multiple plugins append into the same slot sorted deterministically by `(order, plugin_id, view_id)`.
2. **`keyed`**: Dispatches by `slot_key` (required; missing `slot_key` is rejected with `-32602 INVALID_PARAMS`). Ideal for `conversation.tool_call` custom tool renderers (`slot_key = "golden_echo"`) or `settings.section` keyed rows.
3. **`single`**: At most one active view owns the slot.
4. **`chain`**: Ordered fallback chain; a renderer may return `PluginUiTree(handled=False, ...)` to pass rendering cleanly to the next plugin or Tobi's built-in fallback (e.g., Tobi's default tool card).

- **Deterministic Conflict Resolution**: When two plugins contend for a `single` slot or the same `(keyed, slot_key)`, `SlotRegistry` applies configured `winner_overrides` or deterministically selects the first-registered winner while emitting structured `conflicts` diagnostics in `plugin.ui.list`—never silently hijacking another plugin's UI.

#### Protected Core Slots (`core.*`) & Z-Index Guard

- **Protected Core Slots**: `core.*` (`core.approval_modal`, `core.permission_dialog`, `core.secrets_input`, `core.auth_prompt`) are permanently reserved for Tobi's trusted host. Any plugin attempting to register a `core.*` slot (or a cross-plugin `ext.*` slot outside its own `<publisher>.<name>`) is rejected with `-32012 PLUGIN_PERMISSION_DENIED`.
- **Z-Index & Clickjacking Guard (`workbench.overlay`, `conversation.composer.above`, `workbench.companion_window`)**: Companion overlays and floating widgets MUST render strictly below Tobi's security `PendingApproval` and confirmation modal layers and MUST NEVER intercept, obscure, or spoof approval prompts.

### 6.2 Layer 1: Declarative UI (`PluginUiTree` v1 — Pure Python, Default)

Declarative UI lets Python plugins build rich, interactive interfaces without writing HTML, CSS, or JavaScript:

1. **Authoring**: A `@app.view(view_id, slot)` handler returns a typed JSON node tree (`PluginUiTree`, `schema_version = "1"`).
2. **Closed Component Primitives (v1)**:
   - Layout: `stack`, `row`, `card`, `tabs`, `divider`
   - Display: `text`, `markdown`, `code_block`, `diff_view`, `table`, `badge`, `key_value`, `progress`, `empty_state`
   - Interactive: `input`, `select`, `toggle`, `button`, `action_bar`
3. **Action Loop**: Clicking a button or submitting a form triggers `plugin.ui.action` (`{ plugin_id, view_id, action_id, values, thread_id? }`) over `tobi-app-server` -> `tobi-plugin-host` (`ui.action`). Plugins can also push reactive state refreshes via `ui.updated` -> `thread.event` (`plugin.ui.updated`).
4. **Advantages**: Zero XSS surface, native alignment with Tobi Design Tokens (light/dark/high-contrast), identical rendering in Desktop and Remote-Control, and automatic text/table fallback rendering in `tobi` CLI.

### 6.3 Layer 2: Sandboxed `iframe` WebView (Pre-Built Static Bundles)

For plugins requiring custom canvases, graphs, or interactive topology maps:

1. **Pre-Built Distribution (Zero Runtime Bundler)**: Plugins bundle pre-compiled static files under `assets_dir` (e.g., `ui_dist/index.html` + JS/CSS) inside their Python wheel/repository. Neither `tobi-app-server`, `apps/desktop`, nor Python contributors ever run Vite/npm/Node at install or runtime.
2. **Scoped Asset Serving**: `tobi-app-server` serves static assets at `/plugin-ui/<publisher>/<name>/<view_id>/<asset_path>` gated by a **short-lived, plugin-scoped capability token** minted via `plugin.ui.token` (never the master server pairing token).
3. **Strict Sandbox & CSP**:
   - Host clients render the view inside:
     ```html
     <iframe sandbox="allow-scripts" referrerpolicy="no-referrer" ...></iframe>
     ```
   - `allow-same-origin` and `allow-top-navigation` are **strictly forbidden**. The `iframe` has an opaque origin, zero access to host DOM, zero access to Electron `ipcRenderer` or Node `fs`, and cannot read the master pairing token.
   - Server responses enforce strict headers:
     `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'none'; object-src 'none'; frame-ancestors 'self' http://127.0.0.1:* https://*`
     (with `connect-src 'none'` preventing unmediated exfiltration—network access happens in the Python backend subject to `[permissions].network_hosts`).
4. **Tobi UI Bridge v1 (`window.postMessage`)**:
   The host client bridges typed message envelopes with the `iframe`:
   - `tobi:theme` (Host -> `iframe`): Live CSS custom property values for Tobi's Design Tokens (`--surface-*`, `--on-surface*`, `--primary`, `--hairline`, font families).
   - `tobi:context` (Host -> `iframe`): Read-only `{ thread_id, slot, view_id, locale, plugin_id }`.
   - `tobi:activity` (Host -> `iframe`): Sanitized `ActivityEvent` pulses (`{ agent_state, tool_kind?, kv_hit_rate?, ttl_expired }`, where `agent_state` is `"idle" | "thinking" | "running_tool" | "awaiting_approval" | "folding" | "completed" | "error"` and `tool_kind` is `"read" | "edit" | "shell" | "search" | "other" | null`) so desktop pets and companions can react without receiving raw prompts, file contents, or secrets.
   - `tobi:rpc` (`iframe` -> Host -> `tobi-app-server`): Proxied JSON-RPC restricted strictly to the plugin's own `ext.<publisher>.<name>.*` namespace, plus core read-only methods explicitly declared in `[permissions]` and accepted by the user: `fs.list`, `fs.read`, `git.status`, `git.diff` (`fs_read = true`), and `thread.list`, `thread.get`, `context.inspect`, `sandbox.session.status` (`rpc_read_thread = true`). `thread.list` and `thread.get` return only read-only metadata summaries (`thread_id`, `title`, `updated_at`, `workspace`, `workspace_root`, `project_id`, `sandbox_backend`, `active_turn_id`)—never secrets or write access; unauthorized calls return JSON-RPC error `-32012`.
   - `tobi:shortcut:register` / `tobi:shortcut:unregister` (`iframe` -> Host) & `tobi:shortcut:result` / `tobi:shortcut:triggered` (Host -> `iframe`): Controlled plugin keybindings (`{ id, accelerator, label, scope? }`). Core desktop shortcuts always take highest priority—conflicts are rejected with `{ type: "tobi:shortcut:result", id, ok: false, reason: "conflict" }`. Accepted bindings appear in **Settings -> Keybindings**, where users can rebind or disable them; triggers post `{ type: "tobi:shortcut:triggered", id }` back to the owning `iframe`.
   - `tobi:navigate_thread` (`iframe` -> Host): Requests the host client to switch the conversation view to `{ thread_id }` (zero write/secret risk; ideal for notification cards and companion bubbles).
   - `tobi:composer:insert` (`iframe` -> Host): Inserts or appends `{ text, mode?: "append" | "replace" }` into the active composer draft (strictly draft-only—**never** auto-sends).
   - `tobi:composer:register_action` / `tobi:composer:unregister_action` (`iframe` -> Host) & `tobi:composer:action_triggered` (Host -> `iframe`): Registers native-styled declarative toolbar buttons in the chat composer (`{ id, label, icon?, tooltip?, disabled? }`) without exposing host DOM; clicking posts `{ type: "tobi:composer:action_triggered", id, draft }` back to the owning `iframe`, and buttons are automatically unregistered on WebView unmount.
   - `tobi:side_panel:open` (Host -> `iframe`): Delivered when a user clicks a declarative `ToolResult.cards` item (`{ kind: "file_card", title, subtitle?, path?, action: { type: "open_side_panel", plugin_id, view_id, params? } }`), opening the target `workbench.side_panel` view and forwarding `{ plugin_id, view_id, params }`.
   - `tobi:notify` (`iframe` -> Host): Non-intrusive toast/banner notification request.
   - `tobi:open_external` (`iframe` -> Host): Host-mediated external URL confirmation prompt (`https://` only).
5. **Backend Read-Only Lifecycle Event Bus (`@app.on_event`)**:
   Python Stable Tier plugins (`tobi-plugin-sdk`) can subscribe to non-blocking, sanitized read-only lifecycle events via `@app.on_event("turn.started" | "turn.completed" | "turn.error" | "approval.requested" | "question.requested" | "tool.after" | "*")`. Payloads include only safe metadata (`thread_id`, `turn_id`, `thread_title`, `workspace`, `tool_name`, `ok`, redacted `error_message`/`reason`, etc.)—never raw secrets, tool arguments, or command outputs.

### 6.4 Pure-Data Theme Plugins (`[[capabilities.themes]]`)

Plugins can ship light/dark Design Token themes without writing Python or spawning `tobi-plugin-host`:

1. **Manifest Declaration**: Declare `[[capabilities.themes]]` entries (`id`, `name`, `appearance`: `"light" | "dark"`, `file`, optional `description`).
2. **Token & CSS Safety Validation**: `ThemeRegistry` validates every token name against the 48 `ALLOWED_THEME_TOKENS` matching Tobi's CSS custom properties (`--primary`, `--surface*`, `--on-surface*`, `--diff-*`, `--ui-font-*`, `--radius-*`, etc.) plus optional `ansi` and `syntax` palettes, rejecting unknown tokens and unsafe CSS payloads (`url(`, `expression(`, `javascript:`, `vbscript:`, `data:`, `@import`, `;`, `{`, `}`, `/*`).
3. **Synchronous First-Paint Bootstrap, Multi-Wallpaper Rotation, User Themes & Live Overrides**: Desktop clients cache the user's selected allowlisted CSS tokens and wallpaper snapshot for synchronous pre-React restoration in `index.html` (zero FOUC), then hydrate against `theme.list` / `theme.get`. `ThemeRegistry` also scans user pure-data JSON themes under `~/.tobi/themes/*.json` (marked `source: "user"`, `removable: true`, with local wallpaper assets under `~/.tobi/themes/assets/`). Themes support backward-compatible `wallpaper` and multi-entry `wallpapers[]` (`png/jpg/webp/avif/mp4/webm`, magic-byte verified, 50 MiB limit, no remote URLs/SVG) plus `active_wallpaper_index`, `rotation_mode` (`fixed` / `sequential` / `random`), `rotation_minutes`, `opacity`, `blur`, and `glass`, served read-only at `/theme-wallpaper/<encoded_id>` and `/theme-wallpaper/<encoded_id>/<idx>` (alias `/plugins/themes/<encoded_id>/wallpaper/<idx>`). Tobi Desktop exposes a dedicated **Settings → Appearance** card gallery and split-pane Theme Editor backed strictly by Pure-RPC (`theme.save`, `theme.delete`, `theme.wallpaper.add`, `theme.wallpaper.remove`, `theme.export`, `theme.import`, with orphan asset cleanup on delete). Interactive appearance-studio plugins may adjust active tokens via `theme.override` / `theme.clear_override` over `tobi:rpc` only when granted `[permissions].theme_override = true`.

### 6.5 Pluggable TUI Frontends (`[[capabilities.frontend.tui_frontends]]`)

Alongside Tobi's built-in Python TUI (`python-fullscreen` via Textual and `python-inline` via Rich/REPL), plugins may declare alternative terminal UI frontends in `tobi-plugin.toml` using `[[capabilities.frontend.tui_frontends]]`—either pure-Python (`runtime = "python"`) or compiled native binaries (`runtime = "native"`, e.g. C++/Rust speaking `tobi-app-server` JSON-RPC 2.0 over WebSocket (`ws`, default shared local server) or `stdio`):

```toml
[[capabilities.frontend.tui_frontends]]
id = "native-cpp"                      # Slug matching ^[a-z0-9][a-z0-9_-]*$
name = "Tobi Native C++ TUI"
description = "Zero-dependency C++20 native TUI frontend."
runtime = "native"                     # "python" (default) | "native"
modes = ["fullscreen", "inline"]       # Supported terminal modes
priority = 100                         # Higher wins in --tui-frontend auto / native
entry = ""                             # Python module:callable when runtime = "python"
command = ["bin/tobi-tui-native"]      # Relative executable path inside plugin_dir
transports = ["ws", "stdio"]           # Supported transports: "ws" | "stdio"

[capabilities.frontend.tui_frontends.platform_commands]
win32 = ["bin/tobi-tui-native.exe"]
linux = ["bin/tobi-tui-native"]
darwin = ["bin/tobi-tui-native"]
```

#### Path Containment & Security Invariant

- Executable paths in `command[0]` and `platform_commands.<platform>[0]` MUST be **relative paths inside the plugin directory** (`plugin_dir`). Absolute paths (POSIX `/...`, Windows `C:\...`, UNC `\\...`) and `..` path-traversal segments are rejected at manifest validation and launch time.
- Users select frontends explicitly via `--tui-frontend <python|native|auto|id>`, `TOBI_TUI_FRONTEND`, or `config.toml` (`tui_frontend` / `[tui].frontend`), defaulting to `"python"`.

#### Native TUI CLI & Protocol Contract (`runtime = "native"`)

A native TUI executable acts as a pure JSON-RPC 2.0 client, attaching by default to the shared local `tobi-app-server` over loopback WebSocket (`~/.tobi/run/server.json`, launching it on demand) or falling back to a private `stdio` child (`tobi-app-server --stdio`) without importing Textual or an in-process kernel into the UI process:

| Flag / Env | Semantics |
|---|---|
| `--version` | Prints `<name> <version>` and exits `0`. |
| `--probe` | Prints single-line JSON metadata (`{"plugin_api":"1","id":"...","version":"...","runtime":"native","modes":[...],"transports":[...]}`) and exits `0`. |
| `--workspace <dir>` | Target workspace directory passed by `tobi` CLI. |
| `--thread <id>` | Attach to an existing thread ID. |
| `--continue` | Attach to the most recently updated thread. |
| `--since-seq <n>` | Replay buffered thread events after sequence number `n`. |
| `--mode <fullscreen\|inline\|auto>` | Requested terminal mode. |
| `--prompt <text>` | Optional initial prompt sent immediately as `turn.start`. |
| `--server-cmd <cmd>` | Optional server command override (uses `stdio` transport). |
| `--stdio` | Force a private `stdio` child server instead of attaching to the shared WebSocket server. |
| `--isolated` | Do not attach to the shared local server (uses private `stdio`; also honored via `TOBI_ISOLATED=1`). |
| `--ws-url <url>` | Attach directly to a running loopback `tobi-app-server` WebSocket endpoint (`/ws`). |
| `--ws-token <token>` | Bearer pairing token for `--ws-url`. |
| `TOBI_SERVER_ARGV` | JSON array of argv strings (e.g. `["python", "-m", "tobi_harness.app_server", "--stdio"]`) used for `stdio` mode and on-demand shared local server launch, with `PYTHONPATH` preserved. |

---

## 7. Federated Git-Hosted Plugin Marketplace

Marketplace state, search, installation, and permission governance live inside **`tobi-app-server`**—never in Desktop `localStorage`—so `Tobi Desktop`, `tobi` CLI, and Remote-Control share a single authoritative plugin catalog.

### 7.1 Federated Git Sources (Tap / Bucket Model)

- Users configure one or more Git repositories in `~/.tobi/config.toml` (or via `marketplace.source.add` / `tobi marketplace add`):
  ```toml
  [[marketplace.sources]]
  alias = "official"
  url = "https://github.com/tobi-hq/marketplace.git"
  branch = "main"
  enabled = true

  [[marketplace.sources]]
  alias = "corp-internal"
  url = "https://git.corp.example/ai/tobi-plugins.git"
  branch = "main"
  enabled = true
  ```
- `tobi-app-server` maintains shallow clones under `~/.tobi/marketplaces/<alias>/` (`git clone --depth 1` / `git fetch`), allowing instant offline search and inspection.

### 7.2 Registry Layout & `index.json` Schema (v1)

Each Git marketplace repository contains a canonical `index.json` at its root:

```json
{
  "schema_version": "1",
  "source_name": "Tobi Official Marketplace",
  "updated_at": "2026-12-13T00:00:00Z",
  "plugins": [
    {
      "id": "acme/cloud-devbox",
      "name": "Acme Cloud DevBox",
      "publisher": "acme",
      "summary": "Ephemeral cloud microVM sandbox with live port inspector.",
      "license": "Apache-2.0",
      "trust_tier": "verified",
      "capabilities": ["backend", "sandbox", "frontend", "skills"],
      "tags": ["sandbox", "cloud", "microvm"],
      "homepage": "https://github.com/acme/tobi-cloud-devbox",
      "icon": "assets/logo.svg",
      "latest": "1.2.0",
      "versions": {
        "1.2.0": {
          "plugin_api": "1",
          "tier": "stable",
          "python_requires": ">=3.11",
          "source": {
            "kind": "git",
            "url": "https://github.com/acme/tobi-cloud-devbox.git",
            "commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            "subdir": "."
          },
          "sha256_manifest": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          "permissions": {
            "network_hosts": ["api.devbox.acme.example"],
            "sandbox_exec": true,
            "rpc_read_thread": true,
            "kernel_in_process": false
          }
        }
      }
    }
  ]
}
```

> [!NOTE]
> **Plugin Logos (`icon` / alias `logo`)**: Both `[plugin].icon` in `tobi-plugin.toml` and `"icon"` (or `"logo"`) in `index.json` are optional and accept:
> 1. a package-relative image path (`.svg`, `.png`, `.webp`, `.jpg`/`.jpeg`, `.gif`, `.ico`, max 256 KiB; path traversal and `..` segments are rejected) — encoded into a base64 `data:image/...` URI when cached or installed locally, or automatically resolved to GitHub/GitLab raw HTTPS URLs at the pinned `commit` in HTTP-synced marketplaces;
> 2. a direct `https://` image URL;
> 3. a safe `data:image/...;base64,...` URI; or
> 4. a Material icon name (such as `cloud_queue` or `travel_explore`).
>
> Tobi Desktop renders logos safely inside `<img>` elements (SVG scripts never execute) across Marketplace cards, Plugin Detail headers, the Installed Plugins list, and the Install Permission modal, falling back to `extension` if an image fails to load.

### 7.3 Pinning, Integrity & Trust Tiers

1. **Immutable Source Pinning**: Every marketplace version entry MUST specify either:
   - `"kind": "git"` with a full 40-character hexadecimal `commit` SHA (and optional `subdir`), **or**
   - `"kind": "wheel"` / `"tarball"` with an HTTPS `url` and mandatory `sha256` digest.
   Unpinned branch names (e.g., `"ref": "main"` without a commit SHA) are rejected by `marketplace.sync` / `plugin.install` to prevent silent supply-chain drift.
2. **Trust Tiers**:
   - `official`: Maintained by `tobi-hq` in the default official source.
   - `verified`: Reviewed publisher entry in the official curated registry with verified repository ownership.
   - `community`: Validated manifest/pin in a third-party or enterprise Git registry.
   - `local` / `unverified`: Direct install via local path or ad-hoc Git URL outside a registry index (clearly badged in UI/CLI).
3. **Installation & Upgrade Closure**:
   1. Client calls `marketplace.search` / `marketplace.detail` (or submits a local/Git URL).
   2. UI/CLI displays the plugin's `trust_tier`, `tier` (`stable` vs `kernel`), requested `[permissions]`, and—on upgrades—a **permission diff** highlighting newly requested permissions.
   3. User confirms `plugin.install` (`accepted_permissions: true`).
   4. `tobi-app-server` fetches the pinned commit/artifact, verifies `sha256` / `tobi-plugin.toml` integrity, checks `plugin_api` compatibility, runs the `~/.tobi/plugin-env/` dry-run dependency resolver, installs under `~/.tobi/plugins/installed/<publisher>/<name>/<version>/`, and performs a clean `tobi-plugin-host` reload.
   5. Active threads remain untouched (`requires_new_thread: true`); newly created threads or `/clear` pick up new tools/backends immediately.

---

## 8. `tobi-app-server` Plugin, Sandbox, UI & Marketplace RPC Surface

Full wire envelope semantics (`seq_id`, `thread.event`, Bearer pairing auth) follow [PROTOCOL.md](PROTOCOL.md). This specification defines the canonical extension RPC methods and error codes:

### 8.1 Marketplace RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `marketplace.source.list` | `{}` | Lists configured Git marketplace sources (`alias`, `url`, `branch`, `last_synced_at`, `enabled`, `plugin_count`). |
| `marketplace.source.add` | `{ alias, url, branch?, enabled? }` | Registers a Git marketplace source in `~/.tobi/config.toml` and performs initial shallow clone. |
| `marketplace.source.remove` | `{ alias }` | Unregisters a custom source and cleans up `~/.tobi/marketplaces/<alias>/`. |
| `marketplace.sync` | `{ alias? }` | Runs `git fetch` across one or all enabled sources, validates `index.json` schema & commit/SHA-256 pinning, and returns sync summary. |
| `marketplace.search` | `{ query?, capability?, trust_tier?, source?, limit?, cursor? }` | Searches locally cached marketplace indexes (`backend`, `sandbox`, `frontend`, `skills`). |
| `marketplace.detail` | `{ plugin_id, source?, version? }` | Returns full metadata, versions, changelog/README snippet, `permissions`, `settings` schema, and `secrets` declarations. |

### 8.2 Plugin Lifecycle, Configuration & Secrets RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `plugin.list` | `{ thread_id? }` | Lists installed plugins (`Stable Tier` in `tobi-plugin-host` + `Kernel Tier` in `PluginScope`), `version`, `tier`, `plugin_api`, `enabled`, `capabilities`, declared `providers` & live `provider_auth_states`, health status, and whether `thread_id` is running an older frozen snapshot (`requires_new_thread`). |
| `plugin.install` | `{ plugin_id?, source?, version?, url?, local_path?, accepted_permissions: bool }` | Installs a pinned marketplace plugin (or explicit dev URL/path), verifies hash & dependencies, and returns `{ plugin_id, version, requires_new_thread: true }`. |
| `plugin.uninstall` | `{ plugin_id }` | Unloads and removes plugin files plus any persisted provider OAuth tokens for providers owned by the plugin; leaves `~/.tobi/plugin-env/` intact for other plugins. |
| `plugin.enable` / `plugin.disable` | `{ plugin_id }` | Toggles enabled state and reloads `tobi-plugin-host` (without mutating active threads' frozen toolsets); disabling preserves persisted provider OAuth tokens across re-enable. |
| `plugin.configure` | `{ plugin_id, settings: object }` | Validates against `[settings]` schema, persists non-secret settings, and notifies plugin if running. |
| `plugin.secrets.set` | `{ plugin_id, secrets: Record<string, string> }` | Validates keys against `[secrets]` manifest and stores values in `0600` credential storage (write-only; never echoed back). |
| `plugin.secrets.delete` | `{ plugin_id, keys: string[] }` | Removes specified secret keys for the plugin. |
| `plugin.secrets.status` | `{ plugin_id }` | Returns `{ keys: [{ key, configured: bool, required: bool }] }` without ever returning secret values. |
| `plugin.reload` | `{}` | Performs clean `tobi-plugin-host` drain + restart (and `PluginScope` LIFO reload for Kernel Tier), preserving Frozen Toolset per Thread. |

### 8.3 Frontend UI & Extension RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `plugin.ui.list` | `{ slot?, slot_key?, thread_id?, include_suppressed? }` | Queries `SlotRegistry` and returns `{ views, entries, conflicts }`: active Declarative UI views and WebView slots normalized to `canonical_slot` with `slot_mode`, `slot_key`, `order`, `default_pinned`, `settings_group`, and deterministic conflict diagnostics. |
| `plugin.ui.render` | `{ plugin_id, view_id, thread_id? }` | Returns a `PluginUiTree` v1 JSON payload (`handled` flag included for `chain` fallback). |
| `plugin.ui.action` | `{ plugin_id, view_id, action_id, values?, thread_id? }` | Dispatches user interaction to the Python plugin and returns updated `PluginUiTree` and/or client effects. |
| `plugin.ui.token` | `{ plugin_id, view_id, thread_id? }` | Mints a short-lived, plugin-scoped capability token + scoped `/plugin-ui/...` URL for rendering a sandboxed `iframe`. |
| `theme.list` | `{}` | Lists available pure-data themes from enabled plugins and `~/.tobi/themes/*.json` (including `wallpapers`, `preview_tokens`, `source`, `removable`) plus active override state. |
| `theme.get` | `{ theme_id }` | Returns the full validated theme definition (`tokens`, `ansi`, `syntax`, `wallpaper`, `wallpapers`, rotation & glass metadata) plus active overrides. |
| `theme.save` | `{ id?, name, appearance, tokens?, wallpapers?, active_wallpaper_index?, rotation_mode?, rotation_minutes?, opacity?, blur?, glass? }` | Validates and atomically creates or updates a pure-data user theme under `~/.tobi/themes/<slug>.json`. |
| `theme.delete` | `{ theme_id }` | Deletes a removable user theme under `~/.tobi/themes/`, cleans up unreferenced orphan assets in `~/.tobi/themes/assets/`, and falls back to default `light`/`dark` if active. |
| `theme.wallpaper.add` | `{ theme_id?, filename?, data_base64, label? }` | Validates magic bytes (`png/jpg/webp/avif/mp4/webm`, max 50 MiB), stores the asset in `~/.tobi/themes/assets/`, and optionally attaches it to a user theme. |
| `theme.wallpaper.remove` | `{ theme_id, index?, file? }` | Removes a wallpaper entry from a user theme and deletes the asset file if no other theme references it. |
| `theme.export` | `{ theme_id, include_assets? }` | Exports a portable pure-data theme JSON (`tobi-theme-bundle` with optional base64 wallpaper assets up to 25 MiB total, or tokens-only JSON when `include_assets = false`). |
| `theme.import` | `{ bundle, overwrite? }` | Validates and imports a `tobi-theme-bundle` (re-verifying all embedded asset magic bytes) or plain theme JSON into `~/.tobi/themes/`. |
| `theme.override` | `{ tokens, plugin_id?, replace?, clear? }` | Validates and applies live Design Token overrides (enforces `[permissions].theme_override = true` when invoked on behalf of a plugin). |
| `theme.clear_override` | `{ plugin_id? }` | Clears active live Design Token overrides (enforcing `theme_override` permission when invoked by a plugin). |
| `mention.search` | `{ thread_id?, workspace_root?, scope?, prefix?, plugin_id?, query?, limit? }` | Aggregates `@` mention candidates across `files`, `rules`, `conversations`, `skills`, `archive`, `plugins` (plus `marketplace_hints`), and live `plugin_provider` `@prefix:` providers without mutating static prefixes or frozen toolsets. |
| `mention.resolve` | `{ kind, ref, plugin_id?, prefix?, thread_id?, workspace_root?, max_bytes? }` | Resolves bounded (`max_bytes`, max 65536) attachment content (`file`, `rule`, `conversation`, `skill`, `archive_step`, `plugin`, or `plugin_item`) for `turn.start` `attachments`. |
| `provider.list` | `{ workspace_root? }` | Lists configured built-in, custom, and plugin (`source: "plugin"`) providers alongside dynamic `protocols[]` (built-ins + `register_wire_format = true` plugin `protocol_id`s), OAuth `auth_state`, and `missing_protocol_plugin` flags when a backing custom-transport plugin is disabled/uninstalled. |
| `provider.auth.start` / `poll` / `complete` / `cancel` / `logout` / `status` | `{ provider?, mode?, flow_id?, code?, redirect_url? }` | Runs Core-owned ephemeral `127.0.0.1` loopback HTTP callbacks — or dual-stack `127.0.0.1` + `::1` when `callback_host = "localhost"` — (plus manual redirect-URL/code paste and Device Code polling), persists isolated encrypted OAuth tokens under `__oauth__:<provider>` (`oauth_b64:...`), and handles logout/revocation. Single-flight `asyncio.Lock` refresh + automatic 401 retry run transparently on turns. |
| `provider.quota` | `{ provider?, thread_id?, force_refresh?, workspace_root? }` | Returns normalized subscription / rate-limit quota windows (`QuotaWindow[]`) via `ProviderPlugin.get_quota()` (cached per provider) or automatic passive capture of `x-codex-*` / `x-ratelimit-*` / `anthropic-ratelimit-*` HTTP response headers from Core native transports. |
| `ext.<publisher>.<name>.*` | `object` | Namespaced plugin RPC routed by `tobi-app-server` to the owning plugin in `tobi-plugin-host` (enforcing declared permissions). |

### 8.4 Sandbox Backend RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `sandbox.backend.list` | `{ workspace_root? }` | Lists built-in and plugin-provided `SandboxBackend`s with `kind`, `fs_mode`, `supported_policies`, `supports_ro_git`, `supports_network_isolation`, `supports_native_checkpoint`, `supports_port_forward`, `supports_file_sync`, `supports_pty`, `supports_targets`, `configured: bool`, and optional project-level default `default_backend` resolved from `[sandbox]`. |
| `sandbox.backend.targets` | `{ backend_id, workspace_root? }` | Queries a `supports_targets` plugin backend for selectable `SandboxTarget[]` (`target_id`, `label`, `description`, `status`, `config`, `is_default`) to populate secondary instance pickers. |
| `sandbox.session.status` | `{ thread_id }` | Returns bound `SandboxSession` state (`backend_id`, `session_id`, `state`, `fs_mode`, health metrics). |
| `sandbox.session.suspend` | `{ thread_id }` | Requests clean suspension of a `supports_suspend_resume` sandbox session (rejected if a Turn is actively running). |
| `sandbox.session.resume` | `{ thread_id }` | Resumes a suspended `SandboxSession` before inspection or the next Turn. |
| `sandbox.port.list` | `{ thread_id }` | Lists active forwarded ports (`PortForwardInfo[]`) and `supports_port_forward` for the thread's bound `SandboxSession`. |
| `sandbox.port.forward` | `{ thread_id, remote_port, local_port?, protocol?, label?, public_preview? }` | Forwards a sandbox port to local loopback (`127.0.0.1` / `localhost` / `::1`) and returns `{ thread_id, port, ...PortForwardInfo }`. |
| `sandbox.port.unforward` | `{ thread_id, forward_id? \| remote_port? }` | Stops an active sandbox port forward and cleans up its tunnel. |
| `sandbox.sync.status` | `{ thread_id }` | Returns current `FileSyncStatus` (`engine`: `"native" \| "core_fallback"`, `state`, `files_uploaded`, `files_downloaded`, `files_deleted`, `recent_changes`). |
| `sandbox.sync.start` | `{ thread_id, local_path?, remote_path?, direction?, watch?, ignore?, delete?, interval_ms?, conflict? }` | Starts one-shot (`watch=false`) or continuous real-time (`watch=true`) file synchronization and emits `sandbox.sync.updated` events. |
| `sandbox.sync.now` | `{ thread_id, sync_id?, direction? }` | Triggers an immediate synchronization pass and returns updated `FileSyncStatus`. |
| `sandbox.sync.stop` | `{ thread_id, sync_id? }` | Stops active background file watching and returns `{ thread_id, sync_id, stopped }`. |

### 8.5 Extension Error Codes (`-32009` .. `-32014`)

Continuing Tobi's standard JSON-RPC error range in [PROTOCOL.md](PROTOCOL.md#8-standard-error-codes):

| Code | Name | Meaning |
|---|---|---|
| `-32009` | `PLUGIN_NOT_FOUND` | Unknown `plugin_id` in installed registry or requested marketplace source. |
| `-32010` | `PLUGIN_API_INCOMPATIBLE` | Plugin requires an unsupported `plugin_api` version or incompatible `tobi-core` range. |
| `-32011` | `PLUGIN_DEPENDENCY_CONFLICT` | Dry-run dependency resolution into `~/.tobi/plugin-env/` detected a conflict with existing plugins or `tobi-plugin-sdk`. |
| `-32012` | `PLUGIN_PERMISSION_DENIED` | Requested action, host call, or sandbox policy violates declared `[permissions]` or lacks user approval. |
| `-32013` | `PLUGIN_HOST_UNAVAILABLE` | `tobi-plugin-host` subprocess is restarting, timed out, or failed initialization. |
| `-32014` | `SANDBOX_BACKEND_NOT_FOUND` | Requested `sandbox_backend` in `thread.create` is not registered, disabled, or missing required configuration/secrets. |
| `-32015` | `PROVIDER_NOT_FOUND` | Inside `tobi-plugin-host` wire calls (`plugin.provider.*`): requested `provider_id` or `protocol_id` is not registered by an enabled `ProviderPlugin`. *(Note: `-32015` in the main app-server RPC surface is `AUTOMATION_NOT_FOUND`.)* |

---

## 9. CI Golden Conformance & Compatibility Governance

To turn backward compatibility from a best-effort promise into an automated engineering gate:

1. **Frozen Golden v1 Plugin Suite**:
   The repository maintains frozen reference v1 plugins exercising all capability slices:
   - `golden-backend`: tools, slash commands, `ext.*` RPC, and `settings`/`secrets` injection.
   - `golden-sandbox`: `proxied` `SandboxSession` implementing `exec`, `fs`, `git`, and native `checkpoint` (plus a minimal-capability variant testing automatic `grep`/`glob` fallback).
   - `golden-ui-declarative`: `PluginUiTree` v1 rendering + `plugin.ui.action` + reactive `ui.updated`.
   - `golden-ui-webview`: pre-built `ui_dist/` + scoped `/plugin-ui/...` token + `postMessage` Bridge v1.
   - `golden-theme-kite-night`: pure-data `[[capabilities.themes]]` token bundle (`tokens`, `ansi`, `syntax`) validated with zero Python host process.
   - `golden-pet-tobi-kite`: Black-Eared Kite (黑耳鸢) companion (`conversation.composer.above` + `tobi:activity` bridge), `workbench.side_panel` control panel, and keyed `conversation.tool_call` (`slot_key = "golden_echo"`) custom tool card.
2. **Release Gate**:
   Every PR modifying `tobi-plugin-sdk`, `tobi-plugin-host`, `SandboxSession`, or `plugin.*` RPCs MUST pass the frozen Golden v1 plugin test suite unchanged before merge.
3. **Deprecation & `plugin_api` Evolution**:
   - All additive enhancements ship inside `plugin_api = "1"` without bumping the major version.
   - If a breaking `plugin_api = "2"` is ever introduced, `tobi-plugin-host` MUST retain side-by-side or adapter support for `plugin_api = "1"` across at least one full major release cycle.

---

## 10. Agent Plugins Open Standard (`agent-plugins.org` v1.0 / v1.1)

In addition to native `tobi-plugin.toml` manifests, Tobi natively loads and installs portable plugins conforming to the **Agent Plugins** open standard (`https://agent-plugins.org/`, versions `1.0.0` and `1.1.0`).

### 10.1 Discovery & Manifest Validation (`plugin.json`)

When a plugin directory does not contain `tobi-plugin.toml`, `load_manifest()` and `MarketplaceManager` (`plugin.inspect` / `plugin.install` from local paths, Git URLs, or archives) automatically load `plugin.json`:

- `$schema` MUST match a supported canonical URL (`https://agent-plugins.org/schemas/1.1.0/plugin.schema.json` or `1.0.0`).
- `name` is validated per the spec (1–64 chars, `[a-z0-9.-]`, alphanumeric start/end, no `--` or `..`) and mapped internally to `agent-plugins/<slug>` while preserving `spec_format = "agent-plugins"` and `spec_version`.
- Unrecognized top-level properties in `plugin.json` are logged as warnings and ignored; all other schema violations are fatal.

### 10.2 Components & Security Mapping

| Standard Component | Behavior in Tobi |
|---|---|
| `skills/` | Automatically discovered as `capabilities.skills.paths = ["skills"]` (`SKILL.md`). |
| `mcp.json` | Validated against the matching `$schema` version (`1.0.0` / `1.1.0`). Supports `stdio`, `streamable-http`, and `sse` declarations; expands `${PLUGIN_ROOT}` and `${PLUGIN_DATA}` in `args`, `env`, and `cwd` with strict containment checks; forbids shell strings in `command` and reserved `PLUGIN_ROOT`/`PLUGIN_DATA` keys in `env`. Connected tools are frozen per thread (preserving Frozen Toolset per Thread) and listed in `mcp.list`. |
| `hooks.json` *(v1.1.0)* | Validated against `https://agent-plugins.org/schemas/1.1.0/hooks.schema.json`. Executes `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, and `Stop` handlers through `tobi_harness.sandbox.subproc` with `stdin`/`stdout` JSON payloads, portable `tool_profile` views (`shell`, `file.read`, `file.modify`, `web.fetch`, `web.search`, `mcp`), and full process-tree cleanup on timeout/cancel. Context injections (`additional_context`) are appended strictly to the active turn message or tool result so static KV prefixes remain untouched. |
| Permissions | Automatically inferred from `mcp.json` and `hooks.json` (`spawn_subprocesses`, `network_hosts`) and presented through Tobi's standard permission-diff install approval flow. |
