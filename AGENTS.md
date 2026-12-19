# AGENTS.md — Tobi Engineering & Contributor Guide

This repository contains **Tobi** (`github.com/tobi-hq/tobi`, mascot: black-eared kite / 黑耳鸢, *Milvus migrans lineatus*), an open-source, model-agnostic coding agent harness featuring `tobi-app-server`, a Python `asyncio` microkernel, the built-in `CompactContextEngine`, and **Tobi Desktop**.

---

## 1. Repository & Package Map

| Component | Path | Role |
|---|---|---|
| Core Engine | `packages/tobi-core` | Pure Python context engine (`CompactContextEngine` ledger, monotonic compaction, `TurnMeta`, `ContextSegment`, `CostModel`, `ModelCapabilityProfile`) |
| App Server & Kernel | `packages/tobi-harness` | `tobi-app-server` (JSON-RPC 2.0 over `stdio` / `HTTP+WS`), `PluginScope`, service seams, `ArchiveStore`, sandbox & pure-Python tools |
| Plugin SDK | `packages/tobi-plugin-sdk` | Stable Tier (`plugin_api = "1"`) Python SDK for community plugins, `SandboxBackend` / `SandboxSession`, declarative UI, and providers |
| CLI Client | `packages/tobi-cli` | `tobi` command-line client, headless/CI runner, first-run Doctor Check |
| Desktop UI | `apps/desktop` | `Tobi Desktop` (`@tobi-hq/*`, Electron + React + Vite + Tailwind); pure RPC client to `tobi-app-server` |
| Built-in Plugins | `plugins/` | Reference plugins: `plan-mode`, `subagent`, `golden-v1`, `tui-native-cpp` |
| Overview | [README.md](README.md) | Project introduction, architectural pillars, and roadmap |
| Architecture | [ARCHITECTURE.md](ARCHITECTURE.md) | System diagram, Python `Protocol` service seams, context compaction engine, security model, and cross-platform rules |
| Wire Protocol | [docs/PROTOCOL.md](docs/PROTOCOL.md) | `tobi-app-server` JSON-RPC 2.0 spec (`Thread`/`Turn`/`Item`, `seq_id` replay, approvals, workspace RPCs) |
| Plugin & Marketplace Spec | [docs/PLUGINS.md](docs/PLUGINS.md) | Unified `tobi-plugin.toml` manifest, `tobi-plugin-sdk`, `tobi-plugin-host`, `SandboxSession`, Frontend UI, and Git Marketplace |
| Automations & Daemon Spec | [docs/AUTOMATIONS.md](docs/AUTOMATIONS.md) | Cron/manual scheduler, isolated worktree Review Inbox, `.tobi/automations/*.toml` SHA-256 trust pinning, and `tobi daemon` |
| Browser Automation Spec | [docs/BROWSER.md](docs/BROWSER.md) | Dual-backend `BrowserSession` CDP automation (`WebContentsView` + pure-Python headless Edge/Chrome) and origin security |
| Command Surface | [docs/COMMANDS.md](docs/COMMANDS.md) | Claude Code-compatible CLI flags, server-registered slash commands, and Tobi-exclusive commands |
| Legal & Credits | [LICENSE](LICENSE), [NOTICE](NOTICE), [CREDITS.md](CREDITS.md) | Canonical Apache License 2.0, third-party attributions, and open-source acknowledgments |

---

## 2. Hard Architectural Invariants (Automated & Review Gates)

1. **KV-Prefix Stability & Monotonic Prefix**:
   - `horizon_step` MUST advance strictly monotonically forward; never rewrite or mutate already-committed folded prefix blocks.
   - Static prefix context (system prompt, `AGENTS.md`, `.tobi/rules/`, and memory index) is loaded once at thread start. Mid-thread memory updates MUST be written to disk only—never injected back into the static prefix mid-thread.
   - Compaction summarization calls MUST reuse the exact rendered prefix and frozen tool schema so upstream KV caches remain warm.
   - `ProviderTransport` native wire protocols (OpenAI Responses, Anthropic Messages, OpenAI Chat Completions, Google Gemini) MUST preserve `cache_control`, `thinking`/`thoughtSignature`, `reasoning_content`, and `prompt_tokens_details` verbatim without opaque wrapper stripping.

2. **Frozen Toolset per Thread**:
   - Tool definitions and schemas are frozen for the lifetime of a `Thread`.
   - Hot-loaded MCP servers or Python plugins apply ONLY to new threads or explicit thread restarts—never mutate active tool schemas mid-thread.

3. **Pure RPC Frontend (`apps/desktop`)**:
   - `apps/desktop` (`Tobi Desktop`) MUST NEVER read workspace files, run Git commands, read diffs, or access step archives via Node `fs` or `child_process`.
   - All workspace, archive, approval, and rollback operations MUST flow through `tobi-app-server` JSON-RPC 2.0 methods (`fs.list`, `fs.read`, `git.status`, `git.diff`, `archive.get`, `turn.rollback`) so local Desktop and Remote-Control / Web clients behave identically.

