# Tobi CLI & Slash Command Reference

> **Language:** English · [简体中文](zh-CN/COMMANDS.md)

This document specifies Tobi's **Claude Code-compatible CLI (`tobi`) and slash-command surface**, along with Tobi-exclusive Context, Archive, and Worktree commands.

Related documents:
- [../ARCHITECTURE.md](../ARCHITECTURE.md) — System architecture, `CompactContextEngine`, and universal Command Registry
- [PLUGINS.md](PLUGINS.md) — Unified plugin manifest, `tobi-plugin-sdk`, `tobi-plugin-host`, `SandboxSession`, Frontend UI, and federated Git Marketplace
- [AUTOMATIONS.md](AUTOMATIONS.md) — Scheduled & manual automations, Review Inbox, repo trust pinning, and OS background daemon specification
- [BROWSER.md](BROWSER.md) — Embedded Electron `WebContentsView` + pure-Python headless CDP browser automation, reverse client RPCs, and origin security
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 wire schemas (`command.list`, `command.execute`, `context.*`, `worktree.*`, etc.)
- [../README.md](../README.md) — Project overview and quick start
- [../AGENTS.md](../AGENTS.md) — Hard invariants (KV-prefix stability, Frozen Toolset, Pure-RPC Desktop)
- [../LICENSE](../LICENSE) / [../NOTICE](../NOTICE) — Apache-2.0 license and third-party notices

---

## 1. Universal Command Registry Architecture

To guarantee identical behavior across `tobi` CLI (`packages/tobi-cli`), `Tobi Desktop` (`apps/desktop`), and Remote-Control Web clients, Tobi implements a **server-side Universal Command Registry** inside `tobi-app-server`:

1. **Single Source of Truth (`command.list` / `command.execute`)**:
   - All core and plugin-provided slash commands register in `tobi-app-server` (or map directly to typed JSON-RPC methods documented in [PROTOCOL.md](PROTOCOL.md)).
   - Clients fetch the active command catalog—including name, aliases, argument schema, description, and whether it executes server-side or client-side—via `command.list`.
   - External ADEs running via `tobi acp` receive these same server-side slash commands automatically through ACP `available_commands_update`.
   - User-entered slash commands dispatch via `command.execute` (or their dedicated typed RPC).
2. **Client-Local Boundary (Strict UI-Only Set)**:
   - Only pure UI/terminal-local commands execute client-side:
     - `/help` (merges client-local UI commands with `command.list` from `tobi-app-server`)
     - `/copy` (copies last assistant response or selected block to the local OS clipboard)
     - `/theme` (switches client TUI/Desktop color theme)
     - `/vim` (toggles client input keybindings)
     - `/exit` / `/quit` (detaches/closes the current client without destroying persisted threads)
3. **KV-Prefix & Security Invariants**:
   - Slash commands **never** bypass `Frozen Toolset per Thread`, `Layered Memory Boundary`, or `No Mid-Task Container Switching`. Toolset or static-prefix changes take effect on new threads (or explicit `/clear`).

---

## 2. CLI Entrypoints, Subcommands & Flags (`packages/tobi-cli`)

### 2.1 Interactive & Session Entry

| Invocation | Behavior |
|---|---|
| `tobi` | Starts an interactive TUI session connected over loopback HTTP+WebSocket to the shared local `tobi-app-server` (`~/.tobi/run/server.json`, auto-launching one if none is running) for live sync with `Tobi Desktop` and other clients (unless `--isolated` is passed). |
| `tobi "<prompt>"` | Opens a new `Thread` and immediately starts Turn 1 with `"<prompt>"` in interactive mode. |
| `tobi -c` / `tobi --continue` | Attaches (`thread.attach`) to the most recently updated `Thread` for the current workspace. |
| `tobi -r [id\|name]` / `tobi --resume [id\|name]` | Resumes a specific `Thread` by `thread_id` or title, or opens an interactive thread picker when omitted. |

### 2.2 Headless & Pipeable Print Mode

