# `tobi-app-server` JSON-RPC 2.0 Protocol Specification

> **Language:** English · [简体中文](zh-CN/PROTOCOL.md)

This document specifies the bidirectional **JSON-RPC 2.0** wire protocol exposed by `tobi-app-server` (`packages/tobi-harness`) for all Tobi clients:
- `apps/desktop` (**Tobi Desktop**, Electron + React)
- `packages/tobi-cli` (`tobi` CLI & headless benchmark runner)
- Remote-Control / Web clients over SSH, Tailscale, or encrypted tunnels

Related documents:
- [../ARCHITECTURE.md](../ARCHITECTURE.md) — System topology, `tobi-core` service seams, `CompactContextEngine`, and security model
- [PLUGINS.md](PLUGINS.md) — Unified plugin manifest, `tobi-plugin-sdk`, `tobi-plugin-host`, `SandboxSession`, Frontend UI, and Git-hosted Marketplace specification
- [AUTOMATIONS.md](AUTOMATIONS.md) — Scheduled & manual automations, Review Inbox, repo trust pinning, and OS background daemon specification
- [BROWSER.md](BROWSER.md) — Embedded Electron `WebContentsView` + pure-Python headless CDP browser automation, reverse client RPCs, and origin security
- [COMMANDS.md](COMMANDS.md) — Universal Command Registry, CLI flags, and Claude Code-compatible slash commands
- [../README.md](../README.md) — Project overview
- [../AGENTS.md](../AGENTS.md) — Hard invariants (Pure-RPC Desktop, Frozen Toolset, KV-prefix stability)
- [../LICENSE](../LICENSE) / [../NOTICE](../NOTICE) — Apache-2.0 license and third-party notices

---

## 1. Design Goals & Architectural Invariant

1. **Pure-RPC Clients**: Every client—including `Tobi Desktop` running locally on the same machine—is strictly a JSON-RPC 2.0 client. **Clients MUST NEVER read workspace files, execute `git`, or inspect `~/.tobi/sessions/<id>/steps/` directly via Node `fs` or local subprocesses.**
2. **Bidirectional Server/Client Requests**: Both client-to-server RPCs (e.g., `turn.start`, `fs.read`) and server-to-client notifications/reverse requests (e.g., `item.delta`, `approval.requested`) use standard JSON-RPC 2.0 envelopes.
3. **Durable Replay & Multi-Client Consistency**: Every state-changing event on a `Thread` is assigned a strictly monotonic `seq_id` persisted in SQLite (`SessionStore`) before broadcast, enabling lossless `since_seq` reconnect replay and concurrent multi-client attachment (`thread.attach`).

---

## 2. Transports & Security

### 2.1 `stdio` JSONL (Headless CLI / CI / Isolated Fallback)
- Each JSON-RPC 2.0 message is encoded as a single UTF-8 JSON object terminated by `\n` (LF) on `stdin`/`stdout`; diagnostic logs go strictly to `stderr`.
- Intended for single-client headless invocations (`tobi -p`, `tobi run --stdio-rpc`), CI runners, automated benchmarks, explicit `--isolated` / `--stdio` launches, and automatic fallback when the shared local server cannot be reached.
- Transport security relies on OS parent-process isolation; no pairing token is required on `stdio`.

### 2.2 `HTTP + WebSocket` (Interactive TUI, Desktop & Remote-Control)
- **Default Bind Address**: `127.0.0.1:<port>` (loopback only). `tobi-app-server` refuses to bind to `0.0.0.0` unless explicitly configured with TLS/tunnel authentication.
- **Shared Server Auto-Discovery (`~/.tobi/run/server.json`)**: On startup, `tobi-app-server` writes its loopback URL, port, PID, and high-entropy pairing token with `0600` permissions to `~/.tobi/run/server.json`. Interactive **`tobi` TUI** (Python & native C++) and **`Tobi Desktop`** probe `~/.tobi/run/server.json` (`GET /health`)—launching a shared background `tobi-app-server` on demand if none is running—and connect over `/ws` so multiple local clients share threads and mirror live messages and approvals seamlessly.
- **Auth Headers & Pairing**:
  - HTTP endpoints (`/rpc`, `/health` except unauthenticated loopback liveness) require `Authorization: Bearer <pairing_token>` for RPC calls.
  - WebSocket endpoint (`/ws`) authenticates via `Authorization: Bearer <pairing_token>` header during upgrade (or an initial `session.authenticate` RPC frame within 5s before any other method is accepted, for browser clients that cannot set WS headers).
- **Remote-Control (SSH / Tailscale / Tunnel)**:
  - Remote clients connect to the same `127.0.0.1:<port>` server forwarded over `ssh -L`, Tailscale Serve/VPN, or an authenticated reverse tunnel, presenting the pairing token.
  - Because workspace inspection (`fs.*`, `git.*`, `archive.get`) and approvals (`approval.resolve`) are 100% RPC-driven, Remote-Control clients have exact feature parity with `Tobi Desktop`.

---

## 3. Core Primitives & Event Ordering

### 3.1 `Thread`, `Turn`, and `Item` Hierarchy

| Primitive | Description |
|---|---|
| **`Thread`** | Long-lived conversation & workspace session (`thread_id`, `workspace_root`, `sandbox_backend`, `sandbox_policy`, `approval_policy`, `model_profile`, `frozen_toolset_digest`, `horizon_step`, `pending_approvals`). |
| **`Turn`** | One user intent through completion or cancellation (`turn_id`, `thread_id`, `status`: `"running" \| "completed" \| "cancelled" \| "failed"`, `checkpoint_ref`). |
| **`Item`** | Typed unit of output or state inside a `Turn` (`item_id`, `turn_id`, `kind`, `status`: `"started" \| "delta" \| "completed"`). |

