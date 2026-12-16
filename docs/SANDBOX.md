# Tobi Sandbox API (Draft)

> Status: **Draft / design proposal.** Nothing here is implemented yet. Open decisions are listed in [§12](#12-open-decisions). When accepted, [ARCHITECTURE.md](../ARCHITECTURE.md) (service seams) and [PROTOCOL.md](PROTOCOL.md) (RPC schemas) MUST be updated to match.

## 1. Goals & Non-Goals

**Goals**

- One provider-neutral **Tobi Sandbox API** so a `Thread` can run its commands and file operations on a local OS sandbox or on a cloud sandbox platform, with identical agent-visible behavior.
- Each cloud platform ships as an **independent `sandbox-provider` plugin** that can *only* talk to Tobi through this API.
- Support both **remote-native** workflows (code lives in the sandbox) and **local Desktop + cloud execution** (code lives locally, commands run in the cloud).
- First provider: **InstaBox**.

**Non-Goals**

- Exposing every platform feature. Platform-specific knobs go through `provider_extra`.
- Mid-thread sandbox switching (forbidden by invariant, error `-32006`).
- Letting a provider plugin register tools, hooks, a `ContextEngine`, or touch the ledger.

## 2. Invariants Preserved

| Invariant (AGENTS.md) | How the Sandbox API honors it |
|---|---|
| Frozen toolset per Thread | Providers add no tools. The sandbox binding (`provider`, `sandbox_id`, `spec`) is fixed at `thread.create`. Newly installed provider plugins apply to **new threads only**. |
| No mid-task container switching | `thread.configure` rejects sandbox changes (`-32006 SANDBOX_SWITCH_FORBIDDEN`). If a sandbox is lost, the thread surfaces an error and asks for explicit user action; it never silently re-creates. |
| Pure RPC desktop | Desktop reads cloud workspaces only via `fs.*` / `git.*` RPCs served by `tobi-app-server`. |
| Append-only ledger / `ArchiveStore` | Provider output goes through the normal tool path (`tools/pre-execute`, `TurnMeta`, `ArchiveStore`). Providers never see or write the ledger. |
| Cross-platform & process-tree cleanup | Provider subprocesses spawn via `tobi_harness.sandbox.subproc`. `kill_tree` is part of the API. |
| 3-tier security | See [§8](#8-security-model-mapping). |
| Honest cost reporting | Provider usage reports carry `pricing_source`; unknown prices are `null`, never fabricated. |

## 3. Architecture

```
tobi-app-server (microkernel)
  ├─ SandboxRegistry ──────────── providers discovered from manifests
  │    ├─ LocalProvider           (wraps SandboxLauncher: bwrap / sandbox-exec / WRT)
  │    └─ ExternalProvider × N    (one Python subprocess per provider plugin)
  │            ▲  JSON-RPC 2.0 over stdio:  sandbox.provider/1
  │            │
  │      plugins/sandbox-instabox  (HTTPS → api.instabox.sh)
  │
  └─ Sandbox handle ── exec / fs / lifecycle ──► (provider)  ──► cloud sandbox
                                                      │
                                              tobi-agentd (inside sandbox, optional but preferred)
```

- `SandboxLauncher` (existing seam) keeps meaning "spawn a supervised process"; `LocalProvider` adapts it to the provider interface so the agent loop has **one** execution path.
- Core tools (`read_file`, `apply_patch`, `grep`, `glob`, `archive`) stay pure Python and route through the `Sandbox` handle.

### 3.1 Package layout

```
packages/tobi-sandbox-sdk/    # types, capabilities, provider base class, stdio host, contract tests
packages/tobi-harness/        # SandboxRegistry, LocalProvider, ExternalProvider client, sandbox.* RPC
packages/tobi-agentd/         # in-sandbox daemon (stdlib-only Python zipapp)
plugins/sandbox-fake/         # in-memory/tmpdir provider for tests
plugins/sandbox-instabox/     # first real provider
```

## 4. Provider Interface

Defined as Python `Protocol`s in `tobi-sandbox-sdk`; the canonical definition is the wire protocol in [§6](#6-provider-wire-protocol-sandboxprovider1).

```python
class SandboxProvider(Protocol):
    name: str
    async def capabilities(self) -> SandboxCapabilities: ...
    async def create(self, spec: SandboxSpec) -> SandboxInfo: ...
    async def attach(self, sandbox_id: str) -> SandboxInfo: ...
    async def list(self, *, labels: dict[str, str] | None = None) -> list[SandboxInfo]: ...
    async def destroy(self, sandbox_id: str) -> None: ...
    async def suspend(self, sandbox_id: str) -> None: ...
    async def resume(self, sandbox_id: str) -> SandboxInfo: ...
    async def stop(self, sandbox_id: str) -> None: ...
    async def start(self, sandbox_id: str) -> SandboxInfo: ...
    # optional, gated by capabilities
    async def snapshot(self, sandbox_id: str, name: str) -> SnapshotRef: ...
    async def restore(self, sandbox_id: str, snapshot: SnapshotRef) -> None: ...
    async def fork(self, sandbox_id: str, count: int) -> list[SandboxInfo]: ...
    async def set_network_policy(self, sandbox_id: str, policy: NetworkPolicy) -> None: ...
    async def keepalive(self, sandbox_id: str, ttl_s: int) -> None: ...   # activity lease
    async def usage(self, sandbox_id: str | None) -> UsageReport: ...

    # primitive data plane (fallback when tobi-agentd is not used)
    async def exec(self, sandbox_id: str, req: ExecRequest) -> AsyncIterator[ExecEvent]: ...
    async def read_file(self, sandbox_id: str, path: str) -> bytes: ...
    async def write_file(self, sandbox_id: str, path: str, data: bytes, mode: int | None = None) -> None: ...
    async def open_channel(self, sandbox_id: str, argv: list[str]) -> Channel: ...  # bidirectional byte stream
```

`open_channel` is the single primitive `tobi-agentd` needs: a bidirectional byte stream to a process started inside the sandbox ([§7](#7-tobi-agentd)).

### 4.1 `SandboxSpec`

Describes intent, not platform parameters.

| Field | Meaning |
|---|---|
| `image` | Provider-resolved reference: template name, snapshot ref, or OCI image (provider decides what it supports; see `capabilities.image_kinds`). |
| `resources` | `{vcpus, mem_mib, disk_gib}`; rejected if the plan does not allow it. |
| `network` | `{outbound: "open" \| "restricted", allow_domains[], allow_cidrs[]}` |
| `env` | Plain environment variables (non-secret). |
| `secrets` | Secret **references** (names), never values. Delivery semantics depend on `capabilities.secrets`. |
| `workspace` | `WorkspaceMode` and source (see [§9](#9-workspace-modes)). |
| `idle_timeout_s`, `max_run_s`, `delete_after_s` | Lifecycle bounds; provider clamps/rejects per plan. |
| `labels` | Always includes `tobi_thread_id`, `tobi_server_id` for orphan reclamation. MUST NOT contain secrets. |
| `provider_extra` | Opaque dict forwarded to the provider (e.g. `{"org": "org_…"}`). |

### 4.2 `SandboxCapabilities`

Providers MUST report what they actually support; the harness degrades explicitly instead of assuming a lowest common denominator.

| Capability | Type | Used for |
|---|---|---|
| `image_kinds` | set of `template`, `snapshot`, `oci` | `SandboxSpec.image` validation |
| `exec_streaming` | bool | live tool output |
| `exec_max_seconds` | int \| null | long commands must use agentd or background jobs |
| `exec_argv` | bool | shell-free execution |
| `pty` | bool | interactive terminals |
| `channel` | bool | whether `open_channel` (and thus agentd) is available |
| `suspend` / `suspend_preserves_processes` | bool | pause semantics (memory preserved vs disk only) |
| `snapshot`, `restore_in_place`, `fork` | bool | checkpoints / parallel subagents |
| `network_policy` | `none` \| `on_off` \| `per_domain` | `Sandbox Auto` egress enforcement |
| `network_policy_live` | bool | can the policy change on a running sandbox without restart |
| `secrets` | `none` \| `env` \| `https_header_proxy` | what "secret reference" can mean |
| `activity_lease` | bool | keep-alive during long model waits |
| `idle_semantics` | enum | whether network wait counts as activity |
| `wake_cooldown` | bool | runtime-cap pause may forbid immediate wake |
| `ports` | `none` \| `public` \| `private` \| `both` | port exposure |
| `async_operations` | bool | lifecycle calls complete asynchronously (provider hides polling) |
| `metrics` | `none` \| `poll` \| `stream` | provider-side resource metrics ([§5.4](#54-live-resource-metrics)) |
| `metrics_interval_s` | int \| null | native sampling period of the provider (agentd can be finer) |
| `configurable` | set of `resources`, `disk_grow`, `idle_timeout`, `max_run`, `network`, `delete_after` | which runtime settings can change ([§5.5](#55-runtime-configuration)) |
| `resize_mode` | `none` \| `requires_stop` \| `live` | whether vCPU/memory changes need a stop/start |
| `disk_grow_mode` | `none` \| `requires_stop` \| `live` | disk growth behavior |

Degradation rules (normative):

- No `snapshot`/`restore_in_place` → `turn.rollback` uses the Git checkpoint path only.
- `network_policy` below `per_domain` → UI MUST NOT claim domain-level egress control; `Sandbox Auto` shows the actual guarantee ("all outbound open" or "all blocked").
- No `channel` → agentd unavailable; the harness falls back to primitive `exec`/`read_file`/`write_file` and warns that batch tools (`grep`, `glob`) will be slow.

## 5. App-Server Integration

### 5.1 `thread.create`

Extended with an optional immutable binding:

```jsonc
{
  "workspace_root": "sandbox:instabox/m_abc:/data/home/proj",   // WorkspaceRef
  "sandbox": {
    "provider": "instabox",
    "sandbox_id": "m_abc",          // attach to existing; OR
    "spec": { /* SandboxSpec */ }   // create new
  }
}
```

The server freezes `{provider, sandbox_id, capabilities_digest}` into the `Thread` snapshot next to `frozen_toolset_digest`. `thread.configure` rejects any change (`-32006`).

### 5.2 New RPC methods (management plane)

| Method | Purpose |
|---|---|
| `sandbox.providers` | List loaded providers, versions, capabilities, health. |
| `sandbox.list` | List sandboxes (optionally by label / thread). |
| `sandbox.get` | State, spec, deadlines (`delete_at`, `cooldown_until`). |
| `sandbox.suspend` / `resume` / `stop` / `start` / `destroy` | Lifecycle (refused for sandboxes bound to a running turn unless explicit). |
| `sandbox.snapshot` / `restore` / `fork` | Capability-gated. |
| `sandbox.network.set` | Replace network policy (goes through approval, see [§8](#8-security-model-mapping)). |
| `sandbox.usage` | Usage and cost with honest `pricing_source`. |
| `sandbox.reap` | Reclaim orphaned sandboxes labeled by this server. |
| `sandbox.metrics.get` / `subscribe` / `unsubscribe` | Live resource metrics ([§5.4](#54-live-resource-metrics)). |
| `sandbox.configure.plan` / `apply` | Preview and apply runtime configuration ([§5.5](#55-runtime-configuration)). |

These are for UI/CLI management. The agent itself never calls them; it uses the frozen core tools.

### 5.3 Events

New item `SandboxStateItem` in the thread stream: `creating`, `ready`, `suspended`, `resuming`, `lost`, `deleting`, with reason (`idle`, `max_run`, `user`, `provider_error`) and deadlines. Replayable via `seq_id` like other items.

### 5.4 Live resource metrics

Goal: while a thread runs in a sandbox, the user can watch CPU, memory, disk, network and top processes in real time (Desktop panel, CLI `/sandbox`, Remote-Control).

**Data model** (`SandboxMetrics`):

| Field | Notes |
|---|---|
| `ts` | RFC 3339 UTC |
| `source` | `agentd` \| `provider` (always reported, so the UI can show granularity) |
| `cpu` | `{percent, per_core[]?, load1/5/15?, vcpus}` |
| `mem` | `{used_mib, total_mib, available_mib, swap_used_mib?}` |
| `disk` | list of `{mount, used_gib, total_gib}` (e.g. `/`, `/data`); includes a `near_full` flag |
| `net` | `{rx_bytes_s, tx_bytes_s}` |
| `io` | `{read_bytes_s, write_bytes_s}` |
| `procs` | optional top-N `{pid, ppid, cmd, cpu_percent, mem_mib}` |
| `oom_kills` | counter if the platform reports it |

**Sources, in priority order**

1. **`tobi-agentd` sampler (preferred).** Reads `/proc` (`stat`, `meminfo`, `net/dev`, `diskstats`), `statvfs`, and process stats at a configurable 1–5 s interval and pushes samples over the existing channel. Stdlib-only, no extra cost per call, identical across providers.
2. **Provider-native metrics** when agentd is unavailable (InstaBox: ~30 s samples).
3. Neither → `metrics = none`; the UI shows "unavailable" and never fabricates numbers.

**RPC**

| Method | Purpose |
|---|---|
| `sandbox.metrics.get` | Latest sample (+ optional short history window). |
| `sandbox.metrics.subscribe` / `unsubscribe` | `{ sandbox_id, interval_s?, include_procs? }`; the server clamps the interval to what the source supports and replies with the effective interval and `source`. |

Samples are delivered as `SandboxMetricsItem` notifications. They are **ephemeral telemetry**: high frequency, kept in a bounded ring buffer on the server for reconnects, **not** appended to the canonical ledger and **never** injected into the prompt (KV-prefix stability). Sampling only runs while at least one client subscribes (plus a low-rate server-side sample for alerting).

**Alerts.** The server derives threshold events (`mem > 90%`, `disk near_full`, OOM kill, sustained CPU saturation) and surfaces them as `SandboxStateItem` warnings. These are the only metrics-derived items that enter the thread stream, and they are written as compact tail markers, not prefix content.

**Cost.** Metrics fetching never wakes a suspended sandbox; a suspended sandbox shows its last known sample and state.

### 5.5 Runtime configuration

Goal: let the user change a sandbox's settings from the UI. Settings differ greatly in side effects, so every change is classified and previewed before it is applied.

| Setting | Effect class | InstaBox |
|---|---|---|
| `network` policy | `live` | `PATCH` `networkPolicy`, effective immediately |
| `idle_timeout`, `max_run`, `delete_after` | `live` | `PATCH` / create-time fields; plan-bounded |
| Disk grow | `live` or `requires_restart` | online grow when supported; shrink needs restart |
| vCPU / memory | `requires_stop` | only while stopped, applied at next start; can fail with `no_capacity` |
| Template / image | `immutable` | not changeable; create a new sandbox (new thread) |

**Flow**

1. `sandbox.configure.plan { sandbox_id, changes }` → returns for each change its `effect` (`live` \| `requires_restart` \| `requires_stop` \| `immutable` \| `rejected`), what would be lost (running processes, memory state), estimated cost delta if known (`null` otherwise), plan limits (`allowed` values taken from the provider, e.g. the account's allowed specs), and whether an active turn blocks it.
2. `sandbox.configure.apply { sandbox_id, changes, plan_id }` → runs the plan after approval.

Rules:

- `live` changes may apply during a turn. Network widening is an approval-gated action. Narrowing is allowed without approval.
- `requires_stop` / `requires_restart` changes are refused while a `Turn` is running (`SANDBOX_BUSY`) and need explicit approval because they end all processes in the sandbox. The server applies them between turns, then waits for `ready` and re-attaches agentd (re-uploading if needed). Same sandbox identity and disks, so this does **not** violate the no-container-switching rule; the thread keeps its binding.
- Any applied change appends a compact **tail state marker** (like other `thread.configure` changes), so the model learns about e.g. new resource limits without rewriting the static prefix.
- The thread's frozen `sandbox` binding records `{provider, sandbox_id}` only; the *current* resources live in sandbox state, not in the frozen digest.
- Providers report what they accept via `capabilities.configurable`; unsupported fields are `rejected`, never silently ignored.
- Changing org/plan or provider is out of scope for a running thread.

UI sketch: a "Sandbox" panel with live gauges (CPU, memory, disk, network), a top-process list, lifecycle buttons, and an editable settings form whose Apply button shows the plan preview (what restarts, what is lost, cost delta).

### 5.6 Errors

| Code | Name | Meaning |
|---|---|---|
| `-32006` | `SANDBOX_SWITCH_FORBIDDEN` | (existing) |
| TBD | `SANDBOX_UNAVAILABLE` | Provider down / not signed in / sandbox lost. |
| TBD | `SANDBOX_CAPABILITY_MISSING` | Requested feature unsupported by provider. |
| TBD | `SANDBOX_QUOTA` | Plan limit, credit exhausted. Provider maps its codes here, preserving `retryable`. |
| TBD | `SANDBOX_COOLDOWN` | Wake denied until `cooldown_until`. |
| TBD | `SANDBOX_BUSY` | Change needs a stopped/idle sandbox but a turn is running. |

## 6. Provider Wire Protocol (`sandbox.provider/1`)

JSON-RPC 2.0 over stdio, newline-delimited UTF-8. The plugin process is the **server**; `tobi-app-server` is the client.

- Handshake: `initialize` → `{ protocol: "sandbox.provider/1", provider, version, capabilities }`.
- Every method in [§4](#4-provider-interface) maps 1:1 to `sandbox.<method>`.
- Streaming (`exec`, `open_channel`): server → client notifications `sandbox.exec.event` / `sandbox.channel.data` carrying a `stream_id`, with `sandbox.channel.write` / `sandbox.channel.close` in the other direction. Binary payloads are base64 in JSON frames.
- Providers MUST be cancel-safe: `$/cancel` of a request terminates the underlying operation and its process tree.
- Providers read credentials only via `secrets.get(name)` calls to the host, scoped to the provider's namespace (see [§10](#10-plugin-model)). Credentials never appear in logs, the ledger, or `ArchiveStore`.

### 6.1 Contract tests

`tobi-sandbox-sdk` ships a provider-agnostic conformance suite (create/exec/fs/kill-tree/suspend/idempotency/orphan labels/error mapping/capability honesty). A provider is only listed as **verified** if it passes. `sandbox-fake` is the reference implementation.

## 7. `tobi-agentd`

An in-sandbox daemon that gives every provider the same fast data plane.

- **Responsibility**: `exec` (streaming, process groups, `kill_tree`, background jobs that outlive a connection), `fs` (read/write/stat/list/remove, batch variants), `grep`, `glob`, `git` helpers, change detection for workspace sync, file watching, and the **metrics sampler** ([§5.4](#54-live-resource-metrics)) that reads `/proc` at 1–5 s intervals only while subscribed.
- **Protocol**: JSON-RPC 2.0 over the `Channel` returned by `provider.open_channel`. Handshake carries `agentd_version` and protocol version; mismatch triggers re-upload.
- **Distribution**: a single stdlib-only Python zipapp (`tobi-agentd.pyz`) uploaded on first connect and verified by SHA-256. Uses the sandbox's own Python (InstaBox's default template ships Python 3.13). Fallback for images without Python: install via `uv`, or a prebuilt static binary (future).
- **Fallback**: without agentd, the harness uses the provider's primitive `exec`/`read_file`/`write_file` and warns about degraded batch performance.
- **Why**: per-call provider latency dominates ([§11.2](#112-measurements)). A persistent channel amortizes it.

## 8. Security Model Mapping

| UI mode | Cloud sandbox meaning |
|---|---|
| Read-Only / Ask | Workspace read-only (agentd enforces path scope), network `restricted` with empty lists where supported. |
| Sandbox Auto | Workspace writable, `.git` read-only, egress governed by network policy; outbound beyond the allowlist pauses for `PendingApproval`. |
| Full Access | No in-sandbox restriction. The cloud VM is the isolation boundary; host machine is never touched. |

Cloud-specific rules:

1. The cloud boundary protects the **host**; the new risk is **data leaving the host**. Uploading workspace content, injecting secrets, and opening public ports are approval-gated actions (new `PendingApproval` kinds: `sandbox.upload`, `sandbox.secret`, `sandbox.publish_port`).
2. With `network_policy = per_domain` and `network_policy_live`, an approved domain is granted by replacing the policy on the running sandbox (no restart). Without those capabilities the UI states the real guarantee.
3. Secrets are references. Only `https_header_proxy`-style secrets are promised where the platform supports just that; database passwords or signing keys are **not** covered and the UI must say so.
4. Snapshots can contain credentials written to disk by tools; the UI warns before sharing/retaining them.

## 9. Workspace Modes

`workspace_root` generalizes to a `WorkspaceRef`: `local:<abs path>` or `sandbox:<provider>/<id>:<abs path>`.

| Mode | Source of truth | Phase |
|---|---|---|
| `remote-native` | Sandbox (git clone / snapshot) | 1 |
| `sync` (local Desktop + cloud exec) | Local; **explicit one-way** upload at thread start; per-turn change set returned as a patch the user approves before it is applied locally | 2 |
| `mount` (SSHFS/FUSE) | Either | Not planned (fragile on Windows) |

For `sync`, agentd detects changes via `git status` or content hashes. Directory pushes respect `.gitignore` semantics (tracked files; opt-in `--all`). Two-way sync is out of scope until conflict semantics are designed.

All Desktop access to a cloud workspace goes through `fs.*` / `git.*` RPC served by the server, preserving the pure-RPC frontend invariant.

## 10. Plugin Model

### 10.1 Manifest

```toml
[plugin]
id = "tobi-sandbox-instabox"
kind = "sandbox-provider"        # distinct from python / mcp plugins
api_version = "sandbox.provider/1"

[sandbox]
provider = "instabox"
entry = "tobi_sandbox_instabox:InstaBoxProvider"      # Python import path of a SandboxProvider subclass
network_egress = ["api.instabox.sh"]                  # declared and shown at install
secrets = ["INSTABOX_API_KEY"]                        # namespaced credentials requested
```

There is deliberately **no `command` field**. The manifest names a Python entry point; the harness itself launches the provider as `python -m tobi_sandbox_sdk.host <entry>` through `tobi_harness.sandbox.subproc`. A plugin cannot ask the harness to run an arbitrary executable.

### 10.2 What a provider can and cannot do

| Can | Cannot |
|---|---|
| Implement `sandbox.provider/1` methods | Register tools, slash commands, hooks, `ContextEngine`, `CostModel`, `GoalSignalProvider` |
| Read its own namespaced credentials | Read the ledger, memory, `AGENTS.md`, other plugins' state |
| Report capabilities, usage | Change thread configuration or approvals |

### 10.3 Enforcement

Providers are **Python-only and out-of-process** (decisions D1, D2):

- Authors write a normal Python `SandboxProvider` subclass against `tobi-sandbox-sdk`. The SDK host runs it in a dedicated subprocess that talks to `tobi-app-server` only through `sandbox.provider/1` over stdio. The provider has no handle to the kernel, ledger, memory, or other plugins, and a crash or hang in it cannot corrupt the server.
- The harness always launches the host itself (see the manifest above), so the plugin format cannot smuggle in a foreign executable. The wire protocol is an internal contract between the SDK host and the harness; it is documented for maintainers and contract tests, not offered as a public multi-language plugin API.
- **Built-in and third-party providers use the identical path**, including `sandbox-instabox`. There is no in-process loading mode.

**What this does and does not guarantee** (honest limits):

| Concern | Status |
|---|---|
| Provider can touch kernel internals / ledger | Prevented by process isolation |
| Provider registers tools, hooks, engines | Prevented: the SDK exposes no such API |
| Arbitrary executable launched via the manifest | Prevented: no `command` field |
| Closed-source or obfuscated code inside a Python package | **Not prevented by language choice.** A wheel can ship compiled extensions, bytecode-only modules, or obfuscated source. |
| The provider process misusing the credentials and network it legitimately has | Mitigated by **provider confinement** ([§10.5](#105-provider-confinement)): launched under the local sandbox with an exact-host egress allowlist. Strength depends on the OS tier. |

Supply-chain controls to apply at install time:

1. Prefer pure-Python distributions (`py3-none-any` wheels); warn prominently on native extensions or `.pyc`-only packages.
2. Show declared `network_egress` and `secrets` and require user confirmation.
3. Pin the installed wheel by hash and re-verify at load.
4. License check: Apache-2.0-compatible only for anything bundled in this repo.
5. A `verified` badge only for providers that pass the contract suite and whose source is public.
6. Credentials are delivered per provider namespace and are never logged or archived.

### 10.4 Lifecycle

Loaded at server start; hot-installed providers apply to **new threads only**. Provider subprocess crash → affected sandboxes become `lost` in the UI and the server restarts the provider; running threads get `SANDBOX_UNAVAILABLE` rather than being re-bound.

### 10.5 Provider confinement

Provider subprocesses are launched through `tobi_harness.sandbox.subproc` **and** the platform `SandboxLauncher`, under a dedicated `ProviderSandboxPolicy`. It is independent of any thread's `SandboxPolicy` / UI mode and is always on, even for `Full Access` threads, because it protects the host from the plugin rather than the workspace from the agent.

Policy (derived from the manifest, confirmed by the user at install, and re-confirmed whenever it changes on update):

| Resource | Rule |
|---|---|
| Filesystem | Read-only Python environment; read/write only to the provider's own state directory. No access to `~/.tobi`, workspaces, SSH keys, or other plugins. |
| Network | Direct sockets denied. Outbound only through a host-run egress proxy that allows the manifest's `network_egress` **exact hostnames** (no wildcards, no bare IPs by default). The proxy is itself a harness component. |
| Credentials | **No credential broker (decided not to build).** The provider receives only its own namespaced credentials (e.g. `INSTABOX_API_KEY`) via the host `secrets.get` call and holds them in process memory. Containment relies on the filesystem and egress confinement above, which bound where a leaked credential or relayed data can be sent. Credentials are never logged, archived, or passed to other plugins. |
| Processes | Provider and children in one process tree / Job Object; killed on server shutdown, crash, or turn cancel. |
| Resources | CPU / memory / open-file limits where the platform supports them. |

This directly limits a closed or compromised provider: since it relays workspace bytes, the egress allowlist bounds where they can go to the declared platform hosts only. Because the provider can still read its own API key, the allowlist is the main control.

**Enforcement tiers**, reported by `sandbox.providers` and `doctor.check`:

| Tier | Platform status (see ARCHITECTURE.md §6.2) |
|---|---|
| `strict` | Filesystem and network confined: Linux `bwrap` (private netns plus proxy socket), macOS Seatbelt (loopback proxy port only). |
| `best_effort` | Partial: e.g. Windows Write-Restricted Token limits **writes only**; reads and network are not confined. AppContainer or firewall-based confinement needs its own design. |
| `none` | No confinement available. |

Policy: a non-`verified` provider is **not loaded** unless the tier is `strict`, or the user explicitly accepts the weaker tier for that provider. The UI always shows the active tier.

Dependencies and limits:

- Requires the Phase 3 `SandboxLauncher` implementations; until then every provider runs at tier `none` and the UI says so.
- The egress proxy only filters destinations (hostname allowlist, `CONNECT` tunneling for SSH-based channels); it does not inspect or modify TLS traffic or inject credentials.
- Confinement bounds *where* data can go, not what an allowed platform does with it.

## 11. InstaBox Provider

Based on the official docs (`https://instabox.sh/docs`, OpenAPI at `https://api.instabox.sh/v1/openapi.json`) and live measurements on 2026-12-12.

### 11.1 Mapping

| Tobi | InstaBox |
|---|---|
| `create` | `POST /v1/machines` (`Idempotency-Key` required). Returns `202` + operation; provider polls `GET /v1/operations/{id}` until `succeeded`/`failed`. |
| `destroy` | `DELETE /v1/machines/{id}` with `Idempotency-Key` and `X-Confirm-Delete: <id>`. |
| `suspend` / `resume` | `POST …/suspend`, `…/resume` (preserves running programs and memory). `wake` for idle-suspended boxes. |
| `stop` / `start` | `POST …/stop`, `…/start` (ends processes, keeps disks). |
| `exec` | `POST …/exec` with `cmd` (`bash -lc`) or `argv` (no shell); `Accept: text/event-stream` for streaming. Default timeout 60 s, max 600 s. Output is UTF-8 text; non-streamed output is truncated at 1 MiB per stream. |
| `read_file` / `write_file` | `GET …/files/content`, `PUT …/files?path=` (raw bytes, up to 5 GiB, SHA-256 checked). |
| `open_channel` | **SSH stdio** to a process in the box (see measurements). WebSocket `…/terminal` (PTY) is an alternative to evaluate. |
| `snapshot` / `restore` | `POST …/snapshots`, `POST …/restore` (in place). Snapshots hold disks only. |
| `fork` | `POST …/fork` (server-side disk copy, up to 5 per call, memory not copied; source must not be suspended). |
| `set_network_policy` | `PATCH /v1/machines/{id}` `networkPolicy` (`outbound: open\|restricted`, `allowDomains`, `allowCidrs`); live on running boxes; Linux only. |
| `keepalive` | `PUT …/activity-leases/{leaseID}` (bounded keep-awake). |
| `usage` | `GET /v1/machines/{id}/usage`, `GET /v1/usage`. |
| `metrics` (provider-native) | `GET …/metrics` (CPU, memory, network, disk I/O; one sample per 30 s), `GET …/disk` (fullness with near-full warning), `GET …/processes` (live or last seen). `metrics = poll`, `metrics_interval_s = 30`. |
| `configure` | `PATCH /v1/machines/{id}`: rename, idle pause, metadata, `networkPolicy`; vCPU/memory/disk resize **only while stopped** (applied on next start; may fail `no_capacity` / `host_unavailable`); online disk grow where the image allows; allowed sizes come from the account (`allowedSpecs`). `resize_mode = requires_stop`. |
| Secrets | Org Secrets selected per box; the box only sees placeholders and an outbound proxy substitutes them for allowed HTTPS hosts (`secrets = https_header_proxy`). |
| Labels | `meta` key/values at create (`tobi_thread_id`, …). |

Provider config (via `provider_extra` / plugin settings): `org` (workspace id; the CLI defaults to the personal org, **a Pro workspace requires explicitly selecting it**), `template`, `api_base`.

### 11.2 Measurements

Measured with CLI 0.8.595 on a Windows client against the personal (free-tier) org, `agent-browser` template, 4 vCPU / 8 GiB:

| Probe | Result |
|---|---|
| Sandbox guest | Debian, Python 3.13.5, git, uv, rg preinstalled; non-root user |
| `exec` argv mode | No shell expansion (`$HOME` literal), matches docs |
| `exec --stream` | Incremental output works |
| Single `exec` call latency | ~3.1–5.6 s (5 samples: 3.8, 3.4, 5.6, 3.1, 3.2 s, includes CLI startup) |
| Persistent SSH stdio channel | ~6 s to establish; then **375–395 ms** round trip (20 samples, median 385 ms) |
| Network policy | New sandbox had none (outbound open) |

Implication: per-call `exec` is far too slow as the main path; a persistent channel is ~9× faster per message. Numbers include the client's CLI process overhead and network distance; the HTTP provider should re-measure with a direct `httpx` client and SSH library before fixing targets.

### 11.3 Known limits to surface honestly

- Idle detection does not count network waits (e.g. waiting for a model API); use `keepalive` during turns.
- A runtime-cap pause blocks wake during a cooldown (`409 machine_cooldown`, `cooldownUntil`); surface it as `SANDBOX_COOLDOWN`.
- `max_run` limits are plan-dependent; read the box's returned `maxRunMinutes` rather than hard-coding (the free personal-org box measured 120 min).
- Secrets cover HTTPS header credentials only.
- `exec` is capped at 600 s and returns when the command exits even if background processes remain; long work uses agentd or `exec --background` jobs.
- Provider MUST send `Idempotency-Key` on lifecycle calls and `X-Confirm-Delete` on deletes.
- Templates are VM images, not containers; custom environments are snapshots (including `snapshot import` of an OCI image) or setup scripts.

### 11.4 Verification plan

1. Re-run the measurements against the Pro workspace and with a direct HTTP/SSH client.
   - Also verify the exact schema and freshness of `…/metrics`, whether `…/disk` / `…/processes` wake an idle-suspended box, and which resize paths the Pro plan allows (`allowedSpecs`).
2. Evaluate `…/terminal` WebSocket vs SSH as the `open_channel` transport (latency, reconnect behavior, Windows friendliness).
3. Confirm `restore` and `fork` semantics for Tobi's rollback and parallel-subagent use.
4. Confirm that `networkPolicy` changes apply to existing connections.

## 12. Open Decisions

**D1 — Resolved: providers are Python-only.** Authors write a Python `SandboxProvider` subclass; the harness launches the SDK host itself (manifest has an `entry`, not a `command`). The wire protocol is internal, not a public multi-language API. Rejected: arbitrary-language providers (they make shipping a closed binary trivial). Note that the language restriction alone does not prevent closed-source Python; see [§10.3](#103-enforcement) for the actual guarantees and install-time controls.

**D2 — Resolved: always out-of-process.** Built-in and third-party providers use the same path; no in-process loading mode. Rejected: in-process trusted loading (two code paths, weaker isolation).

**D3 — `tobi-agentd` channel transport for InstaBox:** SSH stdio (measured, works) vs `…/terminal` WebSocket vs `port-forward`. Proposed: SSH stdio first, evaluate WebSocket in [§11.4](#114-verification-plan).

**D4 — Error code numbers** for the new `SANDBOX_*` errors.

**D5 — Resolved: provider confinement without a credential broker.** Provider processes are confined by the local sandbox plus a hostname-allowlist egress proxy, with tiered enforcement; unverified providers are refused below `strict` unless the user opts in. A credential broker (host-side header injection) is **not** built: it needs TLS interception, and comparable tools do not do it. Open: Windows confinement design (AppContainer vs firewall rules).

## 13. Implementation Order

1. `tobi-sandbox-sdk`: types, capabilities, stdio host, contract tests.
2. `sandbox-fake` + `LocalProvider`; registry, manifest loader (`kind = "sandbox-provider"`).
3. `sandbox.*` RPC, `thread.create` binding, `SandboxStateItem`; update ARCHITECTURE.md and PROTOCOL.md.
4. `sandbox-instabox` using primitive `exec`/fs.
5. `tobi-agentd` + `remote-native` workspaces.
6. `sync` workspace mode.
7. Second provider, then revisit the abstraction.
