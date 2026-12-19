<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/tobi-icon-light.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/tobi-icon-dark.svg" />
    <img src="assets/brand/tobi-icon-dark.svg" alt="Tobi — Black-eared Kite (黑耳鸢)" width="96" height="96" />
  </picture>

  <h1>Tobi (鳶)</h1>

  <p>
    <strong>Open-source, model-agnostic coding agent harness &amp; workbench</strong><br />
    Powered by a Python <code>asyncio</code> microkernel, bidirectional JSON-RPC 2.0 app server (<code>tobi-app-server</code>), reversible context compaction, and a pure-RPC desktop client.
  </p>

  <p>
    <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
  </p>

  <p>
    <a href="#quick-start">Quick Start</a> ·
    <a href="https://github.com/Tobi-hq/tobi/releases">Releases</a> ·
    <a href="docs/guide/index.md">User Guide</a> ·
    <a href="ARCHITECTURE.md">Architecture</a> ·
    <a href="docs/PROTOCOL.md">Protocol</a> ·
    <a href="docs/COMMANDS.md">CLI &amp; Commands</a> ·
    <a href="docs/PLUGINS.md">Plugins</a> ·
    <a href="docs/AUTOMATIONS.md">Automations</a> ·
    <a href="docs/BROWSER.md">Browser</a> ·
    <a href="LICENSE">Apache-2.0</a>
  </p>
</div>

<!--
  TODO: Add a Tobi Desktop screenshot or 15-20s demo GIF here (recommended: workspace + folded archive card / telemetry HUD + diff review drawer).
  Drop the file at `assets/screenshots/desktop-overview.png` (or `.gif`) and uncomment below:

<p align="center">
  <img src="assets/screenshots/desktop-overview.png" alt="Tobi Desktop Workbench" width="900" />
</p>
-->

> *Named after the black-eared kite (黑耳鸢 / 鳶 / tobi, **Milvus migrans lineatus**): keen-eyed over sprawling codebases, light on the wing, and built for long-horizon engineering tasks without losing critical context.*