| Invocation / Flag | Behavior |
|---|---|
| `tobi -p "<prompt>"` / `tobi --print "<prompt>"` | Runs a single non-interactive Turn and prints the result to `stdout`, then exits. Supports `stdin` piping (e.g., `cat file \| tobi -p "explain"` or `Get-Content file \| tobi -p "explain"`). |
| `--output-format <text\|json\|stream-json>` | Controls `-p` output: plain `text` (default), single `json` summary object (with token/cost telemetry), or newline-delimited `stream-json` `Item` events. |
| `--stdio-rpc` | Runs `tobi-app-server` directly over `stdio` JSONL for headless automation, CI, and benchmarks (see [PROTOCOL.md](PROTOCOL.md)). |

### 2.3 Management Subcommands

| Subcommand | Purpose |
|---|---|
| `tobi serve` | Starts standalone `tobi-app-server` bound to `127.0.0.1` with a pairing token. |
| `tobi acp` | Runs Tobi as an **Agent Client Protocol (ACP)** JSON-RPC 2.0 adapter over `stdio` for external ADEs (Zed, JetBrains, Neovim, etc.), sharing the same `tobi-harness` microkernel and `SessionStore`. |
| `tobi attach <thread_id\|url>` | Attaches a CLI client to an existing local or tunneled `tobi-app-server` `Thread` (`since_seq` replay + live stream). |
| `tobi remote-control` (alias `tobi rc`) | Displays/configures Remote-Control pairing info (`remote.info`: pairing token, loopback/tunnel URL, `tobi attach` command, and QR code). |
| `tobi mcp <list\|add\|remove\|status>` | Manages MCP server definitions (official Python SDK); changes apply to newly created threads. |
| `tobi plugin <list\|install\|uninstall\|enable\|disable\|configure\|reload\|init>` | Manages Stable Tier (`tobi-plugin-host` / `tobi-plugin-sdk`) and Kernel Tier (`PluginScope`) plugins, settings/secrets, and clean host reloads; tool/backend changes apply to new threads. |
| `tobi marketplace <sources\|add\|remove\|sync\|search>` | Manages federated Git-hosted marketplace index repositories (`~/.tobi/marketplaces/`) and searches pinned plugin packages. |
| `tobi automation <list\|run\|enable\|disable\|trust\|runs\|logs>` | Manages SQLite personal automations and SHA-256 trust-pinned `.tobi/automations/*.toml` workflows, triggers isolated worktree runs, and inspects Review Inbox outcomes. |
| `tobi daemon <install\|uninstall\|start\|stop\|status\|logs>` | Installs and manages the per-user OS background `tobi-app-server` service (Windows Task Scheduler, macOS `launchd`, Linux `systemd --user`) so scheduled automations run even when Desktop is closed. |
| `tobi doctor` | Runs `doctor.check` across Python `>= 3.11`, `git`, Windows shells (`Git Bash` / `pwsh >= 7.3`), `ripgrep`, OS sandboxes, and headless CDP browser binaries (Edge/Chrome/Chromium), offering `winget`/portable remediation on Windows. |
| `tobi connect [provider]` | Interactive guided setup wizard (Pi/OpenCode-style) writing `~/.tobi/config.toml` and `0600` `~/.tobi/credentials.json` (alias of `tobi auth login`). |
| `tobi auth <login\|logout\|status> [provider]` | Configures or inspects non-env multi-provider settings (`config.toml` + `0600` `credentials.json`). |
| `tobi tui <list\|probe> [id] [--json]` | Lists discovered built-in Python and pluggable native TUI frontends (`~/.tobi/plugins/registry.json`, workspace/repo `plugins/`, `TOBI_TUI_PLUGIN_DIRS`, `tobi.tui_frontends`), or probes a native frontend binary (`--probe`). |

Example ADE configuration snippet for `tobi acp` (e.g., Zed `agent_servers` or generic ACP client config):

```json
{
  "agent_servers": {
    "Tobi": {
      "command": "tobi",
      "args": ["acp"],
      "env": {}
    }
  }
}
```

### 2.4 Key CLI Flags

