<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/tobi-icon-light.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/tobi-icon-dark.svg" />
    <img src="assets/brand/tobi-icon-dark.svg" alt="Tobi — Black-eared Kite (黑耳鸢)" width="96" height="96" />
  </picture>

  <h1>Tobi (鳶)</h1>

  <p>
    <strong>Open-source, model-agnostic coding agent workbench</strong><br />
    Familiar desktop UX, interactive visual answers, seamless cloud sandboxes, a rock-solid plugin ecosystem, and deep appearance customization — backed by a Python <code>asyncio</code> microkernel and reversible context compaction.
  </p>

  <p>
    <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
  </p>

  <p>
    <a href="#highlights">Highlights</a> ·
    <a href="#quick-start">Quick Start</a> ·
    <a href="https://github.com/Tobi-hq/tobi/releases">Releases</a> ·
    <a href="docs/guide/index.md">User Guide</a> ·
    <a href="ARCHITECTURE.md">Architecture</a> ·
    <a href="docs/PROTOCOL.md">Protocol</a> ·
    <a href="docs/PLUGINS.md">Plugins</a> ·
    <a href="LICENSE">Apache-2.0</a>
  </p>
</div>

<p align="center">
  <img src="assets/screenshots/desktop-home.jpg" alt="Tobi Desktop Workbench — Familiar Coding Agent UI" width="900" />
</p>

> *Named after the black-eared kite (黑耳鸢 / 鳶 / tobi, **Milvus migrans lineatus**): keen-eyed over sprawling codebases, light on the wing, and built for long-horizon engineering tasks without losing critical context.*

- **Install & Go:** Pre-built installers for **Windows, macOS (Apple Silicon), and Linux** — no Python or Node.js required.
- **Model-Agnostic:** Native transports for OpenAI Responses, Anthropic Messages, OpenAI Chat Completions, Google Gemini, OpenRouter, local vLLM/SGLang, and plugin-provided subscriptions.
- **License:** [Apache-2.0](LICENSE) ([NOTICE](NOTICE) · [CREDITS](CREDITS.md))

---

## Highlights

### 1. Familiar Workbench, Zero Learning Curve
If you have used modern coding agent harnesses, you will feel right at home in **Tobi Desktop** within seconds. Organize multi-root projects and threads on the left, switch models, reasoning effort, and execution environments right from the composer, inspect **per-turn modified-file summary cards** after every edit, and jump straight into the built-in **Diff Review workbench** (`Uncommitted` / `Branch` / `Agent Edits` / `For Turn`, side-by-side split view, file outline, and inline Git commit).

### 2. Interactive UI — Understand Complex Answers Visually
Instead of burying explanations in walls of plain text, Tobi renders sandboxed **Interactive UI** widgets — architecture diagrams, clickable simulators, calculators, and live visual walkthroughs — right inside the conversation stream so you can explore and understand how systems work hands-on.

<p align="center">
  <img src="assets/screenshots/intelligent-ui.jpg" alt="Tobi Intelligent UI — Interactive Kubernetes Architecture Diagram" width="880" />
</p>

### 3. Cloud Compute, Local Feel
Break past your laptop's CPU, RAM, or OS limits without giving up local ergonomics. Attach any thread to a **pluggable sandbox backend** (Local OS, Docker, or cloud sandboxes such as **InstaBox**) and keep the exact same workbench experience: live file sync, one-click **port forwarding** (e.g., cloud `:8000` mapped straight to `http://127.0.0.1:8000`), remote file browsing, and an embedded cloud terminal.

<p align="center">
  <img src="assets/screenshots/cloud-sandbox.jpg" alt="Tobi Cloud Sandbox — InstaBox Session with Live Sync and Port Forwarding" width="880" />
</p>

### 4. Stable & Secure Plugin Architecture
Tobi is built so **your plugins keep working no matter how fast Tobi evolves**:
- **Isolated Runtime & Pinned API:** Community plugins target the additive-only `tobi-plugin-sdk` (`plugin_api = "1"`) inside an isolated `tobi-plugin-host` subprocess with host-env scrubbing, sandboxed `<iframe sandbox="allow-scripts">` UI views, and zero-knowledge secret prompts.
- **Federated Git Marketplace & Open Standards:** Install official or third-party plugins (model providers, sandbox backends, web search, compatibility bridges) with SHA-256 trust pinning, plus full support for **MCP** and **Agent Plugins (`agent-plugins.org`)**.
- **KV-Cache-Safe Reloads:** Updating or enabling plugins never breaks an in-flight thread's frozen toolset or prompt cache prefix; apply changes cleanly to new threads or fork a continuation thread in one click.

<p align="center">
  <img src="assets/screenshots/plugin-marketplace.jpg" alt="Tobi Plugin Marketplace — Sandboxed Plugins & KV-Safe Reload" width="880" />
</p>

### 5. Customizable Appearance & Theme Studio
Make your coding workspace truly yours. Tobi includes a dedicated **Appearance gallery** and **split-pane live Theme Editor** where you can tune semantic colors, UI/code fonts, **static or muted video wallpapers (PNG/JPG/WEBP/AVIF/MP4/WEBM)**, wallpaper rotation, and frosted-glass surfaces with instant live preview — and export or share pure-data theme bundles with **zero third-party JavaScript**.

<p align="center">
  <img src="assets/screenshots/theme-editor.jpg" alt="Tobi Appearance & Split-Pane Live Theme Editor" width="880" />
</p>

---

## Quick Start