4. **Append-Only Canonical Ledger & Reversible `ArchiveStore`**:
   - Never mutate canonical thread history in place; `ContextEngine` produces rendered prompt views without altering the underlying ledger.
   - Displaced turns MUST be persisted reversibly via `ArchiveStore` at `~/.tobi/sessions/<id>/steps/step_<N>.txt` before folding or dropping from the active prompt.
   - Record structural `TurnMeta` (`tool_name`, `file_paths`, `is_edit`, `ok`) directly from tool execution—never infer edit/tool semantics from bash command regexes.
   - **Error-Segment Lifecycle**: Heuristic error segments (`has_error=True`) remain visible while fresh inside `keep_recent_turns` so active failure traces stay in context; once outside the recent window, they compact cleanly with raw errors preserved in `ArchiveStore` and `pinned=True` always kept.

5. **Reversible Plugin Lifecycle & Compatibility**:
   - **Stable Tier** community plugins MUST target `tobi-plugin-sdk` (`plugin_api = "1"`, additive-only wire protocol) inside `tobi-plugin-host` using the single shared plugin environment (`~/.tobi/plugin-env/`), never importing `tobi_harness.*` internals; Tobi also supports the open **Agent Plugins** standard (`agent-plugins.org` v1.0/v1.1) for portable `plugin.json` / `mcp.json` / `hooks.json` bundles. **Kernel Tier** in-process plugins (`PluginScope` / `async def apply(ctx: PluginContext)` via `contextlib.AsyncExitStack`) are reserved strictly for deep microkernel seams (`ContextEngine`, `GoalSignalProvider`, `CostModel`, `ModelCapabilityProfile`, `ProviderTransport`, synchronous `llm/*` hooks).
   - Use **MCP** (official Python SDK) for out-of-process external tool servers.
   - Frontend `iframe` plugins and HTML widgets MUST run sandboxed (`<iframe sandbox="allow-scripts">`, never `allow-same-origin`, `allow-top-navigation`, or Electron IPC), and plugin secrets MUST be stored by `tobi-app-server` and injected strictly per `[secrets]` manifest allowlist.
   - **Zero-Knowledge Secret Prompts & Deferred Reload**: Model-triggered `plugin(action="request_secrets")` MUST render only manifest-declared `[secrets]` keys and write submitted values via `plugin.secret_prompt.resolve` directly to `SecretStore`—plaintext secrets MUST NEVER enter model context, event streams, canonical ledgers, or `ArchiveStore`. Model-triggered `plugin(action="reload_thread")` MUST execute only after the active turn finishes so the in-flight Frozen Toolset and KV prefix remain intact.

6. **Cross-Platform Tooling & Windows Rules**:
   - Core tools (`read_file`, `apply_patch`, `grep`, `glob`, `archive`) MUST be pure Python—zero POSIX `base64` shell hacks or Unix-only pipeline assumptions.
   - Windows shell resolution priority: user preference > `Git Bash` > `pwsh >= 7.3` (`-NoProfile -NonInteractive`, UTF-8) > `WSL2`.
   - **Explicitly blacklist `powershell.exe` (Windows PowerShell 5.1) and `cmd.exe`** as agent execution shells.
   - All subprocess spawns MUST route through `tobi_harness.sandbox.subproc` (`stdin=DEVNULL` by default to prevent `WinError 6: invalid handle`, and `CREATE_NO_WINDOW` on Windows to prevent console window flashes under Electron).
   - Cancel or timeout of a `Turn` MUST perform full process-tree cleanup (Windows Job Objects / `psutil` recursive termination; POSIX process groups).

7. **Codex-Style 3-Tier Security & Checkpoints**:
   - Enforce the 3 canonical UI security tiers (`SandboxPolicy` × `ApprovalPolicy`): `Read-Only / Ask`, `Sandbox Auto` (`workspace-write` + `on-request`), and `Full Access`.
   - Capture lightweight Git tree/ref Turn Checkpoints to support deterministic `turn.rollback`.
   - Never switch sandbox modes or containers mid-task within an active thread.
   - **Non-Local Sandbox Restart Safety**: Persisted threads with `sandbox_backend != "local-os"` MUST lazily reconnect to their persisted backend with original `sandbox_config` on rehydration and fail explicitly if unavailable—NEVER silently fall back to host `local-os`.
   - Mutating background automations MUST default to isolated Git worktrees landing in `needs_review`, and repo-shared `.tobi/automations/*.toml` MUST remain disabled until explicitly trusted by SHA-256 content hash.
   - Embedded browser automation MUST run inside an isolated partition (`persist:tobi-browser`) with zero pairing-token/Electron-IPC exposure, auto-hide beneath `PendingApproval`/permission/settings modals, enforce strict `http`/`https` allowlisting + origin-scoped `PendingApproval`, and hand off login/CAPTCHA/payment directly to the user (`browser_wait_for_user`) without bypasses.