| Flag | Values / Behavior |
|---|---|
| `--provider <name>` | Selects a configured `[providers.<name>]` entry from `~/.tobi/config.toml` (or `<provider>/<model>` syntax via `--model`). |
| `--model <name>` | Selects the LLM model identifier for the new `Thread`. |
| `--profile <frontier-cloud\|midtier-fast\|local-vllm>` | Selects the `ModelCapabilityProfile` controlling prompt caching annotations and compaction strategy. |
| `--effort <low\|medium\|high\|max>` | Sets reasoning/search effort budget for supported models. |
| `--plan` | Starts the `Thread` with `plugins/plan-mode` active (`GoalSignalProvider` emits structured plan boundaries). |
| `--sandbox <read-only\|workspace-write\|danger-full-access>` | Sets the Codex-style `SandboxPolicy` (bound at thread start; never switched mid-task). |
| `--sandbox-backend <id>` | Selects a built-in or plugin-provided `SandboxBackend` (local OS, container, or remote/cloud; bound at thread start alongside `SandboxPolicy`). |
| `--permission-mode <ask\|auto\|full>` | Sets the corresponding UI security tier (`Read-Only / Ask`, `Sandbox Auto`, `Full Access`). |
| `--worktree` | Creates an isolated Git worktree for the `Thread` before Turn 1 (`worktree.create`). |
| `--isolated` | Runs an isolated private session without attaching to the shared local `tobi-app-server` (sets `TOBI_ISOLATED=1` for native TUI frontends). |
| `--bare` | Skips auto-discovery of plugins, MCP servers, skills, and `AGENTS.md` for fast, deterministic CI and benchmark runs. |
| `--tui <auto\|fullscreen\|inline>` | Selects interactive UI mode: `fullscreen` (Codex/Pi-style Textual alt-screen with clickable collapsibles & scrollbar), `inline` (scrollback REPL), or `auto` (fullscreen when TTY; overridable via `tui_mode` in `~/.tobi/config.toml`). |
| `--tui-frontend <python\|native\|auto\|id>` | Selects the TUI frontend plugin: `python` (default built-in Textual/inline), `native` (highest-priority available native binary, e.g. `native-cpp`), `auto` (prefers available native plugin, falls back to built-in Python), or an explicit frontend ID (overridable via `TOBI_TUI_FRONTEND` or `tui_frontend` / `[tui].frontend` in `config.toml`). |
| `--append-system-prompt <text>` | Appends extra instructions to the static system prefix at thread creation. |
| `-d` / `--debug [filter]` | Enables structured diagnostic logging on `stderr` (optionally filtered by subsystem, e.g., `rpc,compact,sandbox`). |

---

## 3. Claude Code-Compatible Built-in Slash Commands

### 3.1 Context & Session

| Command | Aliases | RPC Mapping | Compaction & KV Semantics |
|---|---|---|---|
| `/clear` | `/new`, `/reset` | `thread.create` | Starts a fresh `Thread` in the same workspace, cleanly applying any newly configured MCP/plugin/memory changes. |
| `/compact [instructions]` | `/fold` | `context.fold` | Triggers context compaction while keeping `horizon_step` monotonic and flushing raw steps to `ArchiveStore`. Optional `[instructions]` steer the compaction summary. |
| `/context` | — | `context.inspect` | Returns live context budget, `horizon_step`, active `FoldedSegmentItem`s, archived step IDs, KV hit rate, and Cloud API `cache_ttl` countdown (showing when zero-penalty folding is available). |
| `/resume [id\|name]` | — | `thread.list` + `thread.attach` | Lists or attaches to an existing `Thread`, replaying events via `since_seq`. |
| `/rewind [turn_id]` | `/checkpoint`, `/undo` | `turn.rollback` | Restores workspace state from the lightweight Git tree/ref checkpoint captured prior to `turn_id` and rolls back/forks thread turns cleanly. |
| `/fork [name]` | — | `thread.fork` | Branches a new `Thread` from the current canonical ledger & `horizon_step`, preserving the warm KV prefix up to the fork point. |
| `/rename <title>` | — | `thread.rename` | Updates the human-readable `Thread` title in `SessionStore` without touching LLM prompt messages. |
| `/btw <question>` | — | `context.btw` | Executes an **ephemeral KV-warm side-channel query** reusing the exact rendered prefix (`_rendered_cache`) and frozen toolset (`tool_choice="none"`), **without** appending to the canonical ledger or invalidating the main KV prefix. |
| `/export [filename]` | — | `command.execute` (`export`) | Exports canonical thread transcript, `FoldedSegmentItem` summaries, and telemetry via `tobi-app-server` RPC. |
| `/copy` | — | *(Client-local)* | Copies the latest assistant output (or active selection) to the local clipboard. |