### Install Tobi Desktop (Recommended)

Download the pre-built desktop package for your OS from [**GitHub Releases**](https://github.com/Tobi-hq/tobi/releases). `Tobi Desktop` bundles the `tobi-app-server` runtime and requires **no Python or Node.js installation**:

| Platform | Architecture | Package(s) | Notes |
|---|---|---|---|
| **Windows** | `x64` | `*-win-x64-setup.exe`, `*-win-x64-portable.zip` | Run the NSIS installer or extract the portable archive |
| **macOS** | `arm64` (Apple Silicon) | `*-mac-arm64.dmg` | Drag **Tobi Desktop** into **Applications**. For unsigned builds, run `xattr -cr "/Applications/Tobi Desktop.app"` if Gatekeeper warns on first launch |
| **Linux** | `x64` | `*-linux-x86_64.AppImage`, `*-linux-amd64.deb`, `*-linux-x64.tar.gz` | Run the AppImage (`chmod +x`), install the `.deb`, or extract the tarball |

On first launch, follow the onboarding wizard to connect any model provider. To also use the `tobi` command in your terminal, check **Add `tobi` CLI to PATH** during Windows Setup, or open **Settings → Shell → Install `tobi` to PATH** on macOS and Linux.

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

## Under the Hood: Core Architecture

Most coding agents bundle UI, tool execution, provider quirks, and prompt truncation inside a single monolith. **Tobi** separates a **local-first Python microkernel (`tobi-harness` / `tobi-app-server`)** from **stateless RPC clients** (`Tobi Desktop`, `tobi` CLI/TUI, Remote-Control clients, and external ADEs over `tobi acp`), enforcing strict engineering invariants:

1. **Pure-RPC Desktop & Multi-Client `tobi-app-server`:** [`apps/desktop`](apps/desktop) never reads workspace files, runs `git`, or touches step archives via Node `fs` or `child_process`. Every event persists with a monotonic `seq_id` in SQLite for lossless `since_seq` replay, concurrent `thread.attach`, and live approval mirroring across Desktop, CLI/TUI, and Remote-Control.
2. **Reversible Context Compaction & KV-Cache Stability:** Built-in `CompactContextEngine` maintains an append-only ledger and monotonic `horizon_step`, persisting displaced turns reversibly to `ArchiveStore` (`~/.tobi/sessions/<id>/steps/step_<N>.txt`) so you and the agent can inspect raw history anytime (`/archive`, `/pin`, `/unpin`, `/compact`). Frozen tool schemas and static prefixes keep upstream prompt caches warm.
3. **Native Provider Transports & Honest Telemetry:** Dedicated OpenAI Responses, Anthropic Messages, OpenAI Chat, and Gemini transports preserve `cache_control`, `thinking`/`thoughtSignature`, `reasoning_content`, and `prompt_tokens_details` verbatim. `CostModel` reports `pricing_source` honestly and emits `null` (`n/a`) instead of fabricating USD amounts when pricing is unknown.
4. **3-Tier Security, Worktrees, Automations & Browser Control:** Combines `SandboxPolicy` × `ApprovalPolicy` into **Read-Only / Ask**, **Sandbox Auto**, and **Full Access**, paired with Git Turn Checkpoints (`turn.rollback`), isolated Git worktree background automations (`tobi daemon`), dual-backend CDP `BrowserSession`, pure-Python core tools, and Windows-safe process-tree cleanup.
5. **Zero Node/Electron Requirement for Backend Contributors:** `tobi-core`, `tobi-harness`, `tobi-cli`, `tobi-plugin-sdk`, and Python plugins build and pass all tests on **Python >= 3.11** alone.

---

## Repository Layout

| Path | Role |
|---|---|
| [`packages/tobi-core`](packages/tobi-core) | Pure-Python core: `Protocol` service seams, built-in `CompactContextEngine`, `TurnMeta`, `ContextSegment`, `CloudApiCostModel`, and `ModelCapabilityProfile`. |
| [`packages/tobi-harness`](packages/tobi-harness) | Python microkernel: `tobi-app-server` (JSON-RPC 2.0 over `stdio` / `HTTP+WS`), SQLite `SessionStore`, reversible `ArchiveStore`, `PluginScope`, `tobi-plugin-host`, `Automations`, `BrowserSession`, OS sandboxes, and pure-Python tools. |
| [`packages/tobi-cli`](packages/tobi-cli) | Interactive & headless `tobi` CLI/TUI, `tobi acp` adapter, `tobi doctor`, `tobi connect`, `tobi plugin`, `tobi marketplace`, `tobi automation`, and `tobi daemon`. |
| [`packages/tobi-plugin-sdk`](packages/tobi-plugin-sdk) | Versioned pure-Python SDK (`plugin_api = "1"`) for out-of-process Stable Tier plugins running inside `tobi-plugin-host`. |
| [`apps/desktop`](apps/desktop) | **Tobi Desktop** (`@tobi-hq/desktop`, Electron + React + Vite + Tailwind) — pure JSON-RPC client with per-turn file cards, split Diff Review workbench, Interactive UI, Appearance Studio, plugins manager, and automations UI. |
| [`plugins/`](plugins) | Built-in & reference plugins: `plan-mode`, `subagent`, `golden-v1` conformance fixtures, and `tui-native-cpp` zero-dependency C++20 native TUI frontend. |
| [`assets/`](assets) | Brand SVG marks (`assets/brand/`) and Desktop showcase screenshots (`assets/screenshots/`). |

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
