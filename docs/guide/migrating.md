# Track B: Coming from Another Harness? Fast Migration Guide

> **Who this is for:** You already use **Claude Code**, **Codex (CLI / Desktop)**, **OpenCode**, or **Cursor / Windsurf Agent** every day. You don't need an intro to tool loops—you just want a **3-minute** mental model map, key workflow differences, and Tobi's unique capabilities.  
> **New to coding agent harnesses?** Start with the step-by-step **[Track A: Beginners Guide →](beginners.md)**.

---

## 1. 1-Minute Concept & Workflow Map

| Harness capability | Typical approach elsewhere | Tobi's counterpart & key enhancements |
|---|---|---|
| **Repo rules & memory** | `CLAUDE.md` / `.cursorrules` | **`AGENTS.md` + `.tobi/rules/` + `/init`**. Static prefix loads once at `Thread` creation; mid-thread `/memory` edits write to disk only without busting active KV cache. |
| **Context compaction** | Hard truncation or in-place history mutation | **`CompactContextEngine` + `ArchiveStore`**. `/compact [instructions]` advances `horizon_step` monotonically while flushing raw outputs to `~/.tobi/sessions/<id>/steps/step_<N>.txt`—expandable anytime via chips or `/archive`, with `/pin` protection. |
| **Side questions** | Open a new tab and lose context | **`/btw <question>` (or Inspector `Side Question` tab)**. Reuses the current thread's warm KV prefix read-only (`tool_choice="none"`) with zero ledger mutation. |
| **Undo bad edits** | Manual `git checkout` | **`/rewind [turn_id]` (or `turn.rollback` in Review)**. Captures lightweight Git tree/ref checkpoints before every mutating turn for deterministic workspace rollback. |
| **Parallel tasks** | Manually clone extra directories | **`/worktree [new\|list\|apply\|remove]` + `/fork`**. `/fork` branches reasoning off a warm KV prefix; `/worktree` isolates filesystems cleanly. |
| **Permissions & sandbox** | `ask / auto-edit / full-auto` | **3 orthogonal tiers** (`Read-Only / Ask`, `Sandbox Auto`, `Full Access`) + **honest `sandbox_enforcement` reporting** + `local-os` / `docker` backends. |
| **MCP & plugin reload** | Mutate live tools mid-conversation | **Frozen Toolset per Thread**. **`/reload`** hot-refreshes UI/themes/commands with zero KV penalty; **`/reload --apply`** forks an in-place continuation thread with newly frozen tools. |
| **Headless / CI runs** | `claude -p --output-format stream-json` | **`tobi -p "<prompt>" --output-format <text\|json\|stream-json> --bare`**, with stdin piping. |
| **External IDE bridge** | Custom per-IDE plugins | **`tobi acp`** (Agent Client Protocol over `stdio`), letting Zed, JetBrains, and Neovim share the exact same `tobi-harness` kernel. |
| **CLI + Desktop sync** | Separate siloed sessions | **`tobi-app-server` (Loopback HTTP + WS)**. Desktop, `tobi` CLI, native C++ TUI, and `tobi attach` share monotonic `seq_id` event streams and mirrored approvals. |

---

## 2. Six "Tobi-Way" Design Decisions Worth Knowing Up Front

A few behaviors in Tobi differ deliberately from other harnesses—nearly all exist to protect **KV-cache hit rates**, **reversibility**, and **honest security/cost reporting**.

### ① Why don't new MCP servers, plugins, or memory edits mutate the current turn? — KV-Prefix Stability

On frontier APIs, mutating the system prompt or tool schemas mid-conversation invalidates the entire prompt KV cache from token 0 onward, spiking TTFT and cost. Tobi enforces two hard invariants:

- **Static Prefix Only at Start**: `AGENTS.md`, `.tobi/rules/`, and memory index entries load once when a `Thread` begins. Mid-thread `/memory` writes go to disk only and activate on the next thread (or `/clear`).
- **Frozen Toolset per Thread**: A thread's tool schema list stays frozen for its lifetime. After installing or changing plugins/MCPs, pick the right reload:
  - **`/reload`**: Hot-refreshes plugin UI views, themes, and slash commands with **zero KV-cache penalty**.
  - **`/reload --apply`**: Runs `thread.reload` to fork a **seamless continuation thread** preserving history, compacted segments, and bound `SandboxSession` while freezing the updated toolset (even `kv_penalty_free = true` if the upstream TTL already expired).

### ② Reversible Context Management: Lossless Folding, Never Blind Deletion

Instead of silently truncating stack traces when approaching the context window, `CompactContextEngine` gives you fine-grained control:

- **Focused compaction**: `/compact preserve only the auth refactor decisions and test results`
- **Full raw archives**: Displaced turns flush to `~/.tobi/sessions/<id>/steps/step_<N>.txt` before folding. Click any `[Folded: ...]` chip or run `/archive 12 13` (`archive.get`) to inspect raw tool inputs/outputs without re-inflating prompt tokens.
- **Pin & observe TTL**: Lock critical conclusions with `/pin <id>` (`/unpin <id>`); inspect `horizon_step`, KV hit rate, and upstream `cache_ttl` countdown with `/context` before folding.
- **Error-segment lifecycle**: Active failures remain visible inside `keep_recent_turns` so the model can self-heal, then compact cleanly once outside the window.

### ③ Honest Sandbox Reporting & 5-Tier Cost Telemetry

- **Honest `sandbox_enforcement`**: Reports real `isolation_level` (`os_enforced`, `process_job_only`, or `none`). On Windows without containers, `local-os` honestly shows **Process Controls + Approval Gate** instead of pretending to be an OS container; switch to **`docker`** under **Settings › General › Sandbox Backend & Command Permissions** for container-isolated CPU/RAM/PID/network limits.
- **Honest `CostModel` (`PricingResolver`)**: Resolves `user_override` → `gateway_live` → `remote_cache` → `bundled` → `estimated_ratio`. On `estimated_ratio` fallback, `TelemetryItem` emits `null` (`n/a` in UI) instead of guessing USD totals.
- **Honest Tool States**: Cancelled or failed `tool_call` items render accurately as amber (`cancelled`) or red (`failed`), with live streaming output for shell commands.

### ④ One Microkernel, Multi-Client Sync, Native C++ TUI & `tobi acp`

- **Shared Server Discovery**: `tobi serve` (or auto-launch) binds `127.0.0.1` and writes `~/.tobi/run/server.json` with a pairing token. Run `/remote-control` (`tobi rc`) for ready-to-paste remote attach commands.
- **C++20 Native TUI + Python TUI**: Switch frontends with `tobi --tui-frontend native` (or `auto`), or add `--isolated` / `--bare` for standalone benchmarks and CI.
- **ACP Integration (`tobi acp`)**: Connect Zed or other ACP-compatible editors directly to Tobi:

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

### ⑤ Visual TOML Settings: Zero Manual Config Editing Needed

All user (`~/.tobi/config.toml`) and project (`.tobi/config.toml`) settings are exposed in **Tobi Desktop Settings (`Ctrl+,`)** over `config.get` / `config.set`:

| Settings location | `config.toml` section(s) | Visual controls available |
|---|---|---|
| **General › Sandbox Backend & Permissions** | `[permissions]`, `[sandbox.env]`, `[sandbox.docker]` | `local-os` / `docker` switch + honest badge; `allow` / `ask` / `deny` command rules; env allow/deny lists; Docker image, network, memory/CPU/PID limits |
| **Models › Providers** | `[providers.*]` + OS Keychain/DPAPI | Native wire protocols (OpenAI Responses/Chat, Anthropic Messages, Google Gemini), cache TTL/thresholds, live model sync, real `credential_backend` badge |
| **Context & Memory › Agent Loop & Compaction** | `[agent]`, `[agent.subagents]`, `[compaction]` | `max_steps`, `max_tokens`, `temperature`, loop warning/breaker thresholds, subagent limits, compaction ratios & recent-turn window |
| **Shell › Tools & Search Limits** | `[shell]`, `[tools]`, `[tools.search]` | Preferred shell (Git Bash / `pwsh` / WSL2 / `zsh` / `fish`; `powershell.exe` 5.1 & `cmd.exe` blacklisted on Windows), `read_max_lines`, command timeout, require-read-before-edit, `extra_skip_dirs` |
| **Advanced › Network Resilience, Pricing & Trace** | `[retry]`, `[pricing]`, `[trace]` | Retry attempts & backoff, `[pricing].offline` toggle, custom trace redaction patterns & sensitive env lists |

> [!TIP]
> You can also run `/config [key=val]` from the composer or Command Palette (`Ctrl+K`). Every non-UI slash command (everything except `/help`, `/copy`, `/theme`, `/vim`, `/exit`) executes on `tobi-app-server` for 100% Desktop/CLI parity.

### ⑥ Background Automations Worktree Inbox & Isolated Browser

- **Automations + `tobi daemon`**: Install the OS user service via `tobi daemon install` (Windows Task Scheduler / macOS `launchd` / Linux `systemd --user`) so cron, file-watch, git-event, and webhook triggers keep running even when Desktop is closed. Mutating runs execute in isolated Git worktrees and land in the Review Inbox; repo-shared `.tobi/automations/*.toml` files remain disabled until SHA-256 trust-pinned.
- **Dual-Backend `BrowserSession`**: Uses Electron `WebContentsView` (`persist:tobi-browser`) in Desktop and pure-Python headless Edge/Chrome CDP in CLI/CI, enforcing origin-scoped `PendingApproval` and clean user takeover (`browser_wait_for_user`) for logins/CAPTCHAs/payments.

---

## 3. Ready-to-Use Advanced Workflows

### Workflow 1: Parallel Features Without Cross-Contamination

```text
# 1. Create an isolated worktree from the current thread (or launch CLI with --worktree)
/worktree new feature/auth-refactor

# 2. Or fork a parallel hypothesis off the already-warm KV prefix
/fork experiment-b
```

Review and merge cleanly from Desktop's **Review** pane or `/worktree apply` / `remove`.

### Workflow 2: Headless CI / Script Pipelines

```bash
# Skip plugins/MCP/AGENTS.md discovery (--bare), pipe a diff, emit structured JSON
git diff main | tobi -p "Review this diff by blockers, risks, and suggestions" --output-format json --bare

# Stream structured JSON events for orchestrators:
tobi -p "Run tests and summarize failures" --output-format stream-json --sandbox read-only
```

### Workflow 3: Diagnose Odd Agent Runs with Redacted `trace.export`

Click the top telemetry bar in **Tobi Desktop** to open the **Telemetry Drawer**, then click **Export Diagnostics Trace › JSON / Markdown**. Secrets and sensitive env vars are stripped automatically according to `[trace]`, preserving step durations, folded segments, and KV-cache stats.

### Workflow 4: MCP Servers, Marketplaces & Custom Plugins

```bash
tobi mcp list / add / status
tobi marketplace sync && tobi marketplace search <query>
tobi plugin init     # Scaffolds a Stable Tier tobi-plugin-sdk v1 plugin
```

Want to build custom `@` mention providers, themes, declarative UI cards, or cloud sandbox backends? Continue to the **[Plugin Developer Guide →](../plugins/index.md)**.

---

**Next:**
- **[One-Page Cheatsheet (Shortcuts / Commands / Settings / CLI) →](cheatsheet.md)**
- **[Full CLI & Slash Command Reference →](../COMMANDS.md)**