### 3.2 Model, Mode & Settings

| Command | RPC Mapping | Behavior & KV Invariant |
|---|---|---|
| `/plan [task]` | `command.execute` (`plan`) | Toggles `plugins/plan-mode`. Structured plan steps feed `GoalSignalProvider` so completed plan phases become clean `FoldedSegmentItem` candidates. |
| `/model [model]` | `thread.configure` | Updates active model and `ModelCapabilityProfile`. Appends a compact state marker at the tail rather than rewriting the earlier static prefix. |
| `/effort [low\|medium\|high\|max]` | `thread.configure` | Adjusts reasoning effort for subsequent turns. |
| `/fast [on\|off]` | `thread.configure` | Toggles fast-tier/low-latency `ModelCapabilityProfile` settings (`midtier-fast` vs `frontier-cloud`). |
| `/permissions` | `thread.configure` | Inspects or adjusts `ApprovalPolicy` (`ask` / `auto` / `full`) and `execpolicy` allow-rules between turns. |
| `/sandbox` | `thread.configure` / `sandbox.session.status` | Inspects the bound `SandboxBackend`, `SandboxSession` health, and `SandboxPolicy` (`read-only`, `workspace-write`, `danger-full-access`). Policy/container switches are bound at thread start and never applied mid-task. |
| `/ports [list \| forward <remote> [local] \| stop <id\|remote>]` | `sandbox.port.list` / `sandbox.port.forward` / `sandbox.port.unforward` | Lists, creates, or stops loopback port-forwarding tunnels (`127.0.0.1`) on the active thread's `SandboxSession`. |
| `/connect [provider\|list]` | `command.execute` (`connect`, alias `/provider`) | Opens the interactive provider setup wizard (in TTY) or switches the active `Thread` to a configured provider. |
| `/config [key=val]` | `config.get` / `config.set` | Reads or updates persistent Tobi configuration (`~/.tobi/config.toml`). |
| `/init` | `command.execute` (`init`) | Generates or updates starter `AGENTS.md` and `.tobi/rules/` templates for the workspace. |
| `/memory` | `command.execute` (`memory`) | Inspects or edits `AGENTS.md`, `.tobi/rules/`, and `~/.tobi/memory/<repo>/`. **Mid-thread edits write to disk only** and take effect in the static prefix of the next `Thread`. |

### 3.3 Tools, Extensions & Ecosystem

| Command | Aliases | RPC Mapping | Behavior & Frozen Toolset Rule |
|---|---|---|---|
| `/mcp` | — | `mcp.list` / `command.execute` (`mcp`) | Lists connected MCP servers, health, and tool counts; adds/toggles servers. **Tool-schema changes apply only to new threads or after `/clear`**, preserving the Frozen Toolset per Thread. |
| `/plugins` | `/plugin` | `plugin.list` / `marketplace.search` / `command.execute` (`plugin`) | Lists installed plugins (`tobi-plugin-host` & `PluginScope`), searches federated Git marketplaces, installs/configures/toggles plugins, and preserves Frozen Toolset per Thread (toolset changes apply to new threads or via `/reload --apply`). |
| `/reload [--apply \| thread]` | `/reload-plugins` | `command.execute` (`reload`) -> `plugin.reload` / `thread.reload` | **Default (`/reload`)**: Performs a clean runtime reload of plugins, themes, UI slots, and commands (`plugin.reload`) with **zero KV-cache penalty** on the active thread, reporting `toolset_changed` / `static_prefix_changed` / `ttl_expired`. **With `--apply` (`thread`)**: Invokes `thread.reload` to fork a seamless continuation thread preserving canonical history, compacted context state, and the bound `SandboxSession`, re-freezing newly installed tools and `AGENTS.md` (with `kv_penalty_free = true` when `ttl_expired` or unchanged). |
| `/skills` | — | `command.execute` (`skills`) | Lists discovered `SKILL.md` skills and their static/lazy token footprint. |
| `/agents` | — | `command.execute` (`agents`) | Lists `plugins/subagent` profiles and live in-thread subagent runs (opens the Desktop Tasks & Subagents tab when run with no args). |
| `/tasks` | `/bg` | `command.execute` (`tasks`) -> `task.*` | Lists, tails logs (`logs <id>`), or stops (`kill <id>`) background shell tasks (opens the Desktop Tasks & Subagents tab when run with no args). |
| `/hooks` | — | `command.execute` (`hooks`) | Inspects registered `PluginScope` middleware hooks across `tools/pre-execute`, `llm/before-request`, and `llm/after-response`. |