- **Repository:** [`github.com/tobi-hq/tobi`](https://github.com/tobi-hq/tobi)
- **CLI Binary:** `tobi` (`packages/tobi-cli`)
- **Desktop Client:** `Tobi Desktop` (`apps/desktop`, `@tobi-hq/desktop`)
- **Plugin SDK:** `tobi-plugin-sdk` (`packages/tobi-plugin-sdk`)
- **License:** [Apache-2.0](LICENSE) ([NOTICE](NOTICE) · [CREDITS](CREDITS.md))

---

## Why Tobi?

Most coding agents bundle UI, tool execution, provider quirks, and prompt truncation inside a single monolith. **Tobi** cleanly separates a **local-first Python microkernel (`tobi-harness` / `tobi-app-server`)** from **stateless RPC clients** (`Tobi Desktop`, `tobi` CLI/TUI, Remote-Control clients, and external ADEs over `tobi acp`), while treating KV-cache prefix stability, reversible context compaction, and OS-enforced sandboxing as first-class invariants:

- **Pure-RPC Desktop:** [`apps/desktop`](apps/desktop) (Electron + React + Vite + Tailwind) never reads workspace files, runs `git`, or touches step archives via Node `fs` or `child_process`. Local Desktop and Remote-Control sessions use the exact same JSON-RPC 2.0 API.
- **Zero Node/Electron Requirement for Backend Contributors:** `tobi-core`, `tobi-harness`, `tobi-cli`, `tobi-plugin-sdk`, and Python plugins run and pass all tests on **Python >= 3.11** alone.
- **KV-Cache & Prefix Stability by Construction:** Tool schemas and static context prefixes (`AGENTS.md`, `.tobi/rules/`) freeze per `Thread`; `/reload --apply` (`thread.reload`) cleanly forks a continuation thread instead of mutating live tool definitions mid-conversation.

---

## Quick Start

### Install Tobi Desktop (Recommended)

Download the pre-built desktop package for your OS from [**GitHub Releases**](https://github.com/Tobi-hq/tobi/releases). `Tobi Desktop` bundles the `tobi-app-server` runtime and requires **no Python or Node.js installation**:

| Platform | Architecture | Package(s) | Notes |
|---|---|---|---|
| **Windows** | `x64` | `*-win-x64-setup.exe`, `*-win-x64-portable.zip` | Run the NSIS installer or extract the portable archive |
| **macOS** | `arm64` (Apple Silicon) | `*-mac-arm64.dmg` | Drag **Tobi Desktop** into **Applications**. For unsigned Nightly builds, run `xattr -cr "/Applications/Tobi Desktop.app"` if Gatekeeper warns on first launch |
| **Linux** | `x64` | `*-linux-x86_64.AppImage`, `*-linux-amd64.deb`, `*-linux-x64.tar.gz` | Run the AppImage (`chmod +x`), install the `.deb`, or extract the tarball |

On first launch, follow the onboarding wizard to connect a model provider. To also use the `tobi` command in your terminal, check **Add `tobi` CLI to PATH** during Windows Setup, or open **Settings → Shell → Install `tobi` to PATH** on macOS and Linux.

### Run from Source (Development)

#### Python Microkernel & CLI (Python >= 3.11, No Node Required)

```bash
# Run from the repository root; each package uses a src-layout.
# On Windows PowerShell, separate entries with semicolons (;).
export PYTHONPATH="packages/tobi-core/src:packages/tobi-harness/src:packages/tobi-cli/src:packages/tobi-plugin-sdk/src"

# 1. Inspect runtime health (Python, git, Windows shells, ripgrep, sandbox, browser CDP)
python -m tobi_cli doctor

# 2. Configure providers / credentials (~/.tobi/config.toml & ~/.tobi/credentials.json)
python -m tobi_cli connect

# 3. Headless one-shot turn (text | json | stream-json), optionally piping stdin
echo "explain this repo" | python -m tobi_cli -p "explain" --output-format json --bare

# 4. Launch interactive TUI or standalone tobi-app-server (127.0.0.1 + pairing token)
python -m tobi_cli
python -m tobi_cli serve

# 5. Drive Tobi from an ACP-compatible ADE (Zed, JetBrains, Neovim)
python -m tobi_cli acp
```

> **No live LLM key is required to boot or test the harness.** `ServerKernel` accepts an injectable `agent_runner`; when none is supplied it uses a deterministic fallback that exercises the full turn lifecycle, telemetry, compaction, and protocol seams.

#### Tobi Desktop Development (`apps/desktop`, Node.js >= 20)

```bash
cd apps/desktop
npm install
npm run dev        # Electron + Vite dev app backed by tobi-app-server
npm run verify     # Pure-RPC invariant guard + JSON-RPC schema checks + i18n YAML guard
npm run typecheck  # TypeScript check across renderer & main/preload
npm run build      # Production Electron/Vite bundle
```

#### Verification Commands

| Command | Scope |
|---|---|
| `python scripts/verify.py` | End-to-end check: imports, `ruff`, `pytest` across `packages/` & `plugins/`, and static architectural invariant guards |
| `ruff check packages plugins` | Python lint check across core, harness, CLI, SDK, and plugins |
| `pytest packages plugins -q -p no:cacheprovider -p no:tmpdir` | Full Python test suite |
| `npm run verify && npm run typecheck && npm run build` *(in `apps/desktop`)* | Desktop pure-RPC invariant guard, schema checks, i18n key parity, TypeScript check, and production build |

---

## Repository Layout

| Path | Role |
|---|---|
| [`packages/tobi-core`](packages/tobi-core) | Pure-Python core: `Protocol` service seams, built-in `CompactContextEngine`, `TurnMeta`, `ContextSegment`, `CloudApiCostModel` (`PricingResolver`), and `ModelCapabilityProfile`. |
| [`packages/tobi-harness`](packages/tobi-harness) | Python microkernel: `tobi-app-server` (JSON-RPC 2.0 over `stdio` / `HTTP+WS`), SQLite `SessionStore`, reversible `ArchiveStore`, `PluginScope` (`AsyncExitStack`), `tobi-plugin-host`, `Automations`, `BrowserSession`, OS sandboxes, and pure-Python tools. |
| [`packages/tobi-cli`](packages/tobi-cli) | Interactive & headless `tobi` CLI/TUI, `tobi acp` adapter, `tobi doctor`, `tobi connect`, `tobi plugin`, `tobi marketplace`, `tobi automation`, and `tobi daemon`. |
| [`packages/tobi-plugin-sdk`](packages/tobi-plugin-sdk) | Versioned pure-Python SDK (`plugin_api = "1"`) for out-of-process Stable Tier plugins running inside `tobi-plugin-host`. |
| [`apps/desktop`](apps/desktop) | **Tobi Desktop** (`@tobi-hq/desktop`, Electron + React + Vite + Tailwind) — pure JSON-RPC client with workspace explorer, diff review drawer, inspector tabs, telemetry HUD, plugins manager, and automations UI. |
| [`plugins/`](plugins) | Built-in & reference plugins: `plan-mode`, `subagent`, `golden-v1` conformance fixtures, and `tui-native-cpp` zero-dependency C++20 native TUI frontend (`WebSocket` + `stdio`). |
| [`assets/brand/`](assets/brand) | Canonical black-eared kite SVG logomark (`tobi-mark.svg`) and theme-adaptive app icons (`tobi-icon-dark.svg`, `tobi-icon-light.svg`). |

---

## Core Architecture

### 1. `tobi-app-server` & ACP Adapter (`tobi acp`)
- **Dual Transports:** `127.0.0.1` HTTP + WebSocket (auto-discovered via `~/.tobi/run/server.json` with pairing-token auth and on-demand shared server startup) is the default transport for interactive **`tobi` TUI** (Python & native C++), **Tobi Desktop**, and **Remote-Control** over SSH/Tailscale/tunnels—enabling live cross-client chat and approval mirroring. `stdio` JSONL (`--stdio-rpc` / `--isolated` / `--stdio`) serves headless CLI, CI, benchmarks, and isolated fallback sessions.
- **Monotonic `seq_id` Replay & Multi-Client Attach:** Every thread lifecycle event (`item.started` → `item.delta` → `item.completed`) persists with a strictly monotonic `seq_id` in SQLite (`SessionStore`) for lossless `since_seq` replay and concurrent `thread.attach`.
- **First-Writer-Wins Approvals:** `PendingApproval` prompts broadcast to all attached clients and resolve idempotently via `approval.resolve`.
- **Thin ACP Adapter (`tobi acp`):** Bridges external ADEs (Zed, JetBrains, Neovim) to the identical `tobi-harness` kernel, delegating host `fs/*` and `terminal/*` capabilities when advertised while keeping native `tobi-app-server` RPCs primary for full replay and UI features.

### 2. Microkernel Seams & Two-Tier Plugin Ecosystem
- **Typed `Protocol` Seams:** Clean interfaces for `ContextEngine`, `GoalSignalProvider`, `CostModel`, `ModelCapabilityProfile`, `ProviderTransport`, `ToolRegistry`, `SandboxBackend`/`SandboxSession`, `ArchiveStore`, and `SessionStore`.
- **Stable Tier vs. Kernel Tier:** ~95% of plugins target `tobi-plugin-sdk` (`PluginApp`, `@app.tool`, `@app.command`, `@app.view`, `@app.mention_provider`, `@app.trigger`, `@app.sink`, `@app.sandbox_backend`) inside an isolated `tobi-plugin-host` subprocess with host env scrubbing and `<iframe sandbox="allow-scripts">` UI cards. Kernel Tier plugins (`PluginScope` / `AsyncExitStack`) cleanly extend core engine seams and synchronous `llm/*` / `tools/*` hooks.
- **Federated Git Marketplaces:** `tobi marketplace` supports pinned Git repository taps (`index.json` pinned by commit SHA and SHA-256 checksums) alongside MCP servers via the official Python SDK.

### 3. Reversible Context Compaction, Native Providers & Honest Telemetry
- **Built-in `CompactContextEngine`:** Maintains an append-only canonical ledger, monotonic `horizon_step`, role-safe in-place summary projection, and structural `TurnMeta` (recorded directly from tool execution rather than bash regexes).
- **Reversible `ArchiveStore`:** Raw step observations are persisted to `~/.tobi/sessions/<id>/steps/step_<N>.txt` and inspectable anytime via `archive.get` or `/archive`, while `/compact [instructions]` and `/pin` / `/unpin` let users guide and protect critical context.
- **Native Provider Wire Protocols:** Dedicated `OpenAIResponsesTransport`, `AnthropicMessagesTransport`, `OpenAIChatTransport`, and `GeminiTransport` preserve `cache_control`, `thinking`/`thoughtSignature`, `reasoning_content`, and `prompt_tokens_details` verbatim.
- **Honest 5-Tier `CostModel`:** `PricingResolver` checks `user_override` → `gateway_live` → `remote_cache` → `bundled` → `estimated_ratio`. When falling back to `estimated_ratio`, `TelemetryItem` emits `null` for USD fields (`n/a` in UI) rather than fabricating dollar amounts.

### 4. Security, Worktrees, Automations & Browser Control
- **Codex-Style 3-Tier Security:** Combines `SandboxPolicy` × `ApprovalPolicy` into **Read-Only / Ask**, **Sandbox Auto**, and **Full Access**, paired with lightweight Git Turn Checkpoints (`turn.rollback`).
- **Automations & Daemon (`tobi daemon`):** Schedule, file-watch, git-event, webhook, and plugin triggers execute as real `Thread`s—mutating runs isolate into Git worktrees landing in the Review Inbox, with repo `.tobi/automations/*.toml` files SHA-256 trust-pinned before execution.
- **Dual-Backend `BrowserSession`:** Supports Electron `WebContentsView` + CDP in Desktop and pure-Python headless Edge/Chrome CDP in CLI/CI, isolated inside `persist:tobi-browser` with origin-scoped approvals and clean user handoff for logins or bot checks.
- **Pure-Python Tools & Windows Safety:** Built-in `read_file`, `apply_patch`, `grep`, `glob`, and `archive` avoid POSIX shell hacks. On Windows, shell resolution strictly follows `user preference > Git Bash > pwsh >= 7.3 > WSL2`, explicitly blacklisting `powershell.exe` (5.1) and `cmd.exe`, with `CREATE_NO_WINDOW` subprocess spawning and full Job Object / `psutil` process-tree cleanup.

---

## CLI & Slash Commands

All non-UI slash commands register on `tobi-app-server` (`command.list` / `command.execute`) so `tobi` CLI, `Tobi Desktop`, and Remote-Control stay identical:

- **Context & Session:** `/clear`, `/compact [instructions]`, `/context`, `/resume [id|name]`, `/rewind [turn_id]`, `/fork [name]`, `/rename <title>`, `/btw <question>`, `/export [filename]`, `/pin <id|range>`, `/unpin <id>`, `/archive <step_id...>`
- **Modes, Extensions & Workspace:** `/plan [task]`, `/model [model]`, `/permissions`, `/sandbox`, `/connect [provider]`, `/memory`, `/mcp`, `/plugins`, `/reload [--apply]`, `/worktree`, `/automations`, `/browser`, `/cost`, `/doctor`, `/status`, `/remote-control`
- **Client-Local UI:** `/help`, `/copy`, `/theme`, `/vim`, `/exit`

See [Command Reference](docs/COMMANDS.md) for full CLI flags and RPC mappings.

---

## Documentation

- [User Guide (`docs/guide/index.md`)](docs/guide/index.md) · [简体中文指南 (`docs/zh-CN/guide/index.md`)](docs/zh-CN/guide/index.md) — **New to harnesses** ([Beginners Guide](docs/guide/beginners.md)), **Switching from another agent** ([Migration Guide](docs/guide/migrating.md)), and [One-Page Cheatsheet](docs/guide/cheatsheet.md).
- [Architecture Specification (`ARCHITECTURE.md`)](ARCHITECTURE.md) — System topology, `Protocol` seams, `CompactContextEngine`, `CostModel`, security model, and roadmap.
- [App-Server Protocol (`docs/PROTOCOL.md`)](docs/PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 specification (`Thread`/`Turn`/`Item`, `seq_id` replay, approvals, workspace & context RPCs).
- [Command Reference (`docs/COMMANDS.md`)](docs/COMMANDS.md) — CLI flags, server-side command registry, and slash commands.
- [Plugin Developer Guide (`docs/plugins/index.md`)](docs/plugins/index.md) · [简体中文指南 (`docs/zh-CN/plugins/index.md`)](docs/zh-CN/plugins/index.md) · [Plugin Spec (`docs/PLUGINS.md`)](docs/PLUGINS.md) · [Plugin Reference (`docs/plugins/reference.md`)](docs/plugins/reference.md) · [Agent Skill (`skills/tobi-plugin-dev/SKILL.md`)](skills/tobi-plugin-dev/SKILL.md)
- [Automations & Daemon Spec (`docs/AUTOMATIONS.md`)](docs/AUTOMATIONS.md) — Triggers, isolated worktree Review Inbox, SHA-256 trust pinning, and `tobi daemon`.
- [Browser Automation Spec (`docs/BROWSER.md`)](docs/BROWSER.md) — `BrowserSession` CDP architecture (`WebContentsView` + headless Edge/Chrome) and origin security.
- [Tobi Desktop Guide (`apps/desktop/README.md`)](apps/desktop/README.md) — Electron/React pure-RPC client architecture and dev scripts.
- [Agent & Contributor Guide (`AGENTS.md`)](AGENTS.md) — Repository map, hard architectural invariants, and verification gates.
- [License (`LICENSE`)](LICENSE), [Notice (`NOTICE`)](NOTICE) & [Credits (`CREDITS.md`)](CREDITS.md) — Apache License 2.0, third-party attributions, and open-source acknowledgments.