8. **Command Surface & Parity**:
   - All non-UI slash commands MUST live in `tobi-app-server`'s server-side command registry (`command.list` / `command.execute`) so `tobi` CLI, `Tobi Desktop`, and Remote-Control share identical behavior; client-local commands are limited strictly to pure UI actions (`/help`, `/copy`, `/theme`, `/vim`, `/exit`).
   - `/mcp`, `/plugins`, and `/memory` edits MUST preserve KV-prefix stability and Frozen Toolset per Thread (tool-set and static-prefix changes apply only to new threads or explicit `/clear`, never mid-thread).
   - `/btw` MUST execute as an ephemeral side-channel query (`context.btw`) reusing the rendered prefix and frozen toolset without mutating the canonical thread ledger.

9. **Thin ACP Adapter Boundary (`tobi acp`)**:
   - `tobi acp` MUST remain a thin protocol adapter over the shared `tobi-harness` microkernel—never duplicate the agent loop, tool runtime, or `ContextEngine` inside the ACP layer, and never replace native `tobi-app-server` RPCs (`seq_id` replay, `FoldedSegmentItem` / `archive.get`, `TelemetryItem`, `worktree.*`) with ACP.
   - ACP sessions MUST enforce all core invariants: KV-prefix stability, Frozen Toolset per Thread, append-only canonical ledger + `ArchiveStore`, Codex-style 3-tier security, and Windows shell / full process-tree cleanup rules.

10. **Honest Cost & Telemetry Reporting**:
    - `CostModel` and `TelemetryItem` MUST report `pricing_source` honestly (`user_override`, `gateway_live`, `remote_cache`, `bundled`, or `estimated_ratio`).
    - When falling back to `estimated_ratio`, `TelemetryItem` MUST emit `null` for USD cost/savings fields rather than fabricating dollar amounts.

---

## 3. License & Contribution Rules

- **Apache-2.0 Compliance**:
  - All code in `github.com/tobi-hq/tobi` is licensed under Apache License 2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)).
  - Third-party dependencies and platform helpers—including the Windows Write-Restricted Token / Synthetic SID ACL helper binary—MUST use Apache-2.0-compatible licenses (no copyleft GPL/AGPL dependencies) and preserve required attributions in [NOTICE](NOTICE).

- **Python Stack (`>= 3.11`)**:
  - Core, harness, CLI, and Python plugins target **Python >= 3.11** using `asyncio`, `pydantic` v2, `ruff`, and `pytest`.
  - **Zero Node/Electron Requirement**: Contributors working exclusively on `packages/tobi-core`, `packages/tobi-harness`, `packages/tobi-plugin-sdk`, `packages/tobi-cli`, or Python `plugins/` MUST NEVER need Node.js or Electron installed to build, lint, or run tests.
  - **Modular Architecture**: Keep kernel mixins, RPC handlers, and Desktop components cohesive by domain (e.g. `kernel/turns.py`, `model_tools.py`, `turn_approvals.py`, `plan_mode.py`, `interactive_tools.py`, `turn_attachments.py`, `turn_builders.py`)—extract a dedicated module rather than growing monolithic files past ~1,000 lines.

- **Desktop & TypeScript Stack (`apps/desktop`, `@tobi-hq/*`)**:
  - `Tobi Desktop` uses **Electron + React + Vite + Tailwind CSS** in TypeScript (`@tobi-hq/*`).
  - Render protocol primitives (`Thread`, `Turn`, `Item`, `PendingApproval`, `FoldedSegmentItem`, `TelemetryItem`) strictly from `tobi-app-server` streams with `seq_id` replay support.

- **PR & Verification Checklist**:
  1. **Invariant Check**: Confirm no Node `fs` workspace access in `apps/desktop`, no `powershell.exe` / `cmd.exe` or POSIX `base64` hacks, and no mid-thread tool/prefix mutation.
  2. **Python Checks** (no Node required):
     ```bash
     ruff check packages/ plugins/
     ruff format --check packages/ plugins/
     pytest packages/tobi-core packages/tobi-harness packages/tobi-cli
     ```
  3. **Desktop / TS Checks** (when touching `apps/desktop` or `@tobi-hq/*`):
     ```bash
     npm run i18n:gen
     npm run verify
     npm run typecheck
     npm run test:ui
     npm run build
     ```
  4. **Docs Sync**: Run `python scripts/verify.py` and update [ARCHITECTURE.md](ARCHITECTURE.md) / [docs/PROTOCOL.md](docs/PROTOCOL.md) / [docs/PLUGINS.md](docs/PLUGINS.md) / [docs/AUTOMATIONS.md](docs/AUTOMATIONS.md) / [docs/BROWSER.md](docs/BROWSER.md) if service seams, plugin wire protocols, automation schemas, browser RPCs, or RPC schemas change.