Supported `Item.kind` values include:
- `assistant_message` (streamed assistant text / reasoning; `item.completed` includes `is_final: bool` distinguishing intermediate progress commentary before tool calls or auto-continuation from the turn's true final reply)
- `tool_call` (tool name, structured arguments, stdout/stderr/result, exit status)
- `folded_segment` (`FoldedSegmentItem` — compacted context summary & archive pointer)
- `telemetry` (`TelemetryItem` — live KV hit rate, token counts, cost/savings, TTL state)
- `plugin_ui` (`PluginUiItem` — declarative `PluginUiTree` or sandboxed `iframe` plugin card)
- `approval_request` (mirror of a `PendingApproval` lifecycle)
- `error` (structured harness or provider error)

### 3.2 `Item` Lifecycle (`started` -> `delta` -> `completed`)

Every `Item` follows a three-phase streaming state machine broadcast as JSON-RPC notifications:

1. **`item.started`**: Allocates `item_id` with initial metadata (`kind`, `turn_id`, initial fields).
2. **`item.delta`**: Appends incremental chunks (`text_delta`, `stdout_delta`, `patch_delta`, or updated telemetry counters).
3. **`item.completed`**: Marks the item terminal with its canonical final payload (clients can replace delta buffers with the authoritative completed snapshot or append final fields).

### 3.3 Monotonic `seq_id`, SQLite Persistence & `since_seq` Replay

- Every `Thread` owns an independent, gapless, strictly increasing 64-bit integer `seq_id` (`1, 2, 3, ...`) persisted atomically in SQLite (`SessionStore`) alongside the serialized event payload.
- **Concurrent Multi-Client `thread.attach`**:
  - Multiple clients (e.g., `Tobi Desktop` + an interactive `tobi` TUI + a Remote-Control WebSocket) can attach to the same `thread_id` simultaneously via `thread.attach`.
  - Request parameters:
    ```json
    {
      "jsonrpc": "2.0",
      "id": 10,
      "method": "thread.attach",
      "params": {
        "thread_id": "thr_01J...",
        "since_seq": 142
      }
    }
    ```
  - **Replay + Live Handoff**:
    1. Server responds with the current `Thread` snapshot (including `head_seq`, active `Turn`, frozen `sandbox_policy`/`approval_policy`, and any active `pending_approvals`).
    2. Server streams all persisted events with `seq_id > since_seq` in ascending order (`replay: true`), then seamlessly transitions the WebSocket/client subscription to live broadcasts (`seq_id > head_seq`) with zero missed or duplicated events.
    3. Omit `since_seq` (or pass `null`) to receive the current snapshot plus live events, or pass `0` to replay from the beginning of the thread.

Example notification envelope:

```json
{
  "jsonrpc": "2.0",
  "method": "thread.event",
  "params": {
    "thread_id": "thr_01J...",
    "seq_id": 143,
    "replay": false,
    "timestamp": "2026-12-10T17:30:00Z",
    "event": "item.delta",
    "payload": {
      "turn_id": "turn_04",
      "item_id": "itm_29",
      "kind": "assistant_message",
      "delta": { "text": "Updating the Tobi cost model..." }
    }
  }
}
```

---

## 4. Reverse Requests & `PendingApproval`

When `tools/pre-execute` triggers `ApprovalPolicy` (`always-ask` or `on-request` for an out-of-sandbox / destructive / network action), the Turn pauses cleanly while awaiting user authorization.

### 4.1 Persisted `PendingApproval` Model
Instead of tying an approval prompt to a single transient socket request that breaks on disconnect or multi-client attach, `tobi-app-server` persists a **`PendingApproval` object** inside the `Thread` state in SQLite:

```json
{
  "approval_id": "apr_01J...",
  "thread_id": "thr_01J...",
  "turn_id": "turn_04",
  "step": 18,
  "tool_name": "shell",
  "reason": "Command writes outside workspace or invokes network",
  "command_preview": "pip install httpx",
  "affected_paths": [],
  "status": "pending",
  "created_at": "2026-12-10T17:31:00Z",
  "resolved_at": null,
  "resolved_by_client_id": null,
  "decision": null
}
```

- On creation, the server broadcasts a reverse notification/request (`approval.requested`, carrying its monotonic `seq_id`) to **all** currently attached clients, and includes any unresolved `pending_approvals` in every future `thread.attach` snapshot.

### 4.2 First-Writer-Wins Idempotent `approval.resolve`

Any attached client may resolve a `PendingApproval`:

```json
{
  "jsonrpc": "2.0",
  "id": 44,
  "method": "approval.resolve",
  "params": {
    "thread_id": "thr_01J...",
    "approval_id": "apr_01J...",
    "decision": "allow_once",
    "client_id": "desktop-main-window"
  }
}
```

- Allowed `decision` values: `"allow_once" | "allow_thread" | "deny"`.
- **SQLite Atomic CAS (`WHERE status = 'pending'`)**:
  - The **first** writer transitions `status` from `"pending"` to `"resolved"` and resumes (or denies) the paused Turn.
  - Subsequent or racing `approval.resolve` calls for the same `approval_id` are **idempotent / non-destructive**: they return `{ "accepted": false, "already_resolved": true, "decision": "<winning_decision>" }` without re-triggering tool execution.
- **Broadcast Dismissal**: Immediately upon resolution, `tobi-app-server` broadcasts `approval.resolved` (`seq_id`-ordered) to **all** attached clients so every desktop window, CLI, and Remote-Control session dismisses the modal simultaneously.

### 4.3 Interactive User Questions (`question.requested` / `question.resolve`)

When the model calls `ask_user_question` on an interactive `Thread`, the kernel suspends the tool call, sets `pending_question` on the thread snapshot, and broadcasts `question.requested` with structured questions (`id`, optional `header`, `question`, `options[{ label, description? }]`, `multi_select`, `allow_other`).

Any attached client responds via `question.resolve` (`{ thread_id, question_id, answers?, cancelled?, client_id? }`). The first writer resolves the pending prompt (`accepted: true`) and broadcasts `question.resolved` to all attached clients. Unattended sessions (`non_interactive=true`, automation runs, or subagent child threads) immediately return `non_interactive_session` without waiting for a human.

### 4.4 Zero-Knowledge Plugin Secret Prompts (`plugin.secret_prompt.requested` / `plugin.secret_prompt.resolve`)

When the model calls `plugin(action="request_secrets", plugin_id=...)` on an interactive `Thread`, the kernel validates requested keys strictly against the installed plugin's `[secrets]` manifest allowlist, sets `pending_secret_prompt` on the thread snapshot, and broadcasts `plugin.secret_prompt.requested` with field metadata (`key`, `title`, `description`, `required`, `configured`).

Clients submit secret values via `plugin.secret_prompt.resolve` (`{ thread_id, prompt_id, plugin_id?, secrets?, cancelled?, reload_plugin?, client_id? }`). The kernel writes allowlisted non-empty values directly into `SecretStore`, broadcasts `plugin.secret_prompt.resolved` with **status metadata only** (`updated_keys`, `configured_keys`, `missing_required_keys`, `reloaded`), and returns only that sanitized status to the model—plaintext secret values never enter the model context, event stream, ledger, or `ArchiveStore`.

---

## 5. First-Class Context Compaction & Telemetry Items

### 5.1 `FoldedSegmentItem`

Emitted when `CompactContextEngine` commits a `CompactionPlan` or when a segment's `pinned` state changes.

```json
{
  "item_id": "itm_fold_03",
  "turn_id": "turn_07",
  "kind": "folded_segment",
  "status": "completed",
  "segment": {
    "segment_id": "seg_02",
    "goal": "Diagnose failing Windows Job Object cleanup test",
    "status": "done",
    "folded": true,
    "summary": "Identified missing JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE flag in launcher.py:84; verified fix passes pytest.",
    "start_step": 5,
    "end_step": 11,
    "archived_steps": [5, 6, 7, 8, 9, 10, 11],
    "pinned": false,
    "raw_tokens": 14820,
    "summary_tokens": 215
  }
}
```

- **Click-to-Expand**: When a user clicks a `FoldedSegmentItem` chip in `Tobi Desktop`, the UI issues `archive.get` with `{ "thread_id": "...", "step_ids": [5, 6, 7, 8, 9, 10, 11] }` to stream the exact raw outputs from `~/.tobi/sessions/<id>/steps/step_<N>.txt`.
- **User Context Controls** (fed directly into `GoalSignalProvider`):
  - `context.pin`: Pins or unpins a `segment_id` (or `start_step..end_step`).
    ```json
    { "thread_id": "thr_01J...", "segment_id": "seg_02", "pinned": true }
    ```
    Pinned segments are preserved verbatim in future `CompactionPlan` evaluations.
  - `context.fold`: Explicitly triggers manual compaction (`force=true`, with optional `instructions` to guide the summary) or pins a segment.
    ```json
    { "thread_id": "thr_01J...", "segment_id": "seg_04", "action": "fold", "instructions": "Preserve failing test output" }
    ```

### 5.2 `TelemetryItem`

Emitted after every `llm/after-response` hook (including compaction summarization calls, ensuring complete token accounting) and periodically or on TTL transitions:

```json
{
  "item_id": "itm_tel_18",
  "turn_id": "turn_07",
  "kind": "telemetry",
  "status": "completed",
  "telemetry": {
    "source": "main",
    "model": "claude-sonnet-4-5",
    "profile": "frontier-cloud",
    "prompt_tokens": 42100,
    "cached_tokens": 36800,
    "uncached_tokens": 5300,
    "cache_write_tokens": 0,
    "output_tokens": 640,
    "kv_hit_rate": 0.874,
    "horizon_step": 11,
    "est_active_tokens": 42100,
    "context_budget": 200000,
    "cost": {
      "pricing_source": "remote_cache",
      "billing_mode": "pay_as_you_go",
      "turn_cost_usd": 0.0365,
      "session_cost_usd": 0.4120,
      "cache_saved_usd": 0.1890,
      "long_context_cliff": {
        "threshold": 200000,
        "multiplier": 2.0,
        "tokens_to_cliff": 157900
      }
    },
    "cache_ttl": {
      "cache_ttl_s": 300.0,
      "seconds_remaining": 241.5,
      "ttl_expired": false
    },
    "compaction_totals": {
      "compaction_calls": 2,
      "compaction_prompt_tokens": 18400,
      "compaction_cached_tokens": 17100,
      "compaction_completion_tokens": 690
    }
  }
}
```

- When `cache_ttl.ttl_expired` flips to `true` (`now - last_llm_call_ts > cache_ttl_s`), `tobi-app-server` may emit a `telemetry` update indicating that the provider KV cache has expired.
- `cost.pricing_source` MUST truthfully report `"user_override" | "gateway_live" | "remote_cache" | "bundled" | "estimated_ratio"`. When `pricing_source == "estimated_ratio"`, `turn_cost_usd`, `session_cost_usd`, and `cache_saved_usd` MUST be `null` (never fabricated dollar amounts).
- `cost.billing_mode` reports `"pay_as_you_go" | "subscription" | "self_hosted"`, and `cost.long_context_cliff` is omitted or `null` when the model has no tiered long-context threshold.

### 5.3 `WidgetItem` (Intelligent UI)

Emitted by `render_widget(title, html, summary?, height?)` when `ui.intelligent_ui != "off"`:

```json
{
  "item_id": "itm_wgt_01",
  "turn_id": "turn_08",
  "kind": "widget",
  "status": "completed",
  "widget": {
    "widget_id": "wgt_01",
    "title": "KV Cache Simulator",
    "html": "<div>...</div>",
    "summary": "Interactive simulator for cache hit rate vs context budget.",
    "height": 360
  }
}
```

- `Tobi Desktop` renders `WidgetItem` inside an offline-only `<iframe sandbox="allow-scripts">` (`default-src 'none'; connect-src 'none'`) with `--tobi-*` Design Tokens and `window.tobi.sendPrompt(text)` bridge support. CLI/TUI fall back cleanly to `[interactive widget] <title> — <summary>`.

---

## 6. Workspace, Archive & Checkpoint RPCs

> [!IMPORTANT]
> **Desktop Disk-Isolation Rule:** `apps/desktop` (`Tobi Desktop`) MUST NOT invoke Node `fs`, `child_process` (`git`), or direct SQLite reads against the workspace or `~/.tobi/sessions/`. All file trees, file contents, diffs, archived step expansions, and turn rollbacks MUST go through the RPCs below. On threads bound to a `proxied` `SandboxSession` (e.g., isolated containers or remote/cloud sandboxes), `fs.*`, `git.*`, and `turn.rollback` transparently route through the thread's `SandboxSession` (see [PLUGINS.md](PLUGINS.md#5-sandbox-plugin-specification-local-os-containers--remotecloud)).

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `fs.list` | `{ thread_id, path?, max_depth?, include_hidden? }` | Directory entries (`name`, `rel_path`, `kind`: `"file" \| "dir"`, `size_bytes`, `mtime`) scoped strictly within the thread's `workspace_root`. |
| `fs.read` | `{ thread_id, path, start_line?, end_line?, max_bytes? }` | UTF-8 text (or base64 when `encoding: "binary"`), `total_lines`, `truncated`, `sha256`. Rejects path traversal outside `workspace_root`. |
| `git.status` | `{ thread_id }` | Branch name, `head_sha`, staged/unstaged/untracked paths, and active Turn checkpoint ref list. |
| `git.diff` | `{ thread_id, path?, staged?, base_ref?, target_ref? }` | Unified diff text (with truncation guard for huge binary/generated files), file summary stats. |
| `archive.get` | `{ thread_id, step_ids: int[], offset?, limit_bytes? }` | Reads `~/.tobi/sessions/<thread_id>/steps/step_<N>.txt` from `ArchiveStore`, returning `{ steps: [{ step_id, commands, exit_code, content, truncated }] }`. |
| `turn.rollback` | `{ thread_id, target_turn_id, restore_workspace?: bool }` | Restores the workspace tree from the lightweight Git checkpoint ref captured prior to `target_turn_id` (when `restore_workspace=true`) and truncates/forks subsequent turns cleanly in `SessionStore` with a `seq_id`-logged `thread.rolled_back` event. |

---

## 7. Thread, Command, Context & Configuration RPCs

For slash-command parity across `tobi` CLI, `Tobi Desktop`, and Remote-Control (see [COMMANDS.md](COMMANDS.md)), `tobi-app-server` exposes the following RPCs:

### 7.1 Thread & Turn Lifecycle

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `thread.create` | `{ workspace_root, title?, model?, provider_protocol?, profile?, billing_mode?, sandbox_backend?, sandbox_config?, sandbox_policy?, approval_policy?, bare?, worktree? }` | Creates a new `Thread`, binds `provider_protocol` (`"openai_responses" \| "anthropic_messages" \| "openai_chat" \| "gemini"`), `ModelCapabilityProfile`, `billing_mode`, and frozen `SandboxSession` (`sandbox_backend` + `sandbox_policy`), freezes its toolset (`ToolRegistry`), loads `AGENTS.md`/rules/memory index into the static prefix, and returns `{ thread_id, head_seq, frozen_toolset_digest }`. |
| `thread.list` | `{ workspace_root?, limit?, cursor? }` | Lists persisted threads (`thread_id`, `title`, `workspace_root`, `updated_at`, `active_turn_id`). |
| `thread.attach` | `{ thread_id, since_seq? }` | Attaches client to `thread_id` with optional `since_seq` for lossless replay + live event stream. |
| `thread.detach` | `{ thread_id }` | Unsubscribes the client from live events for `thread_id`. |
| `thread.fork` | `{ thread_id, title?, from_turn_id? }` | Forks a new `Thread` sharing the canonical ledger and `horizon_step` up to `from_turn_id` (or current head), preserving the warm KV prefix and returning `{ thread_id, parent_thread_id, horizon_step }`. |
| `thread.reload` | `{ thread_id, reload_plugins?: bool = true, reload_static_prefix?: bool = true, title? }` | Rejects with `-32003 TURN_ALREADY_RUNNING` if a turn is active. Optionally reloads runtime plugins/themes/slots, then forks a seamless continuation `Thread` preserving canonical history, compacted context state, and the bound `SandboxSession` while re-freezing newly enabled tools and static prefix (`AGENTS.md`, `.tobi/rules/`). Emits `thread.reloaded` and returns `{ thread_id, parent_thread_id, horizon_step, frozen_toolset_digest, toolset_changed, static_prefix_changed, ttl_expired, kv_penalty_free, sandbox_backend, sandbox_policy }`. |
| `thread.rename` | `{ thread_id, title }` | Persists a new `Thread` title in `SessionStore` and emits a `seq_id`-ordered `thread.renamed` event without mutating prompt history. |
| `thread.configure` | `{ thread_id, model?, provider_protocol?, profile?, billing_mode?, effort?, fast?, approval_policy?, sandbox_policy? }` | Updates mutable turn-level settings (model, `provider_protocol`, `ModelCapabilityProfile`, `billing_mode`, `effort`, `fast`, `ApprovalPolicy`). Appends a compact tail state marker rather than rewriting the static prefix; rejects mid-turn `SandboxPolicy`/container switches (`-32006`). |
| `turn.start` | `{ thread_id, prompt, attachments?, plan_mode? }` | Submits a user message, auto-resolves any structured `attachments` (`[{ kind, ref, label?, content?, plugin_id?, prefix?, metadata? }]`) via `mention.resolve` into the current Turn's user message tail (preserving `static_prefix` and `frozen_toolset_digest`), stages uploaded binary/external files (`kind: "file"` with `metadata.upload_b64: true`, max 20 MiB per file, up to 10 files/turn) under `~/.tobi/sessions/<id>/attachments/`, captures a pre-turn Git checkpoint, and starts execution. |
| `turn.cancel` | `{ thread_id, turn_id? }` | Cancels the active `Turn`, triggers deterministic OS process-tree cleanup (Job Object / `psutil`), and emits `turn.cancelled`. |

### 7.2 Universal Command Registry

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `command.list` | `{ thread_id? }` | Returns all server-registered slash commands (core + active `PluginScope` plugins): `[{ name, aliases, args_schema, description, scope: "thread" \| "global", category }]`. Client `/help` merges this list with local UI commands (`/help`, `/copy`, `/theme`, `/vim`, `/exit`). |
| `command.execute` | `{ thread_id?, command, args?: string, raw_input?: string }` | Executes a registered server-side slash command (e.g., `/plan`, `/export`, `/init`, `/memory`, `/review`, `/skills`, `/agents`, `/hooks`, `/status`) and returns `{ kind: "message" \| "items" \| "action", output?, items?, seq_id? }`. |

### 7.3 Context Inspection, Ephemeral `/btw` & Approvals

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `context.inspect` | `{ thread_id }` | Returns current context compaction state: `context_budget`, `horizon_step`, `segments` (`FoldedSegmentItem[]`), archived `step_id`s, `TelemetryItem` snapshot (KV hit rate, main + compaction tokens, USD spend, `cache_saved_usd`, `cache_ttl`), and pinned segment IDs. |
| `context.btw` | `{ thread_id, question, max_tokens? }` | Executes an **ephemeral KV-warm side-channel query** reusing the exact rendered prefix (`_rendered_cache`) and frozen toolset (`tool_choice: "none"`). Streams/returns `{ answer, usage }` **without** mutating the canonical thread ledger or advancing `horizon_step`. |
| `context.pin` | `{ thread_id, segment_id?, step_range?: [int, int], pinned: bool }` | Pins or unpins a segment/step range so compaction preserves it intact. |
| `context.fold` | `{ thread_id, segment_id?, action?, instructions? }` | Triggers context compaction (`force=true`, with optional `instructions` steering the summary). |
| `approval.requested` | *(Server -> Clients)* | Broadcasts newly persisted `PendingApproval` to all attached clients. |
| `approval.resolve` | `{ thread_id, approval_id, decision, client_id? }` | Idempotent first-writer-wins resolution (`allow_once \| allow_thread \| deny`) dismissing all clients. |
| `question.requested` | *(Server -> Clients)* | Broadcasts a `PendingQuestion` prompt from `ask_user_question` (also replayed via `pending_question` on `thread.attach`). |
| `question.resolve` | `{ thread_id, question_id, answers?, cancelled?, client_id? }` | First-writer-wins resolution returning user answers (or `cancelled: true`) and broadcasting `question.resolved`. |
| `plugin.secret_prompt.requested` | *(Server -> Clients)* | Broadcasts a `PendingSecretPrompt` form from `plugin(action="request_secrets")` (replayed via `pending_secret_prompt` on `thread.attach`). |
| `plugin.secret_prompt.resolve` | `{ thread_id, prompt_id, plugin_id?, secrets?, cancelled?, reload_plugin?, client_id? }` | Zero-knowledge secret form resolution: writes allowlisted secrets directly to `SecretStore` and returns only configured/missing key names to the model. |

### 7.4 Configuration, Extensions, Remote & Worktrees

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `config.get` | `{ key?, scope?: "effective" \| "user" \| "workspace" }` | Returns effective or scoped Tobi configuration values (with secrets redacted). |
| `config.set` | `{ key, value, scope?: "user" \| "workspace" }` | Persists a configuration change (`~/.tobi/config.toml` or `.tobi/config.toml`) and returns `{ key, value, requires_new_thread }`. |
| `mcp.list` | `{ thread_id? }` | Lists configured MCP servers, transport status, health, and exposed tool names (indicating whether changes are pending for new threads vs. frozen on `thread_id`). |
| `plugin.list` | `{ thread_id? }` | Lists installed plugins (`Stable Tier` in `tobi-plugin-host` and `Kernel Tier` in `PluginScope`), `version`, `tier`, `plugin_api`, enabled state, declared `providers` & live `provider_auth_states`, health, and whether `thread_id` has an older frozen snapshot (`requires_new_thread`). |
| `provider.list` | `{ workspace_root? }` | Lists built-in, custom, and plugin (`source: "plugin"`) model providers alongside dynamic `protocols[]` (built-ins + `register_wire_format = true` custom-transport plugins), OAuth `auth_state`, and `missing_protocol_plugin` warnings when a backing plugin is disabled/uninstalled. |
| `provider.auth.*` (`start`, `poll`, `complete`, `cancel`, `logout`, `status`) | `{ provider?, mode?, flow_id?, code?, redirect_url? }` | Runs Core-owned ephemeral `127.0.0.1` loopback HTTP callbacks (with manual redirect-URL/code fallback and Device Code polling), stores encrypted OAuth tokens isolated under `__oauth__:<provider>` (`oauth_b64:...`), and handles logout/revocation. Single-flight refresh and automatic 401 retry run transparently during completions. |
| `provider.quota` | `{ provider?, thread_id?, force_refresh?, workspace_root? }` | Returns `{ provider_id, supported, source, plan_label?, windows, note?, fetched_at }` by querying `ProviderPlugin.get_quota()` (with passive `x-codex-*` / `x-ratelimit-*` / `anthropic-ratelimit-*` HTTP response headers captured from Core transports as automatic fallback). |
| `plugin.install` / `uninstall` / `enable` / `disable` / `configure` / `reload` | See [PLUGINS.md](PLUGINS.md#82-plugin-lifecycle-configuration--secrets-rpcs) | Server-managed installation (with dry-run dependency check in `~/.tobi/plugin-env/`), permission confirmation, non-secret settings, and clean `tobi-plugin-host` / `PluginScope` reload (Frozen Toolset preserved). |
| `plugin.secrets.set` / `delete` / `status` | `{ plugin_id, ... }` | Write-only secret storage (`0600` credentials) and key status inspection; secrets are allowlist-injected per plugin and never echoed back. |
| `plugin.ui.list` / `render` / `action` / `token` | See [PLUGINS.md](PLUGINS.md#83-frontend-ui--extension-rpcs) | Hierarchical Slot Tree discovery (`plugin.ui.list` returning `{ views, entries, conflicts }` across canonical dotted paths such as `workbench.side_panel`, `conversation.composer.above`, `conversation.tool_call`, `inspector.tabs`, `settings.section` with `list`/`keyed`/`single`/`chain` composition modes and `core.*` Protected Core Slot enforcement), Declarative `PluginUiTree` v1 rendering (`handled` fallback support), short-lived `/plugin-ui/...` capability tokens, and sanitized `tobi:activity` bridge pulses. |
| `theme.list` / `get` / `save` / `delete` / `wallpaper.add` / `wallpaper.remove` / `export` / `import` / `override` / `clear_override` | See [PLUGINS.md](PLUGINS.md#83-frontend-ui--extension-rpcs) | Enumerates plugin & user (`~/.tobi/themes/*.json`) pure-data themes, manages local multi-wallpaper assets & portable bundle export/import, and applies/clears permission-gated live Design Token overrides (`theme_override`). |
| `mention.search` | `{ thread_id?, workspace_root?, scope?: "all" \| "files" \| "rules" \| "conversations" \| "skills" \| "archive" \| "plugins" \| "plugin_provider", prefix?, plugin_id?, query?, limit? }` | Aggregates `@` mention items across built-in sources (`files`, `rules`, `conversations`, `skills`, `archive`, `plugins` + `marketplace_hints`) and `@prefix:` `plugin_provider` plugins (`{ scope, query, prefix, items, groups, providers, marketplace_hints }`). |
| `mention.resolve` | `{ kind: "file" \| "rule" \| "conversation" \| "skill" \| "archive_step" \| "plugin" \| "plugin_item", ref, plugin_id?, prefix?, thread_id?, workspace_root?, max_bytes? }` | Resolves bounded attachment content (`{ kind, ref, label, content, truncated, metadata }`) for `@` mentions and `turn.start` `attachments` without mutating the thread's static prefix or frozen toolset. |
| `ext.<publisher>.<name>.*` | `object` | Namespaced plugin extension RPC routed by `tobi-app-server` to the owning plugin inside `tobi-plugin-host`. |
| `marketplace.source.*` / `sync` / `search` / `detail` | See [PLUGINS.md](PLUGINS.md#81-marketplace-rpcs) | Manages federated Git-hosted marketplace index repos (`~/.tobi/marketplaces/<alias>/`), pinned commit/SHA-256 metadata, and permission previews. |
| `sandbox.backend.list` / `session.status` / `suspend` / `resume` / `port.list` / `port.forward` / `port.unforward` / `sync.status` / `sync.start` / `sync.now` / `sync.stop` | See [PLUGINS.md](PLUGINS.md#84-sandbox-backend-rpcs) | Enumerates OS/container/remote `SandboxBackend`s, manages `SandboxSession` suspend/resume lifecycle, maps sandbox ports safely to local loopback (`127.0.0.1`), and manages real-time workspace file sync (`sandbox.sync.updated` notifications). |
| `automation.*` / `automation.run.*` | See [AUTOMATIONS.md](AUTOMATIONS.md#6-tobi-app-server-automations--daemon-rpc-surface--error-codes) | Manages personal SQLite and SHA-256 trust-pinned `.tobi/automations/*.toml` schedules, triggers isolated worktree runs (`Thread`s), and resolves Review Inbox actions (`apply` / `discard` / `cancel`). |
| `daemon.*` (`status`, `install`, `uninstall`, `start`, `stop`) | See [AUTOMATIONS.md](AUTOMATIONS.md#63-daemon-lifecycle-rpcs--server-notifications) | Manages the per-user OS background `tobi-app-server` service (Windows Task Scheduler, macOS `launchd`, Linux `systemd --user`). |
| `task.list` / `task.logs` / `task.send_input` / `task.kill` | `{ thread_id?, task_id?, tail_lines?, offset?, input? }` | Inspects, tails output from, writes stdin to, or terminates background shell tasks launched via `shell(background=true \| wait_ms)` (`task.updated` events broadcast status transitions). |
| `subagent.list` / `subagent.status` / `subagent.cancel` | `{ thread_id?, run_id?, include_finished? }` | Inspects or cancels asynchronous in-thread subagents launched via `subagent(action="spawn")` (`subagent.updated` events broadcast status transitions). |
| `client.capabilities.register` / `browser.*` / *(reverse)* `client.browser.*` | See [BROWSER.md](BROWSER.md#6-browser-rpc-surface--error-codes--32020---32024) | Registers attached Desktop `embedded_cdp` capability, dispatches `client.browser.*` (`navigate`, `snapshot`, `screenshot`, `click`, `type`, `scroll`, `console_network`, `wait_for_user`, `close`) or falls back to `HeadlessCdpBackend`, and exposes `browser.status`/`takeover`/`resume`/`session.clear_data`. |
| `remote.info` | `{ thread_id? }` | Returns Remote-Control connection details: loopback/tunnel URL, masked/ephemeral pairing token status, ready-to-run `tobi attach` command, and QR payload. |
| `worktree.list` | `{ workspace_root? }` | Lists Git worktrees managed by Tobi alongside bound `thread_id`s and branch/clean status. |
| `worktree.create` | `{ workspace_root, branch?, name?, thread_id? }` | Creates an isolated Git worktree under `.tobi/worktrees/<name>` (or configured path) and returns `{ worktree_id, path, branch }`. |
| `worktree.apply` | `{ worktree_id, target_branch?, mode?: "merge" \| "patch" }` | Applies/merges changes from an isolated worktree back to the target workspace branch cleanly. |
| `worktree.remove` | `{ worktree_id, force?: bool }` | Removes an isolated Git worktree and prunes stale Git worktree metadata. |
| `doctor.check` | `{ fix?: bool }` | Runs cross-platform runtime diagnostics (Python, `git`, `Git Bash`/`pwsh >= 7.3`, `ripgrep`, sandbox availability) and returns remediation hints. |

### 7.5 Sandbox Environment & Scale RPCs

The Scale API layers a declarative `.tobi/env.yaml` environment contract, tier-3 base builds, snapshots, fork/scale instances, tier-2 artifact relay, and package management onto the existing sandbox surface. All methods are capability-gated by the selected backend (`backend_id`, or the workspace `[sandbox]` default; `thread_id` methods use the thread's frozen backend) and return `-32033 SANDBOX_CAPABILITY_UNSUPPORTED` when a required capability is not declared. `sandbox.env.status` and `sandbox.env.trust` operate on the contract/trust store and do not require a Scale capability.

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `sandbox.env.status` | `{ workspace_root, backend_id? }` | Parses `<workspace_root>/.tobi/env.yaml` and returns `{ workspace_root, backend_id, env_file, present, trusted, trust_state: "trusted" \| "untrusted" \| "stale", sha256, recorded_sha256, changed, validation_error, env_hash, base_image, dockerfile, deps_dir, lockfiles, artifacts, full_vars, secret_keys: { build, runtime }, ports, keep_previous_bases, capabilities, runtime, base, stale, gc_candidates }`. `full_vars` contains expanded non-secret vars only; `secret_keys` contains key names only; `capabilities` uses `{ env_build, snapshots, fork, artifact_relay, persistent_root }`; `runtime` is a best-effort probe `{ available, engine, version }`. |
| `sandbox.env.trust` | `{ workspace_root, sha256 }` | Verifies that `sha256` (64 lowercase hex) matches the current raw `.tobi/env.yaml` bytes, then pins the raw file SHA-256 in the SQLite `env_trust` store. Returns `{ workspace_root, sha256, trusted: true, trusted_at }` and emits `sandbox.env.trusted`. A missing file or digest mismatch returns `-32602 INVALID_PARAMS` (mismatch data includes `current_sha256`). |
| `sandbox.env.build` | `{ workspace_root, backend_id?, force?: bool = false, gc_old?: bool = true }` | Requires a valid, trusted contract and `env_build` capability. Builds the tier-3 base image/snapshot for the computed 12-hex `env_hash`, streams build logs, records the build, and (when `gc_old=true` and supported) runs GC with `prune_orphans=false`. Returns `{ workspace_root, backend_id, env_hash, ok: true, image_ref, logs, gc_removed }`. Untrusted/changed contracts fail with `-32031`; build failures return `-32032` with `{ logs, env_hash }`; backend runtime errors propagate (e.g. `-32034`). |
| `sandbox.env.gc` | `{ workspace_root?, backend_id?, prune_orphans?: bool = true }` | Requires `env_build` capability. Runs conservative backend GC and returns `{ removed_images, removed_containers, removed_volumes, skipped }`; emits `sandbox.env.gc.finished`. For `sandbox-oci`, only labeled workspace-managed images beyond `keep_previous_bases` and managed orphan containers/volumes are eligible; active sessions/relays and persistent tier-2 volumes are protected. |
| `sandbox.snapshot.list` | `{ backend_id, workspace_root? }` | Requires `snapshots` capability. Returns `{ backend_id, snapshots }`; entries are backend-defined metadata (for `sandbox-oci`, saved snapshots plus managed tier-3 bases identified as `snapshot_id: "base:<env_hash>"` and `kind: "base"`). |
| `sandbox.snapshot.save` | `{ thread_id, name, include_tier2?: bool = true }` | Requires `snapshots` capability on the thread's bound backend. Prefers an optional `SandboxSession.snapshot_save(name, include_tier2)` hook, falling back to the backend-level method. Returns `{ snapshot_id, name, backend_id, thread_id, created_at, env_hash, includes_tier2 }` and emits `sandbox.snapshot.updated` (`action: "created"`). |
| `sandbox.snapshot.delete` | `{ backend_id, snapshot_id }` | Requires `snapshots` capability. Deletes the backend snapshot and returns `{ backend_id, snapshot_id, deleted }`; returns `deleted: false` when not found and emits `sandbox.snapshot.updated` (`action: "deleted"`) only when deletion succeeds. |
| `sandbox.fork` | `{ source_thread_id? \| snapshot_id?, backend_id?, count?: int = 1 (1..64), workspace_mode?: "worktree" \| "readonly" \| "git_clone" = "worktree", relay_artifacts?: bool = false }` | Provide exactly one of `source_thread_id` or `snapshot_id`; requires `fork` capability. `source_thread_id` uses that thread's bound backend; snapshot forks use `backend_id` or the workspace default. Returns `{ backend_id, count, workspace_mode, instances, relay_id? }` and emits `sandbox.fork.updated`. `instances` are backend-defined instance/session descriptors; this RPC does not itself create persisted `Thread` records. |
| `sandbox.artifact.export` | `{ thread_id, paths?: string[], destination?: "host" \| "relay" = "host" }` | Requires `artifact_relay` capability. Prefers session-level `artifact_export` when implemented, otherwise calls the backend fallback. `paths` are workspace-relative (no absolute paths or `..` segments); backends enforce additional contract/path checks. Returns `{ thread_id, backend_id, destination, files, total_bytes, relay_id? }`. No server-wide notification is emitted. |
| `sandbox.artifact.import` | `{ thread_id, relay_id, paths?: string[] }` | Requires `artifact_relay` capability. Prefers session-level `artifact_import`, otherwise calls the backend fallback. Returns `{ thread_id, backend_id, relay_id, files_imported, bytes_imported, paths }`. |
| `sandbox.env.packages.list` | `{ workspace_root, backend_id? }` | Requires `env_build` capability. Returns `{ workspace_root, backend_id, managers }`, where each manager entry includes its lockfiles and detected packages (for `sandbox-oci`: `uv`/`pip`, `npm`/`pnpm`/`bun`, `cargo`, plus `apt`/`apk` inferred from setup steps). |
| `sandbox.env.packages.mutate` | `{ workspace_root, backend_id?, manager, action: "add" \| "remove" \| "upgrade", packages: string[], dev?: bool = false, rebuild_base?: bool = true }` | Requires `env_build` capability. Validates a non-empty package list and action, then invokes the backend's native toolchain mutation. Returns `{ workspace_root, manager, action, ok, changed, lockfiles, logs, error?, build? }` and emits `sandbox.env.packages.updated`. When `ok=true` and `rebuild_base=true`, the server re-loads the contract, requires it to be trusted (`-32031` otherwise), rebuilds the base, and attaches `build: { env_hash, image_ref, gc_removed }`. |

#### `.tobi/env.yaml` Contract, `env_hash` & Trust Semantics

`.tobi/env.yaml` is UTF-8 YAML with a mapping root accepting `id`, `base` (default `ubuntu:24.04`), `dockerfile`, `deps_dir` (default `${TOBI_PERSISTENT_ROOT}/tobi-deps`), `lockfiles[]`, `setup[]` (`name`, non-empty `run`), `artifacts[]`, `vars`, `secrets: { build[], runtime[] }`, `network: { ports[] }`, and `gc: { keep_previous_bases }`. `dockerfile`, `lockfiles`, and `artifacts` must be workspace-relative and containment-checked (rejecting absolute/drive/UNC paths, `..`, NUL/control characters, and symlink escapes); `deps_dir` must resolve to an absolute path strictly inside the backend's `persistent_root`, outside `/workspace`, supporting only `${TOBI_PERSISTENT_ROOT}` in `deps_dir`. `setup` and `vars` may expand `${TOBI_PERSISTENT_ROOT}` and `${TOBI_DEPS_DIR}`.

`env_hash` is the first 12 hex characters of SHA-256 over `base`, `dockerfile`, `deps_dir`, ordered `setup`, sorted `secrets.build`, and declared `lockfiles` with their paths, SHA-256 digests, and existence flags. Runtime-only fields (`vars`, `network.ports`, `secrets.runtime`, `gc`) are excluded, so changing them does not require a tier-3 rebuild. Trust is pinned separately to the raw `.tobi/env.yaml` file SHA-256: any on-disk edit makes the contract `stale` and blocks builds until `sandbox.env.trust` is called with the new digest.

### 7.6 Scale API Notifications & Capability Gating

Scale events are emitted as direct, server-wide JSON-RPC 2.0 notifications whose `method` is the event name (not wrapped in `thread.event`). They are delivered only to authenticated clients, are not persisted, and are not covered by `seq_id`/`since_seq` replay; clients should treat the RPC result/error as authoritative.

| Notification | Payload |
|---|---|
| `sandbox.env.trusted` | `{ workspace_root, sha256 }` |
| `sandbox.env.build.started` | `{ workspace_root, backend_id, env_hash, force }` |
| `sandbox.env.build.log` | `{ workspace_root, backend_id, env_hash, line, seq }` (`seq` starts at `1` for each build). Final logs are also returned or attached to `-32032` `data.logs`. |
| `sandbox.env.build.finished` | Success: `{ workspace_root, backend_id, env_hash, ok: true, image_ref, gc_removed }`. Returned build failure (`ok: false`/`error`): `{ workspace_root, backend_id, env_hash, ok: false, error, gc_removed: [] }`. |
| `sandbox.env.gc.finished` | `{ workspace_root, backend_id, result: { removed_images, removed_containers, removed_volumes, skipped } }` |
| `sandbox.snapshot.updated` | Created: `{ backend_id, action: "created", snapshot_id, name }`. Deleted: `{ backend_id, action: "deleted", snapshot_id }`. |
| `sandbox.fork.updated` | `{ backend_id, instances }` |
| `sandbox.env.packages.updated` | `{ workspace_root, manager, action, ok }` (emitted after the mutation step and before any optional base rebuild). |

Backends advertise optional Scale capabilities through `supports_env_build` (gates `sandbox.env.build`, `sandbox.env.gc`, `sandbox.env.packages.list`, and `sandbox.env.packages.mutate`), `supports_snapshots` (`sandbox.snapshot.*`), `supports_fork` (`sandbox.fork`), and `supports_artifact_relay` (`sandbox.artifact.*`), plus `persistent_root` for placeholder expansion. Missing capabilities return `-32033 SANDBOX_CAPABILITY_UNSUPPORTED`; an unknown backend returns `-32014 SANDBOX_BACKEND_NOT_FOUND`. `sandbox.env.status` reports the projected capability summary as `{ env_build, snapshots, fork, artifact_relay, persistent_root }`. For proxied plugins, a missing worker method or `-32601`/`NotImplementedError` is normalized to `-32033`, while meaningful backend errors such as `-32031`, `-32032`, or `-32034` propagate unchanged.

> [!NOTE]
> A backend-raised RPC exception during `sandbox.env.build` (for example `-32031`, `-32033`, or `-32034`) can terminate the call after `sandbox.env.build.started` without emitting `sandbox.env.build.finished`. Clients must reconcile build state from the RPC error and/or a subsequent `sandbox.env.status`.

---

## 8. Standard Error Codes

In addition to standard JSON-RPC 2.0 codes (`-32700` Parse error, `-32600` Invalid Request, `-32601` Method not found, `-32602` Invalid params, `-32603` Internal error), `tobi-app-server` defines:

| Code | Name | Meaning |
|---|---|---|
| `-32001` | `UNAUTHORIZED` | Missing or invalid pairing token. |
| `-32002` | `THREAD_NOT_FOUND` | Unknown `thread_id`. |
| `-32003` | `TURN_ALREADY_RUNNING` | Concurrent `turn.start` rejected while a `Turn` is active on the thread. |
| `-32004` | `PATH_OUTSIDE_WORKSPACE` | `fs.*` / `git.*` target escapes `workspace_root`. |
| `-32005` | `TOOLSET_FROZEN` | Attempted to mutate tools on an already-started `Thread`. |
| `-32006` | `SANDBOX_SWITCH_FORBIDDEN` | Attempted mid-task container or sandbox boundary switch. |
| `-32007` | `CHECKPOINT_NOT_FOUND` | `turn.rollback` target checkpoint ref missing or workspace not a Git repository. |
| `-32008` | `ARCHIVE_STEP_MISSING` | Requested `step_id` has not been archived or is missing from `ArchiveStore`. |
| `-32009` | `PLUGIN_NOT_FOUND` | Unknown `plugin_id` in installed registry or requested marketplace source. |
| `-32010` | `PLUGIN_API_INCOMPATIBLE` | Plugin requires an unsupported `plugin_api` version or incompatible `tobi-core` range. |
| `-32011` | `PLUGIN_DEPENDENCY_CONFLICT` | Dry-run dependency resolution into `~/.tobi/plugin-env/` detected a conflict with existing plugins or `tobi-plugin-sdk`. |
| `-32012` | `PLUGIN_PERMISSION_DENIED` | Requested action, host call, or sandbox policy violates declared `[permissions]` or lacks user approval. |
| `-32013` | `PLUGIN_HOST_UNAVAILABLE` | `tobi-plugin-host` subprocess is restarting, timed out, or failed initialization. |
| `-32014` | `SANDBOX_BACKEND_NOT_FOUND` | Requested `sandbox_backend` in `thread.create` is not registered, disabled, or missing required configuration/secrets. |
| `-32015` | `AUTOMATION_NOT_FOUND` | Unknown `automation_id` on the main app-server RPC surface. *(Inside `tobi-plugin-host` internal wire calls, `-32015` denotes `PROVIDER_NOT_FOUND`.)* |
| `-32016` | `AUTOMATION_UNTRUSTED` | Attempted to enable or trigger an untrusted or modified (stale-hash) `.tobi/automations/*.toml` automation. |
| `-32017` | `AUTOMATION_ALREADY_RUNNING` | Trigger rejected by `concurrency_policy = "skip_if_running"` or `cooldown_s`. |
| `-32018` | `AUTOMATION_BUDGET_EXCEEDED` | Run or daily cost/token/turn guardrail exceeded. |
| `-32019` | `AUTOMATION_RUN_NOT_FOUND` | Unknown `run_id` or invalid state transition for `apply` / `discard` / `cancel`. |
| `-32020` | `BROWSER_UNAVAILABLE` | Neither an attached Electron `WebContentsView` host nor a local Edge/Chrome/Chromium binary is available. |
| `-32021` | `BROWSER_ORIGIN_DENIED` | Blocked URL scheme (non-`http`/`https`), denied origin approval, or host security restriction. |
| `-32022` | `BROWSER_REF_NOT_FOUND` | Element `ref` from `browser_snapshot` no longer exists in the live DOM (re-run `browser_snapshot`). |
| `-32023` | `BROWSER_USER_TAKEOVER` | User manually took control (`browser.takeover`) during agent execution. |
| `-32024` | `BROWSER_NAVIGATION_FAILED` | Page navigation timed out, crashed, or failed at the network/TLS layer. |
| `-32031` | `SANDBOX_ENV_UNTRUSTED` | `.tobi/env.yaml` is untrusted or its raw file SHA-256 changed since trust was pinned; pin the current digest via `sandbox.env.trust`. |
| `-32032` | `SANDBOX_ENV_BUILD_FAILED` | Tier-3 environment base build failed; `data` carries build `logs` and `env_hash` when available. |
| `-32033` | `SANDBOX_CAPABILITY_UNSUPPORTED` | Sandbox backend does not declare or implement the required Scale capability; `data` includes `backend_id` and `capability` (plugin-proxied errors may also include `method`). |
| `-32034` | `SANDBOX_RUNTIME_UNAVAILABLE` | No usable local OCI runtime/daemon or backend runtime is available; `data` carries runtime diagnostics when available. |

---

## 9. ACP Adapter (`tobi acp`)

To integrate Tobi cleanly into external Agentic Development Environments (ADEs) such as Zed, JetBrains, and Neovim without duplicating any kernel logic, `tobi acp` implements an **Agent Client Protocol (ACP)** JSON-RPC 2.0 `stdio` adapter over the exact same `tobi-harness` microkernel.

The native `tobi-app-server` protocol (Sections 1–8) remains primary for `Tobi Desktop`, `tobi` CLI, and Remote-Control. `tobi acp` maps ACP session lifecycle methods directly to `tobi-harness` primitives:

### 9.1 ACP <-> `tobi-harness` Protocol Mapping

| ACP Method / Notification | `tobi-harness` / `tobi-app-server` Mapping | Semantics & Invariants |
|---|---|---|
| `initialize` | Capabilities negotiation + `ModelCapabilityProfile` | Negotiates ACP client capabilities (including optional host `fs/*` and `terminal/*` support) and binds Tobi's `ModelCapabilityProfile` and `SandboxPolicy`. |
| `session/new` / `session/load` | `thread.create` / `thread.attach` | Shares the identical SQLite `SessionStore` and `ArchiveStore`; freezes the thread toolset (`ToolRegistry`) and static prefix (`AGENTS.md` / `.tobi/rules/`) before Turn 1. |
| `session/prompt` / `session/cancel` | `turn.start` / `turn.cancel` | Starts a Turn (capturing pre-turn Git checkpoint) or cancels it with deterministic OS process-tree cleanup (Windows Job Object / `psutil`). |
| `session/update` | `item.started` / `item.delta` / `item.completed` | Translates standard assistant text, reasoning/thinking, tool calls, and `plan` updates directly; attaches `FoldedSegmentItem` and `TelemetryItem` snapshots under `_meta` for graceful degradation in ACP clients that do not render custom Tobi cards. |
| `session/request_permission` | `PendingApproval` (`approval.requested` / `approval.resolve`) | Bridges `ApprovalPolicy` prompts to the ADE's permission UI while persisting the `PendingApproval` record in `SessionStore` under Codex-style 3-tier security. |
| `available_commands_update` | `command.list` / `command.execute` | Publishes server-registered slash commands from `tobi-app-server`'s Universal Command Registry to the ADE command palette and routes invocations through `command.execute`. |

### 9.2 Host `fs/*` & `terminal/*` Delegation Rules

1. **Capability-Gated Delegation**: If the ADE advertises `fs/read_text_file`, `fs/write_text_file`, or `terminal/*` during `initialize`, `tobi acp` registers host-backed tool adapters in `ToolRegistry` (frozen at `session/new`) so reads capture unsaved editor buffers and edits leverage native IDE inline diffs/undo stacks.
2. **Seamless Pure-Python Fallback**: Any capability omitted by the ADE—or any batch/search operation such as `grep`, `glob`, or `archive.get`—falls back transparently to Tobi's pure-Python core tools (`read_file`, `apply_patch`, `grep`, `glob`, `archive`).
3. **Invariant Enforcement**: Host-delegated file and terminal calls still pass through `tools/pre-execute` hooks, `SandboxPolicy` path-scope checks (`workspace_root`, read-only `.git`), `ApprovalPolicy`, and `TurnMeta` / `ArchiveStore` recording.