### 3.4 Inspection, Remote & Diagnostics

| Command | Aliases | RPC Mapping | Behavior |
|---|---|---|---|
| `/diff` | — | `git.diff` | Displays current workspace diff via `tobi-app-server` (never local Desktop `fs`). |
| `/review [scope]` | — | `command.execute` (`review`) | Launches a structured code review over the working tree diff or commit range via `plugins/subagent` or a dedicated review turn. |
| `/cost` | `/usage`, `/stats` | `context.inspect` / `TelemetryItem` | Summarizes **complete** token accounting (main turns + compaction calls), cached vs. uncached vs. cache-write vs. output tokens, USD spend, `cache_saved_usd`, and `cache_ttl` status. |
| `/status` | — | `command.execute` (`status`) | Displays `Thread` ID, `seq_id`, model profile, sandbox mode, frozen toolset digest, and server connection state. |
| `/doctor` | — | `doctor.check` | Runs cross-platform runtime health checks (Python, `git`, Windows shell priority, `ripgrep`, sandbox backend). |
| `/remote-control` | `/rc`, `/teleport` | `remote.info` | Returns pairing token, `127.0.0.1` / tunnel URL, ready-to-paste `tobi attach` command, and QR payload. |
| `/help` | — | *(Client-local + `command.list`)* | Merges client-local UI commands with server-registered commands from `command.list`. |
| `/theme` | — | *(Client-local)* | Changes TUI or `Tobi Desktop` visual theme. |
| `/vim` | — | *(Client-local)* | Toggles Vim editing mode in the client input box. |
| `/exit` | `/quit` | *(Client-local)* | Exits CLI or closes client window; persisted threads remain resumable via `/resume` or `tobi -r`. |

---

## 4. Tobi-Exclusive Bonus Slash Commands

These commands expose Tobi's `CompactContextEngine`, `ArchiveStore`, and isolated Git worktree primitives directly in every client:

| Command | RPC Mapping | Description |
|---|---|---|
| `/pin <segment_id\|step_range>` | `context.pin` (`pinned: true`) | Marks a `ContextSegment` (or step range) as `pinned`, keeping it uncompressed regardless of context capacity pressure. |
| `/unpin <segment_id>` | `context.pin` (`pinned: false`) | Clears a manual pin so `CompactContextEngine` can include the segment in subsequent compaction passes. |
| `/archive <step_id...>` | `archive.get` | Fetches and displays raw, unredacted command inputs, exit codes, and outputs from `~/.tobi/sessions/<id>/steps/step_<N>.txt` without inserting them into the live LLM prompt. |
| `/worktree [new\|list\|apply\|remove]` | `worktree.create` / `worktree.list` / `worktree.apply` / `worktree.remove` | Creates, lists, merges/applies, or cleans up isolated Git worktrees bound to `Thread` sessions so parallel tasks never collide on the same working directory. |
| `/automations [run <id>\|runs]` *(alias `/auto`)* | `automation.list` / `automation.run.trigger` / `automation.run.list` | Lists configured/repo-shared automations (and trust state), triggers an isolated worktree run, or inspects Review Inbox runs. |
| `/browser [open <url>\|status\|takeover\|resume\|clear]` | `browser.*` / `client.browser.*` | Inspects active `BrowserSession` (`electron_webcontents` or `headless_cdp`), navigates to an `http`/`https` URL (subject to origin `PendingApproval`), yields or resumes user control (`takeover`/`resume`), or clears isolated `persist:tobi-browser` storage (`browser.session.clear_data`). |
