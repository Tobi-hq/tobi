# Tobi Architecture

> **Language:** English · [简体中文](docs/zh-CN/ARCHITECTURE.md)

**Tobi** (*Black-eared Kite* / 黑耳鸢 · `github.com/tobi-hq/tobi`) is an agent harness and desktop/CLI workbench built around a Python microkernel, a bidirectional JSON-RPC 2.0 app server (`tobi-app-server`), Codex-style sandboxed execution, and the built-in `CompactContextEngine`.

Related documents:
- [README.md](README.md) — Project overview and quick start
- [AGENTS.md](AGENTS.md) — Repository invariants and contributor rules
- [docs/PROTOCOL.md](docs/PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 transport, thread/item schemas, and workspace RPCs
- [docs/PLUGINS.md](docs/PLUGINS.md) — Unified plugin manifest, `tobi-plugin-sdk`, `tobi-plugin-host`, `SandboxSession`, Frontend UI, and federated Git Marketplace
- [docs/AUTOMATIONS.md](docs/AUTOMATIONS.md) — Scheduled & manual automations, Review Inbox, `.tobi/automations/*.toml` trust pinning, and OS background daemon
- [docs/BROWSER.md](docs/BROWSER.md) — Embedded Electron `WebContentsView` + pure-Python headless CDP browser automation, reverse client RPCs, and origin security
- [docs/COMMANDS.md](docs/COMMANDS.md) — Claude Code-compatible CLI flags, slash commands, and universal Command Registry
- [LICENSE](LICENSE) / [NOTICE](NOTICE) / [CREDITS.md](CREDITS.md) — Apache-2.0 license, third-party notices, and open-source acknowledgments

---

## 1. System Overview & Pure-RPC Topology

Tobi separates the **runtime microkernel** (`tobi-app-server` in Python) from all **presentation clients** (`Tobi Desktop`, `tobi` CLI, and Remote-Control Web/mobile clients).

**Core boundary invariant:** `apps/desktop` (`Tobi Desktop`, Electron + React) is a **pure RPC client**. It **never** reads workspace files, runs `git`, or reads archived step logs via Node `fs` or Electron IPC. Every workspace listing, file read, diff, step expansion, and rollback passes through `tobi-app-server`, guaranteeing that local desktop sessions and Remote-Control sessions behave identically.

```mermaid
flowchart LR
    subgraph Clients["Pure RPC & External ADE Clients"]
        Desktop["apps/desktop\nTobi Desktop (Electron + React)"]
        CLI["packages/tobi-cli\n`tobi` CLI / Interactive TUI\n(Python & Native C++)"]
        Remote["Remote-Control / Web\n(SSH / Tailscale / Tunnel)"]
        ADE["External ADEs\n(Zed, JetBrains, Neovim, etc.)"]
    end

    subgraph Transport["Bidirectional JSON-RPC 2.0"]
        WS["HTTP + WebSocket\n(127.0.0.1 Shared Server + Pairing Token)"]
        Stdio["stdio JSONL\n(Headless / CI / --isolated)"]
        ACPStdio["ACP JSON-RPC 2.0\n(stdio)"]
    end

    subgraph Server["packages/tobi-harness"]
        RPC["tobi-app-server Router & Sequencer\n(seq_id, PendingApproval, Multi-Client Fanout)"]
        ACPAdapter["`tobi acp`\nThin ACP Adapter"]
        Kernel["Python Microkernel (>= 3.11, asyncio)\nPluginScope (AsyncExitStack) + Hook Waterfall"]
    end

    subgraph Seams["Service Seams & packages/tobi-core"]
        CE["ContextEngine\n(Built-in: CompactContextEngine)"]
        GSP["GoalSignalProvider\n(Plan / Subagent / UI)"]
        CM["CostModel & ModelCapabilityProfile"]
        Tools["ToolRegistry & Pure-Python Core Tools\n(read_file, apply_patch, grep, glob, archive)"]
        Sandbox["SandboxBackend & SandboxSession\n(exec, fs, git, checkpoint, lifecycle)"]
        Stores["SessionStore (SQLite) & ArchiveStore\n(~/.tobi/sessions/<id>/steps/step_<N>.txt)"]
    end

    subgraph Plugins["Extensions"]
        PluginHost["tobi-plugin-host (Shared Plugin Env)\nStable Tier: Backend, Sandbox, UI & tobi-plugin-sdk v1"]
        PyPlugins["Kernel Tier Python Plugins\n(PluginScope, entry_points / ~/.tobi/plugins/)"]
        MCP["MCP Servers\n(Official Python SDK)"]
    end

    Desktop --> WS
    Remote --> WS
    CLI --> Stdio
    CLI --> WS
    ADE --> ACPStdio
    WS --> RPC
    Stdio --> RPC
    ACPStdio --> ACPAdapter
    RPC --> Kernel
    ACPAdapter --> Kernel
    Kernel --> CE
    Kernel --> GSP
    Kernel --> CM
    Kernel --> Tools
    Kernel --> Sandbox
    Kernel --> Stores
    Kernel <-->|"Plugin Wire Protocol v1"| PluginHost
    PluginHost --> Sandbox
    PluginHost --> Tools
    PyPlugins --> Kernel
    MCP --> Tools
```

### 1.1 Dual-Protocol, Single-Kernel Boundary (Native RPC vs. `tobi acp`)

Tobi exposes **two wire protocols over one shared `tobi-harness` microkernel**—never duplicating agent loops, `ContextEngine` logic, or tool runtimes:

- **Primary Protocol (`tobi-app-server`)**: Remains the canonical, feature-complete transport for `Tobi Desktop`, `tobi` CLI, and Remote-Control. Only `tobi-app-server` exposes the full native surface: SQLite-persisted monotonic `seq_id` replay, concurrent multi-client `thread.attach`, `FoldedSegmentItem` click-to-expand via `archive.get`, live `TelemetryItem` cost/TTL HUDs, and `worktree.*` management (see [docs/PROTOCOL.md](docs/PROTOCOL.md)).
- **ACP Adapter (`tobi acp`)**: A thin **Agent Client Protocol (ACP)** JSON-RPC 2.0 adapter over `stdio` allowing external ADEs (Zed, JetBrains, Neovim, etc.) to drive the exact same `tobi-harness` kernel, SQLite `SessionStore`, `CompactContextEngine`, and Codex-style 3-tier security invariants.
  - **Host Capability Delegation**: When an ADE advertises `fs/*` or `terminal/*` capabilities during ACP `initialize`, `tobi acp` delegates file reads/edits and terminal commands to the host ADE—capturing unsaved editor buffers and native inline diffs—while falling back seamlessly to Tobi's pure-Python core tools (`read_file`, `apply_patch`, `grep`, `glob`, `archive`) and strictly enforcing `SandboxPolicy`.
  - **Future ACP Client Mode**: In a later phase, `Tobi Desktop` may optionally act as an **ACP Client** to mount external third-party ACP agents alongside Tobi's native `tobi-app-server` sessions.

---

## 2. Monorepo Layout & Language Split

Tobi keeps the Python runtime strictly independent of Node.js and Electron so Python contributors can develop, test, and benchmark the harness with zero frontend toolchain setup.

```text
tobi/
├── ARCHITECTURE.md                 # This document
├── AGENTS.md                       # Hard invariants & contributor guidelines
├── README.md
├── LICENSE
├── NOTICE
├── CREDITS.md
├── docs/
│   ├── AUTOMATIONS.md              # Automations scheduler, Review Inbox, repo trust & OS daemon spec
│   ├── BROWSER.md                  # Embedded WebContentsView & headless CDP browser automation spec
│   ├── COMMANDS.md                 # Claude Code-compatible CLI & slash command reference
│   ├── PLUGINS.md                  # Plugin, SandboxSession, Frontend UI & Git Marketplace spec
│   └── PROTOCOL.md                 # Bidirectional JSON-RPC 2.0 specification
├── packages/
│   ├── tobi-core/                  # Pure Python >= 3.11 core: Service Seam Protocols,
│   │                               # CompactContextEngine, CostModel, TurnMeta,
│   │                               # ModelCapabilityProfile, hook & plugin primitives
│   ├── tobi-harness/               # Python >= 3.11 runtime: tobi-app-server, SQLite
│   │                               # SessionStore, ArchiveStore, ToolRegistry,
│   │                               # SandboxLauncher, pure-Python core tools, MCP host
│   ├── tobi-plugin-sdk/            # Thin versioned Python SDK (plugin_api v1)
│   │                               # for Stable Tier community plugins in tobi-plugin-host
│   └── tobi-cli/                   # `tobi` CLI entrypoint (headless `-p`, TUI, `serve`,
│                                   # `attach`, `remote-control`, `doctor`; see docs/COMMANDS.md)
├── apps/
│   └── desktop/                    # Tobi Desktop (Electron + React + Vite + Tailwind,
│                                   # npm @tobi-hq/desktop) — pure RPC client
└── plugins/
    ├── plan-mode/                  # Native Python plugin: structured plans -> GoalSignalProvider
    ├── subagent/                   # Native Python plugin: isolated subagent runs -> summaries
    ├── golden-v1/                  # Plugin SDK conformance fixtures
    └── tui-native-cpp/             # Optional zero-dependency C++20 native terminal UI (WS + stdio)
```

### Runtime & Toolchain Standards
- **Python packages (`tobi-core`, `tobi-harness`, `tobi-cli`)**: Python `>= 3.11`, `asyncio`, `pydantic` v2, `ruff`, `pytest`. Zero Node/Electron dependencies required to run or test Python packages.
- **Desktop (`apps/desktop`)**: Electron + React + TypeScript (`@tobi-hq/*`). Communicates strictly over JSON-RPC 2.0 HTTP+WebSocket (attaching to the shared local server via `~/.tobi/run/server.json` or remote URL, with `stdio` spawn fallback) with `tobi-app-server`.

---

## 3. Python Microkernel, Service Seams & Plugin Architecture

### 3.1 Python `Protocol` Service Seams (`packages/tobi-core`)

Rather than hardcoding one context manager, pricing formula, or sandbox backend into the agent loop, `tobi-core` defines structural `typing.Protocol` interfaces:

| Service Seam (`Protocol`) | Responsibility | Default Implementation |
|---|---|---|
| `ContextEngine` | Maintains append-only turn ledger, builds rendered prompt views (`render()`), executes compaction, reports telemetry | Built-in `CompactContextEngine` |
| `GoalSignalProvider` | Emits segment boundary, status, and pin hints (`done` / `active` / `abandoned`, pinned segments) into the `ContextEngine` | Composite provider merging Plan Mode, Subagents, and UI pin/compact events |
| `CostModel` | Computes turn dollar cost, cache hit savings, recompute penalty $D$, cliff risk, and TTL expiration state | `CloudApiCostModel` + `PricingResolver` (5-tier waterfall) |
| `ModelCapabilityProfile` | Declares provider caching semantics (`anthropic_ephemeral`, `openai_auto`, `vllm_prefill`), context window, and structured-output capabilities | `FrontierCloudProfile`, `MidtierFastProfile`, `LocalVllmProfile` |
| `ProviderTransport` | Speaks native LLM wire protocols directly without opaque proxy wrappers stripping KV or reasoning metadata | `OpenAIResponsesTransport`, `AnthropicMessagesTransport`, `OpenAIChatTransport`, `GeminiTransport` |
| `ToolRegistry` | Registers frozen per-thread tool schemas and dispatches tool invocations through the pre/post hook waterfall | Built-in pure-Python core tools + thread-frozen MCP & plugin tools |
| `SandboxBackend` / `SandboxSession` *(evolves `SandboxLauncher`)* | Provisions frozen per-thread execution environments (`exec`, `fs`, `git`, `checkpoint`, `lifecycle`) across local OS, containers, and remote/cloud sandboxes | Platform OS launchers (`bwrap`, `sandbox-exec`, Windows Write-Restricted Token) + plugin-backed containers/cloud VMs |
| `ArchiveStore` | Persists full raw step observations before folding and serves `archive.get` expansions | File-backed store at `~/.tobi/sessions/<id>/steps/step_<N>.txt` |
| `SessionStore` | Persists `Thread`, `Turn`, monotonic `seq_id` `Item` logs, and `PendingApproval` state | SQLite WAL store in `~/.tobi/state.sqlite` |

### 3.2 `PluginScope` & Reversible Lifecycle

Every native plugin exposes a single async registration entrypoint:

```python
async def apply(ctx: PluginContext) -> None:
    ...
```

`PluginContext` wraps a `PluginScope` backed by `contextlib.AsyncExitStack`. Whenever a plugin registers a hook middleware, a `GoalSignalProvider`, a tool provider, or an external MCP client connection, the registration returns an async/sync cleanup handle pushed onto the scope's `AsyncExitStack`. Unloading a plugin, closing a thread, or recovering from a failed plugin load unwinds the stack in LIFO order—preventing dangling subprocesses, leaked file descriptors, or stale hooks.

### 3.3 Hook Middleware Waterfall

The microkernel routes tool calls and LLM requests through an ordered async middleware waterfall:

1. **`tools/pre-execute`**: Inspects `(thread, turn, tool_name, args)`, enforces `SandboxPolicy` / `ApprovalPolicy` (`PendingApproval`), normalizes paths, and can rewrite or block execution.
2. **`llm/before-request`**: Invokes `ContextEngine.render()`, applies `ModelCapabilityProfile` provider caching annotations (e.g., Anthropic `cache_control` breakpoints), validates preflight context budget, and freezes message structure for KV stability.
3. **`llm/after-response`**: Records authoritative server token usage (`prompt_tokens`, `cached_tokens`, `cache_write_tokens`, `completion_tokens`), updates `CostModel` TTL timestamps (`last_llm_call_ts`), emits `TelemetryItem` deltas, and notifies `ContextEngine.on_turn()`.

### 3.4 Plugin Tiers, Frontend Extensions & Federated Marketplace

Tobi organizes extensions under one unified Python-first package manifest (`tobi-plugin.toml`, see [docs/PLUGINS.md](docs/PLUGINS.md)) across four orthogonal capability slices (`backend`, `sandbox`, `frontend`, `skills`) while maintaining clear isolation boundaries:

- **Stable Tier (`tobi-plugin-host` + `tobi-plugin-sdk` v1, ~95% of plugins)**: Community Backend, Sandbox, Frontend UI, and Skill plugins run out-of-process inside a single shared `tobi-plugin-host` worker using one shared plugin environment (`~/.tobi/plugin-env/`). Plugins import only the thin, Pydantic-based `tobi-plugin-sdk` over an additive-only JSON-RPC wire protocol (`plugin_api = "1"`), keeping core dependency upgrades and refactoring non-breaking across releases.
- **Kernel Tier (`PluginScope`, ~5% of plugins)**: In-process Python packages (`entry_points` / `~/.tobi/plugins/`) reserved strictly for deep microkernel seams (`ContextEngine`, `GoalSignalProvider`, `CostModel`, `ModelCapabilityProfile`, `ProviderTransport`, or synchronous `llm/*` hooks) such as `plugins/plan-mode` and `plugins/subagent`.
- **MCP Servers (Official Python SDK)**: Out-of-process stdio/SSE/Streamable-HTTP tool and resource servers isolated from the microkernel.
- **Frontend UI Plugins (Two Coexisting Layers)**:
  1. **Declarative UI (`PluginUiTree` v1)**: Pure-Python view handlers mapped to fixed host slots (`inspector_tab`, `thread_item`, `left_rail_view`, `status_hud`, `settings_panel`) with automatic Design Token theming and CLI text fallback.
  2. **Sandboxed `iframe` WebView**: Pre-built static `ui_dist/` bundles served by `tobi-app-server` behind short-lived scoped tokens, strict CSP (`connect-src 'none'`), `<iframe sandbox="allow-scripts">` (never `allow-same-origin`), and a typed `postMessage` Bridge—preserving Pure-RPC Desktop and Remote-Control parity with zero Node requirement for Python contributors.
- **Git-Hosted Federated Marketplace**: Official and custom enterprise Git index repositories (`index.json` with pinned commit SHAs or SHA-256 artifact digests) synced locally by `tobi-app-server`, with centralized manifest-allowlisted secret injection (`~/.tobi/credentials.json`). See [docs/PLUGINS.md](docs/PLUGINS.md) for the complete specification.

### 3.5 Frozen Toolset per Thread (KV-Prefix Red Line)

> [!IMPORTANT]
> **Frozen Toolset Invariant:** A `Thread`'s tool schemas and system/memory prefix are frozen at thread initialization (before Turn 1). Hot-installing, enabling, or reconfiguring an MCP server or native Python plugin **never** mutates an already-active `Thread`'s tool list; changes apply only to newly created threads or after an explicit user-triggered thread restart/fork.

Mutating tool definitions mid-thread invalidates the entire LLM KV cache prefix from token 0 onward. Freezing the toolset per thread preserves prefix monotonicity across the lifetime of the thread.

### 3.6 Universal Command Registry (`command.list` / `command.execute`)

To deliver seamless **Claude Code command parity** across `tobi` CLI, `Tobi Desktop`, and Remote-Control Web without duplicating command logic in TypeScript and Python, `tobi-app-server` hosts a server-side **Universal Command Registry**:

- **Discovery & Dispatch**: Clients query `command.list` on connect (and after plugin scope changes) to populate autocomplete palettes and `/help` menus, and dispatch slash commands via `command.execute` (or dedicated typed RPCs such as `context.fold`, `context.pin`, `context.btw`, `turn.rollback`, `thread.fork`).
- **Strict Client-Local Boundary**: Only pure UI/terminal actions (`/help`, `/copy`, `/theme`, `/vim`, `/exit` / `/quit`) execute client-side (`/help` merges local UI commands with `command.list`).
- **KV & Security Compliance**: Every server-registered command (`/compact`, `/context`, `/cost`, `/btw`, `/rewind`, `/plan`, `/mcp`, `/plugins`, `/memory`, `/pin`, `/archive`, `/worktree`) honors Tobi's Frozen Toolset, Layered Memory Boundary, and monotonic `horizon_step` invariants (see [docs/COMMANDS.md](docs/COMMANDS.md)).

### 3.7 Native LLM API Wire Protocols (`ProviderTransport` Seam)

Opaque proxy/wrapper layers often drop `prompt_tokens_details`, strip `cache_control` breakpoints, or discard cryptographic reasoning signatures. Tobi avoids these losses by implementing **4 first-class native wire protocols** behind the `ProviderTransport` seam:

1. **OpenAI Responses API (`/v1/responses`)** — OpenAI GPT-5 / o-series / Codex: preserves `prompt_cache_key` routing affinity, opaque reasoning items across turns, and `input_tokens_details.cached_tokens`.
2. **Anthropic Messages API (`/v1/messages`)** — Claude & Anthropic-compatible endpoints: places explicit `cache_control: {"type": "ephemeral"}` breakpoints (up to 4: `tools`, `system`, `horizon_step`, and active tail), captures `cache_read_input_tokens` & `cache_creation_input_tokens`, and passes `thinking` blocks + `signature` verbatim.
3. **OpenAI Chat Completions API (`/v1/chat/completions`)** — DeepSeek, OpenRouter, Qwen, Kimi, GLM, Together, vLLM, SGLang, Ollama: preserves `reasoning_content`, reads `prompt_tokens_details.cached_tokens`, and forwards `extra_body` (`continue_final_message`, `chat_template_kwargs`) for KV-warm local/vLLM forks.
4. **Google Gemini API (`generateContent` / GenAI)** — Gemini Pro/Flash: leverages implicit prefix caching (`cachedContentTokenCount`) across 1M+ windows, optional explicit Context Caching handles, and verbatim `thoughtSignature` pass-through.

Cloud-hosted enterprise endpoints (AWS Bedrock, Google Vertex AI, Azure OpenAI) reuse these four canonical message formats via thin auth/endpoint adapters; additional provider protocols plug in cleanly through `ProviderTransport`.

---

## 4. Built-in `CompactContextEngine` & Context Architecture

`CompactContextEngine` is Tobi's built-in single-pass conversation compaction `ContextEngine` inside `packages/tobi-core`, designed for KV-prefix stability, reversible archiving, and IDE/CLI interactivity.

### 4.1 Core Primitives (`tobi-core`)

| Symbol | Role in `tobi-core` |
|---|---|
| `CompactConfig(BaseModel)` | Configures `context_budget`, `compact_trigger_ratio` (default `0.72`), `compact_target_low_ratio`, `keep_recent_turns` (default `3`), and `max_segment_steps` (default `8`). |
| `TurnMeta(BaseModel)` | Structural per-turn metadata (`step`, `tool_name`, `ok`, `is_edit`, `file_paths`, `commands`, `returncodes`, `raw_chars`, `has_error`) captured directly from `ToolRegistry` execution outcomes rather than bash-command regexes. |
| `ContextSegment(BaseModel)` | Contiguous slice of turns (`id`, `start_step`, `end_step`, `goal`, `status`, `summary`, `folded`, `pinned`, `raw_tokens`, `summary_tokens`) surfaced directly as `FoldedSegmentItem` over JSON-RPC. |
| `CompactionPlan(BaseModel)` | Emitted by `CompactContextEngine.decide()` / `compact()` (`action: Literal["HOLD", "COMPACT"]`, `segments`, `instructions`, `reason`) and applied via `commit_fold()`. |
| `CompactContextEngine` | Maintains the append-only canonical ledger, monotonic `horizon_step`, role-safe in-place `render()` cache (`_rendered_cache`), and `compaction_totals` accounting. |

### 4.2 Append-Only Ledger, Monotonic `horizon_step`, & Reversible `ArchiveStore`

1. **Append-Only Canonical Ledger**: Underlying thread messages in `SessionStore` are never mutated in place. `ContextEngine.render()` builds a projected view without altering canonical history.
2. **Monotonic `horizon_step`**: Compaction only advances `horizon_step` forward; previously committed compacted summary blocks stay byte-identical so the upstream KV prefix grows monotonically until the next compaction boundary.
3. **Reversible `ArchiveStore`**: Before any older unpinned turns are replaced by a summary block, their full unedited observations and structural metadata are flushed to:
   ```text
   ~/.tobi/sessions/<session_id>/steps/step_<N>.txt
   ```
   Users can click any `FoldedSegmentItem` in `Tobi Desktop` or run `archive.get` to inspect the exact archived raw output without inflating the live LLM context.
4. **Recent Window & Error Protection**: Recent turns within `keep_recent_turns` (and turns pinned via `context.pin`) remain uncompacted in active context so fresh stack traces and current edits stay visible.

### 4.3 `GoalSignalProvider`: Unifying Segmentation Sources

`GoalSignalProvider` combines explicit user and plugin signals cleanly:

1. **Manual UI Pinning / Compaction (`context.pin`, `context.fold`)**: Highest priority. Pinning a segment locks `pinned=True` so automatic and manual compaction leave it untouched; triggering `/compact [instructions]` compacts older unpinned segments with optional focus instructions.
2. **Plan Mode (`plugins/plan-mode`)**: Structured task steps/checklists emit deterministic boundaries and `done`/`active`/`abandoned` transitions.
3. **Subagents (`plugins/subagent`)**: Subagent invocation boundaries map naturally to self-contained `ContextSegment` summaries returned to the parent thread.
4. **Heuristic Turn Segmentation**: Ambient grouping over `TurnMeta` boundaries (`PLAN:`/`GOAL:`, error transitions, and `max_segment_steps`).

### 4.4 `ModelCapabilityProfile`: Frontier vs. Small-Model Flexibility

`ModelCapabilityProfile` declares endpoint caching and structured-output capabilities upfront—eliminating trial-and-error HTTP 400 fallback loops:

| Profile Class | Target Models | Caching & Compaction Strategy |
|---|---|---|
| `frontier-cloud` | Claude, GPT-5/o-series, Gemini Frontier | Uses native provider prefix caching (Anthropic explicit `cache_control` breakpoints at static prefix & compaction horizon; OpenAI automatic prefix caching); uses single-pass prefix-reusing summarization (`summarize_fn`) when compacting. |
| `midtier-fast` | Fast cloud / distilled coding models | Lower compaction trigger ratio (`0.65`) and repeated-read deduplication; reuses rendered KV prefix during compaction calls. |
| `local-vllm` | Self-hosted vLLM / SGLang (`Qwen`, `DeepSeek`, etc.) | Enables `continue_final_message` prefill (`supports_prefill=True`) and tunes triggers for local HBM KV capacity rather than cloud dollar billing. |

### 4.5 Progressive GUI Disclosure

`Tobi Desktop` applies progressive disclosure so context compaction stays unobtrusive:
- **Default View**: Clean chat + tool diff stream; compacted segments appear as compact single-line chips (`[Compacted: <goal> · 6 steps]`).
- **On-Demand Inspection**: Clicking a chip expands archived steps via `archive.get`; clicking `Pin` (`context.pin`) protects critical context from future compaction.
- **Power / Telemetry Drawer**: Live KV cache hit rate, cached/uncached token breakdown, cache savings, and `CostModel` TTL countdown (`TelemetryItem`) live in an expandable context-inspector drawer.

---

## 5. Cloud API `CostModel` & Honest Telemetry

Tobi separates pricing resolution from the compaction loop via the `CostModel` service seam:

```python
class CloudCostRates(BaseModel):
    p_cached: float        # $/MTok for KV cache read hits
    p_uncached: float      # $/MTok for uncached input prefill
    p_cache_write: float   # $/MTok for cache creation (e.g. Anthropic 1.25x / 2x)
    p_output: float        # $/MTok for generated output tokens
    cache_ttl_s: float     # Server-side KV cache TTL in seconds (e.g. 300s Anthropic, 300-600s OpenAI)
    long_context_threshold: int | None = None  # e.g. 200_000 tokens where tiered pricing jumps
    long_context_multiplier: float = 1.0       # e.g. 2.0x above threshold
    billing_mode: Literal["pay_as_you_go", "subscription", "self_hosted"] = "pay_as_you_go"
```

### 5.1 5-Tier Pricing Waterfall (`PricingResolver`)

To avoid brittle hardcoded price tables while staying 100% functional offline and on day-zero model releases, `PricingResolver` resolves `CloudCostRates` and `pricing_source` through a strict 5-tier waterfall:

1. **`user_override`**: Explicit user, enterprise, or relay pricing overrides and `billing_mode` configured in `~/.tobi/config.toml` or `.tobi/config.toml`.
2. **`gateway_live`**: Live per-model metadata or per-turn cost passthrough reported directly by gateways such as OpenRouter (`/models`) or LiteLLM Proxy (`usage.cost`).
3. **`remote_cache`**: Non-blocking background async refresh (24h HTTP `ETag`) from community pricing registries (`models.dev`, LiteLLM pricing JSON, or `tobi-hq` mirror) cached locally at `~/.tobi/cache/pricing.json`. Resolution is offline-safe and applies fuzzy model-name normalization (stripping provider prefixes and date suffixes, e.g., `claude-sonnet-4-5-20250929` -> `claude-sonnet-4-5`).
4. **`bundled`**: Release snapshot `bundled_pricing.json` packaged inside `tobi-core` for zero-network first installs.
5. **`estimated_ratio`**: Protocol-level ratio fallback (`pricing_source = "estimated_ratio"`). When falling back for brand-new or unlisted models, `TelemetryItem` emits `null` USD fields rather than fabricating dollar amounts.

### 5.2 KV Cache TTL & Tiered Long-Context Awareness

- **KV Cache TTL Awareness**: `CostModel` tracks `last_llm_call_ts` vs. `cache_ttl_s` (`ttl_remaining_s`, `ttl_expired`) so telemetry accurately surfaces when an idle provider cache has expired before the next request.
- **Long-Context Cliff Guard**: Frontier providers often impose step-function pricing jumps past a token cliff (e.g., `long_context_threshold = 200_000`, `long_context_multiplier = 2.0`), which `CostModel` applies when computing turn USD costs and surfaces as `cliff_risk` in `TelemetryItem`.
- **3 `billing_mode` Presets**:
  1. `pay_as_you_go`: Full metered USD cost + cache hit savings + long-context cliff tracking.
  2. `subscription`: Quota- and clarity-focused preset for flat-rate plans.
  3. `self_hosted`: Local/dedicated vLLM/SGLang mode focused on HBM capacity and latency rather than cloud dollar billing.

---

## 6. Codex-Style Security, Sandboxing & Turn Checkpoints

Tobi adopts Codex-style orthogonal `SandboxPolicy` $\times$ `ApprovalPolicy` primitives collapsed into **3 clear UI modes**:

| UI Mode | `SandboxPolicy` | `ApprovalPolicy` | Behavior |
|---|---|---|---|
| **1. Read-Only / Ask** | `read-only` | `always-ask` | Workspace reads allowed; any file edit, patch, or mutating command requires explicit user approval via `PendingApproval`. |
| **2. Sandbox Auto** *(Default)* | `workspace-write` | `on-request` | Autonomous edits/builds/tests inside the workspace root (`.git` remains read-only); network/outside-workspace writes or risky commands pause for `PendingApproval`. |
| **3. Full Access** | `danger-full-access` | `never` | Unrestricted host execution without interactive prompts (intended for isolated CI/containers or expert opt-in). |

> [!CAUTION]
> **No Mid-Task Container Switching:** A `Thread`'s sandbox boundary (`SandboxPolicy` / container target) is bound at thread start and never hot-swapped mid-task. Switching containers mid-flight risks filesystem divergence, orphaned processes, and invalidating workspace assumptions held in the KV prefix.

### 6.1 Turn Checkpoints (Lightweight Git Tree/Ref Snapshots)

Before every mutating `Turn`, `tobi-harness` captures a lightweight Git snapshot (`git write-tree` / shadow ref under `refs/tobi/checkpoints/<thread_id>/<turn_id>`) without modifying `HEAD`, the user's staging index, or working branch history.
- If a Turn goes sideways, `turn.rollback` restores the workspace tree to any prior Turn checkpoint and advances/forks the thread cleanly.

### 6.2 Unified `SandboxBackend` / `SandboxSession`, Scale API & OS Sandbox Roadmap

Native OS sandboxes, built-in local containers, and optional plugin-provided remote/cloud sandboxes implement the unified `SandboxBackend` / `SandboxSession` seam ([docs/PLUGINS.md](docs/PLUGINS.md#5-sandbox-plugin-specification-local-os-containers--remotecloud)), supporting `exec`, `fs` (`host_shared` or `proxied` with single-RTT `apply_patch`/`grep`/`glob`), `git` / `checkpoint`, and optional lifecycle/Scale hooks. The repository ships three built-in backends—`local-os`, `docker`, and `sandbox-oci`; remote/cloud execution is a Stable Tier plugin extension point with **no bundled cloud provider**:

| Platform / Kind | Mechanism | Key Isolation Properties |
|---|---|---|
| **macOS** (`local_os`) | `sandbox-exec` (Seatbelt profiles) | Workspace-write allowlist, read-only `.git` protection, configurable network deny (`host_shared`). |
| **Linux** (`local_os`) | `bwrap` (Bubblewrap user namespaces) | Bind-mount workspace RW, `.git` RO overlay, isolated `/tmp`, unprivileged PID/net namespaces (`host_shared`). |
| **Windows** (`local_os`) | Write-Restricted Token + Synthetic SID ACL helper binary (Apache-2.0) | Native Win32 restricted token helper granting write ACLs exclusively to the workspace root while keeping `.git` and system paths read-only (`host_shared`)—requiring zero Docker Desktop or Hyper-V overhead. |
| **Local OCI containers** (`sandbox-oci`, `local_container`, `host_shared`) | Built-in wrapper around an available OCI runtime: Apple `container` (macOS 26+ Apple Silicon), Docker/Podman, or user WSL2 Docker/Podman on Windows, plus explicit `engine`/`docker_host`/`wsl_distro`/`runtime` selection | Three-tier storage (host bind-mounted source, named tier-2 volumes for declared `artifacts`, tier-3 dependency image `tobi-env/<workspace_slug>:<env_hash>` under `${TOBI_PERSISTENT_ROOT}/tobi-deps`), policy-scoped network and `.git` protection, trusted `.tobi/env.yaml` builds, snapshots, artifact relay, fork, and package mutations. No native checkpoints, suspend/resume, port forwarding, file sync, PTY forwarding, or target discovery are advertised. |
| **Containers & Remote Cloud** (`local_container` / `remote_cloud`, optional plugin) | Plugin-provided via `tobi-plugin-host` (`SandboxSession`) | Supports `proxied` FS/Git/checkpoint routing, optional Scale API methods, native container/microVM snapshots, and `suspend`/`resume` only when the plugin actually implements and declares them. `sandbox-oci` remains `host_shared` local-container execution; remote workspace staging and cloud providers are not implemented by the built-in backend. |

#### Scalable Sandbox Environments (`.tobi/env.yaml` & Scale API)

The Scale API is an additive, capability-gated layer over the same seam, exposed through 12 `sandbox.*` RPCs ([docs/PROTOCOL.md](docs/PROTOCOL.md)) and optional `tobi-plugin-sdk` v1 methods ([docs/PLUGINS.md](docs/PLUGINS.md#5-sandbox-plugin-specification-local-os-containers--remotecloud)). `sandbox-oci` is the only built-in backend that currently advertises `supports_env_build`, `supports_snapshots`, `supports_fork`, and `supports_artifact_relay`; `local-os` and `docker` advertise none of these and return `-32033 SANDBOX_CAPABILITY_UNSUPPORTED` for gated operations.

Security and resource boundaries for this layer are explicit:

- **Trust before execution:** `.tobi/env.yaml` is untrusted until its raw file SHA-256 is pinned via `sandbox.env.trust` in SQLite (`env_trust`). Builds re-verify that pin before running any setup step and fail with `-32031 SANDBOX_ENV_UNTRUSTED` if the file is untrusted or changed.
- **Deterministic build identity:** `env_hash` is a 12-hex SHA-256 over tier-3 inputs only (`base`, `dockerfile`, `deps_dir`, `setup`, `secrets.build`, and declared lockfile contents); runtime-only `vars`, `network.ports`, `secrets.runtime`, and `gc` changes do not invalidate the built base.
- **Minimal build context & secret hygiene:** generated OCI builds keep dependencies outside `/workspace` (`${TOBI_PERSISTENT_ROOT}/tobi-deps`), stage only required inputs, avoid baking source or runtime vars into layers, pass declared build secrets through ephemeral secret mounts, and redact secret values from build logs. Status reports secret **key names** only, never values.
- **Workspace/relay containment:** contract paths (`dockerfile`, `lockfiles`, `artifacts`) must remain workspace-relative without traversal/symlink escape; `deps_dir` must stay strictly inside the backend's absolute `persistent_root` and outside `/workspace`. Artifact relay operations accept only `host` or `relay` destinations and, on `sandbox-oci`, only paths under declared `artifacts` roots.
- **Conservative GC:** `env_gc` removes only labeled, workspace-scoped managed resources beyond `keep_previous_bases`, protecting active session hashes/containers/volumes/relays and never pruning unmanaged resources or persistent tier-2 volumes.

### 6.3 Background Automations & OS Daemon (`tobi daemon`)

Background automations run as durable `Thread`s via `tobi-app-server`'s built-in `asyncio` scheduler (5-field cron + `zoneinfo` + sleep/wake catch-up) and optional per-user OS background daemon (`tobi daemon`: Windows Task Scheduler, macOS `launchd`, Linux `systemd --user`). Mutating runs execute inside isolated Git worktrees by default and land in the Review Inbox (`needs_review` -> `apply` / `discard` / `thread.attach`), while repository-shared `.tobi/automations/*.toml` files stay disabled until explicitly trusted by SHA-256 hash (see [docs/AUTOMATIONS.md](docs/AUTOMATIONS.md)).

### 6.4 Embedded & Headless Browser Automation (`BrowserSession`)

Agent browser tools (`browser_*`, frozen at `thread.create`) route through a unified `BrowserSession` seam backed by a shared CDP core: when `Tobi Desktop` is attached, `tobi-app-server` delegates `client.browser.*` reverse RPCs to Electron's native `WebContentsView` (`webContents.debugger` CDP inside an isolated `persist:tobi-browser` partition with zero Electron IPC or pairing token access); when running headless (`tobi` CLI, `tobi daemon`, CI), `tobi-harness` transparently falls back to a pure-Python `HeadlessCdpBackend` over system Edge/Chrome/Chromium (`tobi_harness.sandbox.subproc` with full process-tree cleanup). Navigation enforces strict `http`/`https` allowlisting, origin-scoped `PendingApproval`, and mandatory `browser_wait_for_user` handoffs for login/CAPTCHA/payment (see [docs/BROWSER.md](docs/BROWSER.md)).

---

## 7. Windows & Cross-Platform Tooling

Tobi treats Windows as a first-class platform alongside macOS and Linux, eliminating fragile POSIX shell assumptions:

1. **Pure Python Core Tools (`packages/tobi-harness`)**:
   - `read_file`, `apply_patch`, `grep`, `glob`, and `archive` are implemented in pure Python (`pathlib`, `aiofiles` / asyncio executors, Python `re` / bundled `rg` fallback).
   - **Zero POSIX shell hacks** (no `cat`, `sed`, `awk`, or `base64` piping for file reading/editing).
2. **Windows Shell Priority Order**:
   1. Explicit user preference (`tobi.toml` / profile override)
   2. `Git Bash` (`bash.exe` from Git for Windows)
   3. PowerShell Core (`pwsh.exe >= 7.3`) launched with `-NoProfile -NonInteractive` and forced UTF-8 (`[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`, `PYTHONUTF8=1`)
   4. `WSL2` (`wsl.exe`)
3. **Explicit Shell Blacklist**:
   - **`powershell.exe` (Windows PowerShell 5.1)** and **`cmd.exe`** are explicitly blacklisted due to legacy codepage corruption, broken quoting semantics, and inconsistent exit-code propagation.
4. **First-Run Doctor Check (`tobi doctor`)**:
   - Verifies Python `>= 3.11`, `git`, shell availability (`Git Bash` or `pwsh >= 7.3`), and optional `ripgrep`.
   - Provides one-click / CLI guided remediation via `winget` or portable binary downloads on Windows when dependencies are missing.
5. **Deterministic Process-Tree Cleanup**:
   - Every shell invocation runs in an isolated process group / **Windows Job Object** (`CREATE_BREAKAWAY_FROM_JOB` / `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`), with `psutil` tree-walk fallback, ensuring Turn cancellation or timeout kills all descendant processes cleanly.

---

## 8. Layered Memory Boundary (KV-Prefix Preservation)

Tobi enforces a strict boundary between **static session instructions** and **mid-thread learned memory**:

1. **Thread Start (Static Prefix)**:
   - Global & repository `AGENTS.md`, `.tobi/rules/*.md`, and a compact **memory index** (titles/pointers to persistent memory files) are loaded **once** when the `Thread` starts and placed in the immutable static prefix.
2. **Mid-Thread Writes (Disk Only)**:
   - When the agent or a memory plugin discovers new facts or user preferences mid-thread, it writes them **to disk only** (e.g., `.tobi/memory/`).
   - It **never** rewrites or appends to the earlier static prefix of the active thread—ensuring zero KV-cache invalidation mid-conversation. Newly written memories appear automatically in the static prefix of subsequent threads.

---

## 9. Phases 1–4 Roadmap

| Phase | Milestone | Key Deliverables |
|---|---|---|
| **Phase 1** | **Core Microkernel & Headless Harness** | `packages/tobi-core` (`Protocol` seams, `CompactContextEngine`, `CloudApiCostModel`, `ModelCapabilityProfile`); `packages/tobi-harness` (`tobi-app-server` over `stdio` + `127.0.0.1` HTTP/WS, SQLite `SessionStore`, `ArchiveStore`, pure-Python core tools, Windows shell resolver + Job Object cleanup); `packages/tobi-cli` (`tobi` headless, TUI, `tobi doctor`). |
| **Phase 2** | **Plugins, Checkpoints & ACP** | `PluginScope` (`AsyncExitStack`), MCP official Python SDK host, Frozen Toolset enforcement; `plugins/plan-mode`, `plugins/subagent`, `plugins/golden-v1`, `plugins/tui-native-cpp`; Git tree/ref Turn Checkpoints (`turn.rollback`); `tobi acp` thin adapter for external ADEs (Zed, JetBrains, Neovim). |
| **Phase 3** | **Tobi Desktop, Remote-Control & OS Sandboxes** | `apps/desktop` (`Tobi Desktop` Electron + React pure-RPC client with compact context chips, `archive.get` drawer, `TelemetryItem` inspector, `PendingApproval` modals); Remote-Control pairing over SSH/Tailscale/Tunnel; native OS sandboxes (`sandbox-exec`, `bwrap`, Windows Write-Restricted Token helper). |
| **Phase 4** | **Ecosystem & Extensibility** | Pluggable `ContextEngine` / `GoalSignalProvider` SDK extensions, multi-client concurrent collaboration workflows, and federated Git plugin marketplace. |
