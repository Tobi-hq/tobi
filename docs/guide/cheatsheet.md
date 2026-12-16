# Tobi One-Page Cheatsheet

> Back to: [User Guide Home](index.md) · [Beginners Guide](beginners.md) · [Fast Migration Guide](migrating.md)

---

## 1. Tobi Desktop Keyboard Shortcuts

> Search and rebind shortcuts under **Settings › Keyboard** (items marked `*` support custom rebinding).

| Shortcut | Action | Notes |
|---|---|---|
| `Ctrl+K` `*` | Open Command Palette | Search threads, files, settings, and slash commands |
| `Ctrl+Shift+P` | Open Command Palette (command mode) | When unbound elsewhere |
| `Ctrl+N` `*` | New Thread | Starts a fresh `Thread` in the active project |
| `Ctrl+B` `*` | Toggle Left Rail | Show/hide projects and threads sidebar |
| `Ctrl+J` `*` / `Ctrl+Shift+B` | Toggle Right Inspector | Show/hide Review, Files, Terminal, Browser, Tasks |
| `Ctrl+T` | New Inspector Tab | Opens the `+` tool launcher when a thread is active |
| `Ctrl+,` `*` | Toggle Settings | Jump straight to Settings |
| `Ctrl+Shift+/` (`?`) | Open Keyboard Settings | Inspect or rebind shortcuts |
| `Alt+↑` / `Alt+↓` | Previous / Next Thread | Cycle through threads in the sidebar |
| `Ctrl+[` / `Ctrl+]` | Navigate Back / Forward | Step through recent views and threads |
| `Alt+Shift+P` | Pin / Unpin Active Thread | — |
| `Ctrl+Alt+A` | Archive Active Thread | Preserved under **Settings › Archived Sessions** |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` `*` | Zoom In / Out / Reset | — |

---

## 2. High-Frequency Slash Commands (Desktop & CLI)

### Conversation, Rollback & Side-Channel
| Command | Aliases | Purpose |
|---|---|---|
| `/clear` | `/new`, `/reset` | Start a clean thread (picks up updated MCP / plugin / memory config) |
| `/resume [id\|name]` | — | Resume an existing thread with lossless `seq_id` replay |
| `/rewind [turn_id]` | `/checkpoint`, `/undo` | Roll back the workspace to the Git checkpoint before that turn |
| `/fork [name]` | — | Fork a new thread preserving conversation history & warm KV prefix |
| `/rename <title>` | — | Rename the active thread |
| `/btw <question>` | — | Ephemeral read-only side question (reuses warm prefix, never mutates ledger) |
| `/export [filename]` | — | Export conversation markdown, folded summaries, and telemetry |

### Context & Reversible Archive (Tobi Signature)
| Command | Aliases | Purpose |
|---|---|---|
| `/compact [instructions]` | `/fold` | Fold older turns with optional focus instructions; raw steps archived |
| `/context` | — | Inspect token budget, `horizon_step`, KV hit rate, and `cache_ttl` countdown |
| `/pin <id\|range>` | — | Pin critical segments so compaction never folds them |
| `/unpin <id>` | — | Unpin a segment |
| `/archive <step_id...>` | — | Inspect raw unedited inputs & outputs for folded steps |

### Modes, Security & Configuration
| Command | Purpose |
|---|---|
| `/plan [task]` | Toggle Plan Mode (read-only plan before editing) |
| `/model [model]` | Switch active model (appends marker without busting earlier static prefix) |
| `/effort [low\|medium\|high\|max]` | Set reasoning effort level |
| `/fast [on\|off]` | Toggle low-latency fast preset |
| `/permissions` / `/sandbox` | Inspect or adjust approval policy and sandbox status |
| `/connect [provider]` | Configure or switch model providers |
| `/config [key=val]` | Read or persist TOML config keys |
| `/init` | Generate starter `AGENTS.md` and `.tobi/rules/` templates |
| `/memory` | Edit project/user memory files on disk (applies to new threads) |

### Tools, Workspaces & Diagnostics
| Command | Aliases | Purpose |
|---|---|---|
| `/mcp` | — | Inspect/manage MCP servers (applies to new threads) |
| `/plugins` | `/plugin` | Manage plugins & marketplaces (applies on new thread or `/reload --apply`) |
| `/reload` | `/reload-plugins` | Hot-reload plugin UI / themes / commands (zero KV penalty) |
| `/reload --apply` | — | Fork continuation thread in place with newly frozen toolset |
| `/worktree [new\|list\|apply\|remove]` | — | Create, list, merge, or clean up isolated Git worktrees |
| `/automations [run <id>\|runs]` | `/auto` | Inspect/trigger automations and Review Inbox |
| `/browser [open <url>\|status\|takeover\|resume\|clear]` | — | Drive isolated browser session or hand off login/CAPTCHA |
| `/diff` / `/review [scope]` | — | View Git diff or run structured code review |
| `/cost` / `/status` / `/doctor` | `/usage`, `/stats` | View honest cost & cache telemetry, session status, and environment health |
| `/remote-control` | `/rc`, `/teleport` | Print pairing token and remote attach instructions |

### Client-Local UI Commands
> These 5 commands affect only the local client window:  
`/help` · `/copy` · `/theme` · `/vim` · `/exit` (`/quit`)

---

## 3. Finding Things in Desktop Settings (`Ctrl+,`)

| Sidebar category | What lives here |
|---|---|
| **General** | Language, theme/typography, startup defaults, **Sandbox Backend & Command Permissions** (`local-os` / `docker`, honest badge, `[permissions]`, `[sandbox.env]`, `[sandbox.docker]`) |
| **Models** | Default models per role, provider setup/testing, model list sync, OS credential vault badge (DPAPI / Keychain / Secret Service / `0600`) |
| **Context & Memory** | **Agent Loop & Compaction** (`[agent]` max steps & loop breaker, `[agent.subagents]`, `[compaction]` ratios & window) |
| **Shell** | **Tools & Search Limits** (preferred shell, `read_max_lines`, timeout, require-read-before-edit, `extra_skip_dirs`), plus macOS/Linux **`tobi` PATH installer** |
| **Usage** | Cost budgets and custom pricing overrides |
| **Server** | `tobi-app-server` transport status, local/remote connection details, and daemon restart |
| **Keyboard** | Search and rebind all Desktop keyboard shortcuts |
| **Automations** | OS daemon status, default worktree isolation, and cost guardrails |
| **Plugins & Extensions** | Installed plugin settings, allowlisted secrets, and custom settings panels |
| **Archived Sessions** | Search, reopen, restore, or permanently delete archived threads |
| **Advanced** | **Network Resilience, Pricing & Trace** (`[retry]`, `[pricing].offline`, `[trace]` redaction), **Doctor Check**, diagnostics export, and reset |
| **Credits** | Rendered `CREDITS.md` open-source acknowledgments, third-party `NOTICE`, and Apache-2.0 `LICENSE` |

---

## 4. `tobi` CLI Quick Reference

```bash
# Daily interactive use & session resume
tobi                         # Launch interactive TUI (attaches to shared tobi-app-server)
tobi "Check why login fails" # Start a new thread with an initial prompt
tobi -c                      # Continue the most recent thread in this directory
tobi -r [id|name]            # Resume a specific thread
tobi attach <thread_id|url>  # Attach live to a running local or remote session

# Headless & CI pipelines
tobi -p "Summarize diff" --output-format json --bare
cat error.log | tobi -p "Find root cause" --output-format stream-json

# Server, IDE integration & background daemon
tobi serve                   # Run standalone tobi-app-server (127.0.0.1 + pairing token)
tobi acp                     # Run ACP stdio adapter for Zed / JetBrains / Neovim
tobi remote-control          # Show remote URL & pairing token
tobi daemon install          # Install OS user daemon for offline scheduled automations

# Diagnostics & extensions
tobi doctor                  # Check Python / Git / Windows shells / rg / sandbox / browser
tobi connect                 # Interactive provider & credential wizard
tobi mcp list                # Manage MCP servers
tobi plugin list             # Manage plugins
tobi marketplace search <q>  # Search federated Git plugin marketplaces
```

Common flags: `--provider` · `--model` · `--profile <frontier-cloud|midtier-fast|local-vllm>` · `--effort <low|medium|high|max>` · `--plan` · `--sandbox <read-only|workspace-write|danger-full-access>` · `--sandbox-backend <local-os|docker|id>` · `--permission-mode <ask|auto|full>` · `--worktree` · `--isolated` · `--bare` · `--tui <auto|fullscreen|inline>` · `--tui-frontend <python|native|auto|id>`.

See the complete specification in [CLI & Slash Commands Reference](../COMMANDS.md).
