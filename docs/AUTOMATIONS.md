# Tobi Automations & Background Daemon Specification

> **Language:** English · [简体中文](zh-CN/AUTOMATIONS.md)

This document specifies Tobi's **Automations** subsystem (`schedule`, `manual`, `file_watch`, `git_event`, HMAC-signed `webhook`, and `plugin_event` triggers, isolated Git worktree execution, Review Inbox, `.tobi/automations/*.toml` trust pinning, budget guardrails, plugin `[delivery].sinks`, and the cross-platform OS background daemon `tobi daemon`).

Related documents:
- [../ARCHITECTURE.md](../ARCHITECTURE.md) — System topology, `tobi-core` service seams, `CompactContextEngine`, and security model
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 transport, `Thread`/`Turn`/`Item` schemas, and error codes
- [PLUGINS.md](PLUGINS.md) — Unified plugin manifest, `tobi-plugin-sdk`, `SandboxSession`, and plugin trigger/sink extensions
- [plugins/tutorials/automations.md](plugins/tutorials/automations.md) — Authoring plugin triggers (`@app.trigger`) and delivery sinks (`@app.sink`)
- [COMMANDS.md](COMMANDS.md) — `tobi automation` / `tobi daemon` CLI subcommands and `/automations` slash command
- [../README.md](../README.md) — Project overview and quick start
- [../AGENTS.md](../AGENTS.md) — Hard invariants and contributor rules
- [../LICENSE](../LICENSE) / [../NOTICE](../NOTICE) — Apache-2.0 license and third-party notices

---

## 1. Design Principles & Hard Invariants

Tobi does **not** build a separate, opaque background script runner. Instead, Automations compose directly onto Tobi's existing microkernel primitives (`Thread`/`Turn`, `SessionStore`, `ArchiveStore`, `CompactContextEngine`, `CostModel`, `worktree.*`, and `SandboxSession`):

1. **Every Run Is a Real `Thread`**:
   - Every triggered automation run allocates a durable `Thread` in SQLite (`SessionStore`, tagged with `automation_id` and `run_id`).
   - Runs automatically inherit monotonic `seq_id` event replay, `FoldedSegmentItem` context compaction, `ArchiveStore` step transcripts (`~/.tobi/sessions/<thread_id>/steps/step_<N>.txt`), `TelemetryItem` cost receipts, and persisted `PendingApproval`.
   - Clicking **Open in conversation** in `Tobi Desktop` (or running `tobi attach <thread_id>`) simply calls `thread.attach` on that run's `Thread`—carrying the full execution context directly into an interactive session.
2. **Mandatory Isolated Worktree for Mutating Runs**:
   - Mutating automations (`workspace-write` or `danger-full-access`) MUST execute inside an isolated Git worktree (`auto/<automation_id>/<run_id>`) by default (`worktree_isolation = "required"`), never mutating the user's active checked-out branch silently.
   - Completed mutating runs with file changes transition to `needs_review` in the **Review Inbox**, where the user inspects the diff and explicitly clicks **Apply** (`worktree.apply`), **Open in conversation** (`thread.attach`), or **Discard** (`worktree.remove`).
   - Read-only automations (`read-only`) inspect the target workspace without modifying files and conclude cleanly as `clean` (or `done`).
3. **Zero Silent Repo Auto-Execution (`.tobi/automations/*.toml` Trust Pinning)**:
   - Project-shared automation templates/definitions under `.tobi/automations/*.toml` are discovered as **untrusted and disabled by default**.
   - Enabling or running a repository-defined automation requires explicit user review and **SHA-256 content-hash pinning** in SQLite (`automation_trust`).
   - Any subsequent modification to that `.toml` file (e.g., via `git pull` or branch switch) invalidates trust immediately and blocks execution with `-32016 AUTOMATION_UNTRUSTED` until the user reviews the prompt/policy diff and re-trusts it.
4. **Pure-RPC & Multi-Client Parity**:
   - Automation definitions, trust hashes, run histories, diffs, and scheduler state live exclusively in `tobi-app-server` (`~/.tobi/state.sqlite` + `.tobi/automations/*.toml`)—never in `apps/desktop` `localStorage`.
   - `Tobi Desktop`, `tobi` CLI, and Remote-Control clients observe and control the exact same schedules and Review Inbox.
5. **Frozen Toolset & No Mid-Task Sandbox Switching**:
   - Each run freezes its `ToolRegistry`, static prefix (`AGENTS.md`, `.tobi/rules/`, memory index), and `SandboxSession` (`sandbox_backend` + `sandbox_policy`) at run start. Mid-task sandbox/container switches are rejected (`-32006 SANDBOX_SWITCH_FORBIDDEN`).

---

## 2. Automation Definition Schema (`state.sqlite` & `.tobi/automations/*.toml`)

User-created personal automations are persisted directly in SQLite (`automations` table). Project-shared automations live under `.tobi/automations/<slug>.toml` using the same canonical schema.

### 2.1 Canonical `.tobi/automations/*.toml` Example

```toml
[automation]
id = "nightly-flake-hunter"
name = "Nightly Flake Hunter"
description = "Run the test suite overnight in an isolated worktree and propose minimal fixes for flaky tests."
icon = "bug_report"
prompt = """
Run the repository test suite, identify any flaky or failing tests, reproduce each failure,
and propose a minimal, well-tested patch without weakening existing assertions.
"""
tags = ["tests", "nightly"]

[trigger]
kind = "schedule"                 # "schedule" | "manual" | "file_watch" | "git_event" | "webhook" | "plugin_event"
cron = "0 2 * * 1-5"              # Standard 5-field cron (Mon-Fri 02:00)
timezone = "Asia/Shanghai"        # IANA timezone (via stdlib zoneinfo)
jitter_s = 30                     # Optional start jitter (0..300)
missed_run_policy = "run_once_on_wake"  # "skip" | "run_once_on_wake"

[execution]
model = "claude-sonnet-4-5"
provider = "anthropic"
profile = "midtier-fast"          # "frontier-cloud" | "midtier-fast" | "local-vllm"
billing_mode = "pay_as_you_go"    # "pay_as_you_go" | "subscription" | "self_hosted"
sandbox_backend = "local-os"      # Any registered SandboxBackend (local or remote cloud)
sandbox_policy = "workspace-write"
approval_policy = "on-request"
worktree_isolation = "required"   # "required" | "auto" | "none"
on_approval_required = "pause_and_notify"  # "pause_and_notify" | "deny_and_continue"
approval_timeout_s = 3600
bare = false

[guardrails]
max_cost_usd_per_run = 1.50
max_cost_usd_per_day = 5.00
max_tokens_per_run = 250000
max_turns = 25
timeout_s = 600
concurrency_policy = "skip_if_running"  # "skip_if_running" | "queue" | "cancel_previous"
cooldown_s = 60
dedup_key_template = "{{automation.id}}:{{trigger.tick}}"

[delivery]
desktop_notification = "on_review_or_error"  # "on_review_or_error" | "always" | "never"
# Plugin-contributed notification/action sinks ("<plugin_id>:<sink_id>" or sink entries):
sinks = []
```

### 2.2 Field Reference & Trigger Extensibility

| Section / Field | Semantics |
|---|---|
| `[automation].id` | Slug identifier (`[a-z0-9-]+`); scoped by `(source, workspace_root, id)`. |
| `[automation].name`, `description`, `icon`, `prompt`, `tags` | Display metadata and initial Turn prompt submitted to `Thread`. |
| `[trigger].kind = "schedule"` | 5-field `cron`, IANA `timezone`, bounded `jitter_s`, and `missed_run_policy` (`"skip"` \| `"run_once_on_wake"`). |
| `[trigger].kind = "manual"` | Explicit user or CLI invocation (`automation.run.trigger`). |
| `[trigger].kind = "file_watch"` | Debounced workspace filesystem watcher (`globs`, `debounce_s`). |
| `[trigger].kind = "git_event"` | Debounced local Git ref/HEAD/status event trigger (`events`, `globs`, `debounce_s`). |
| `[trigger].kind = "webhook"` | Inbound HTTP `POST /automations/webhook/<automation_id>` verified via HMAC-SHA256 (`secret_ref`, `hmac_header`). |
| `[trigger].kind = "plugin_event"` | Plugin-contributed trigger event (`plugin_id`, `event_type`, `filter`) emitted via `ctx.host.emit_trigger(...)`. |
| `[execution].sandbox_policy`, `approval_policy`, `sandbox_backend` | Codex-style 3-tier security + frozen `SandboxSession` bound at run start. |
| `[execution].worktree_isolation` | `"required"` (default for mutating policies; **enforced** for repo-shared `.toml` when mutating), `"auto"` (worktree if workspace is a Git repo and policy mutates), `"none"` (allowed only for personal `read-only` or explicit user opt-in). |
| `[execution].on_approval_required` | `"pause_and_notify"` (persist `PendingApproval`, notify clients, expire after `approval_timeout_s`) or `"deny_and_continue"` (auto-deny risky calls and instruct the agent to propose a patch/report instead). |
| `[guardrails].*` | Budget, turn, timeout, cooldown, dedup, and overlap limits enforced by the kernel. |
| `[delivery].desktop_notification` | Controls OS/UI notification emission (`"on_review_or_error"`, `"always"`, `"never"`). |
| `[delivery].sinks` | Plugin-contributed notification/action sinks (`[[capabilities.sinks]]` / `@app.sink` in `tobi-plugin-sdk`) receiving `RunDeliveryPayload` summaries. |

### 2.3 Repo-Shared Trust & SHA-256 Pinning

When `tobi-app-server` scans `<workspace_root>/.tobi/automations/*.toml`:
1. Every discovered file computes its canonical SHA-256 digest (`file_sha256`).
2. `automation.list` surfaces repo-shared items with `source = "repo"`, `rel_path`, `sha256`, and `trust_state`:
   - `"untrusted"`: Never approved by the user (`enabled` forced `false`).
   - `"stale"`: Previously trusted, but `file_sha256` changed on disk (`enabled` forced `false`, diff against previously trusted snapshot included in `automation.get`).
   - `"trusted"`: Current `file_sha256` matches `automation_trust` in SQLite.
3. Calling `automation.trust` (`{ workspace_root, id, sha256, granted_sandbox_policy }`) records `(workspace_root, rel_path, sha256, trusted_at, granted_policy)` in `automation_trust`.
4. Repo-shared automations with `sandbox_policy != "read-only"` MUST NOT accept `worktree_isolation = "none"`, guaranteeing repository configs cannot silently rewrite the user's active working tree.

---

## 3. Run Lifecycle, State Machine & Review Inbox

```mermaid
stateDiagram-v2
    [*] --> queued: "schedule tick / manual trigger"
    queued --> running: "Thread + SandboxSession + worktree created"
    running --> awaiting_approval: "PendingApproval persisted"
    awaiting_approval --> running: "approval.resolve allow"
    awaiting_approval --> timed_out: "approval_timeout_s elapsed"
    awaiting_approval --> cancelled: "automation.run.cancel"
    running --> needs_review: "completed with worktree diff"
    running --> clean: "completed with zero diff"
    running --> budget_exceeded: "cost or token cap hit"
    running --> timed_out: "timeout_s or max_turns hit"
    running --> failed: "harness or sandbox error"
    running --> cancelled: "automation.run.cancel"
    needs_review --> applied: "automation.run.apply"
    needs_review --> discarded: "automation.run.discard"
```

### 3.1 Review Inbox Actions

Runs in `needs_review` retain their isolated worktree (`worktree_id`, `worktree_path`, `branch`) and expose exact diff stats (`diff_files`, `diff_add`, `diff_del`) computed via the run's `SandboxSession` / `git.diff`:

- **Apply (`automation.run.apply`)**: Delegates to `worktree.apply` (`mode: "merge" | "patch"`), optionally cleans up the temporary worktree, and transitions the run to `applied`.
- **Open in Conversation**: Attaches any client to `run.thread_id` (`thread.attach`) so the user can review `FoldedSegmentItem`s, inspect `archive.get` steps, or send follow-up turns inside the same worktree.
- **Discard (`automation.run.discard`)**: Delegates to `worktree.remove` (`force: true`) and transitions the run to `discarded`.
- **Approve / Deny (`approval.resolve`)**: When a run is in `awaiting_approval`, any attached Desktop, CLI, or Remote-Control client resolves the persisted `PendingApproval` idempotently.

### 3.2 SQLite Persistence (`~/.tobi/state.sqlite`)

`SessionStore` persists three dedicated tables alongside `threads`/`turns`/`items`:

| Table | Purpose |
|---|---|
| `automations` | User-defined automation records (`id`, `workspace_root`, `source`, `name`, `definition_json`, `enabled`, `next_run_at`, `last_run_at`, `daily_cost_usd`, `daily_cost_date`, `created_at`, `updated_at`). |
| `automation_trust` | SHA-256 trust records for `.tobi/automations/*.toml` (`workspace_root`, `rel_path`, `automation_id`, `trusted_sha256`, `previous_definition_json`, `granted_policy`, `trusted_at`). |
| `automation_runs` | Durable run ledger (`run_id`, `automation_id`, `thread_id`, `trigger_kind`, `dedup_key`, `status`, `worktree_id`, `worktree_path`, `diff_add`, `diff_del`, `cost_usd`, `pricing_source`, `total_tokens`, `started_at`, `finished_at`, `error_message`). |

---

## 4. Built-In Scheduler & OS Background Daemon (`tobi daemon`)

Both the in-process `asyncio` scheduler and the OS-native background daemon ship in **Phase 1** so automations run reliably whether `Tobi Desktop` is open or closed.

### 4.1 Built-In `asyncio` Scheduler (`tobi-app-server`)

1. **Cron & Timezone Evaluation**: Evaluates standard 5-field cron expressions using Python stdlib `zoneinfo` (no third-party GPL scheduler dependencies), adding optional bounded `jitter_s` and persisting `next_run_at` in SQLite.
2. **Sleep / Wake Missed-Run Catch-Up**:
   - On server startup and periodic clock-drift checks (if elapsed monotonic vs. wall clock indicates OS sleep/hibernation), the scheduler compares `now` against persisted `next_run_at`:
     - `missed_run_policy = "skip"`: advances `next_run_at` to the next future cron tick without firing stale runs.
     - `missed_run_policy = "run_once_on_wake"`: coalesces all missed ticks into **at most one** catch-up run (subject to `cooldown_s` and `concurrency_policy`) and advances `next_run_at` to the next future tick—preventing thundering herds after a laptop wakes up.
3. **Single-Leader Scheduler Lock**:
   - An exclusive SQLite lease / lockfile under `~/.tobi/run/scheduler.lock` guarantees that even if a user runs both `tobi serve` and a CLI invocation, only the primary `tobi-app-server` leader fires scheduled runs.

### 4.2 OS-Native Background Daemon (`tobi daemon`)

`tobi daemon` manages a per-user background `tobi-app-server` instance (`tobi serve --daemon`) bound strictly to `127.0.0.1` with a `0600` pairing token in `~/.tobi/run/server.json`—requiring **zero administrator/root privileges**:

| Platform | Per-User Service Mechanism | Runtime & Windows Rules |
|---|---|---|
| **Windows** | Per-user Windows Task Scheduler task (`TobiAppServer` under current user SID, `LogonTrigger` + restart-on-failure) | Invokes `pythonw.exe -m tobi_cli serve --daemon` (or `tobi.exe`) routed through `tobi_harness.sandbox.subproc` with `CREATE_NO_WINDOW` and Windows Job Object cleanup. **Never** uses `cmd.exe` or `powershell.exe` (5.1). |
| **macOS** | Per-user `launchd` LaunchAgent (`~/Library/LaunchAgents/hq.tobi.app-server.plist`) | `RunAtLoad = true`, `KeepAlive = { SuccessfulExit = false }`, stdout/stderr logged to `~/.tobi/run/daemon.log`. |
| **Linux** | Per-user `systemd --user` unit (`~/.config/systemd/user/tobi-app-server.service`) | `Restart=on-failure`, optional `loginctl enable-linger` guidance surfaced via `tobi doctor` / `daemon.status`. |

### 4.3 `Tobi Desktop` <-> Daemon Attachment

1. When `Tobi Desktop` launches, it probes `~/.tobi/run/server.json` (`/health` with pairing token).
2. If a healthy `tobi daemon` (or `tobi serve`) is already running, Desktop **attaches as a pure RPC client** rather than spawning a duplicate private server.
3. Closing the Desktop window detaches the UI while leaving `tobi daemon` and active scheduled automations running uninterrupted. Desktop surfaces `daemon.status` in **Automations** and **Settings** so users can install, start, or stop background execution with one click.

---

## 5. Unattended Security, Budget Guardrails & Starter Templates

### 5.1 Honest `CostModel` & Budget Enforcement

After every `llm/after-response` hook on an automation `Thread`, the kernel checks `[guardrails]`:
- **When `pricing_source != "estimated_ratio"`**: Compares accumulated run cost against `max_cost_usd_per_run` and daily sum against `max_cost_usd_per_day`.
- **When `pricing_source == "estimated_ratio"`**: Emits `null` for USD fields (honoring `AGENTS.md` #10) and enforces `max_tokens_per_run` / `max_turns` instead of inventing fake USD estimates.
- Exceeding any cap cancels active turns/subprocesses via full process-tree cleanup and marks the run `budget_exceeded` (or `timed_out` for `timeout_s` / `max_turns`).

### 5.2 Concurrency, Cooldown & Deduplication

- **`skip_if_running`** *(default)*: Ignores a new trigger if the same automation already has a `queued`, `running`, or `awaiting_approval` run.
- **`queue`**: Enqueues one pending run (coalescing duplicate ticks) to start immediately when the active run completes.
- **`cancel_previous`**: Cancels the active run cleanly (`turn.cancel` + process-tree cleanup) before starting the newer trigger.
- **`dedup_key_template` & `cooldown_s`**: Prevents identical trigger payloads or rapid re-triggers within `cooldown_s` from burning quota.

### 5.3 Server-Served Starter Templates (`automation.template.list`)

Built-in starter templates (e.g., *Nightly Flake Hunter*, *Daily Dependency & Security Audit*, *PR First-Pass Review*, *Schema Docs Sync*) are served by `tobi-app-server` (`automation.template.list`) with stable template IDs and i18n message keys so `Tobi Desktop` (`i18n.tsx`), `tobi` CLI, and Remote-Control localize and share the exact same starter catalog.

---

## 6. `tobi-app-server` Automations & Daemon RPC Surface & Error Codes

All requests/events follow [PROTOCOL.md](PROTOCOL.md) JSON-RPC 2.0 envelopes and `Bearer` pairing-token auth.

### 6.1 Definition, Trust & Template RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `automation.list` | `{ workspace_root?, source?: "all" \| "user" \| "repo", enabled? }` | Lists user SQLite automations and discovered `.tobi/automations/*.toml` items (including `trust_state`, `sha256`, `next_run_at`, `last_run`). |
| `automation.get` | `{ automation_id, workspace_root? }` | Returns full definition, trust record, diff against previously trusted snapshot (if `trust_state == "stale"`), and recent run summary. |
| `automation.create` | `{ workspace_root, name, prompt, trigger, execution?, guardrails?, delivery?, enabled? }` | Creates a personal SQLite automation and schedules its initial `next_run_at`. |
| `automation.update` | `{ automation_id, ...fields }` | Updates a personal automation (repo-defined `.toml` files are read-only in RPC and edited via workspace files + re-trusted). |
| `automation.delete` | `{ automation_id }` | Deletes a personal automation (preserves historical `Thread`s unless explicitly pruned). |
| `automation.enable` / `automation.disable` | `{ automation_id }` | Enables or pauses scheduling; enabling an untrusted/stale repo automation fails with `-32016 AUTOMATION_UNTRUSTED`. |
| `automation.trust` | `{ workspace_root, automation_id, sha256, granted_sandbox_policy? }` | Records user approval of a `.tobi/automations/*.toml` content hash in `automation_trust` (with optional immediate enable). |
| `automation.template.list` | `{}` | Returns canonical starter templates (`template_id`, `i18n_key`, default `trigger`/`execution`/`guardrails`). |

### 6.2 Run & Review Inbox RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `automation.run.trigger` | `{ automation_id, workspace_root?, prompt_override?, dedup_key? }` | Enforces trust, concurrency, cooldown, and daily budget checks; creates the run `Thread` + isolated worktree (if required) and starts Turn 1. |
| `automation.run.list` | `{ automation_id?, workspace_root?, status?, limit?, cursor? }` | Lists persisted runs across statuses (`needs_review`, `awaiting_approval`, `running`, `clean`, `applied`, `discarded`, `failed`, `budget_exceeded`, `timed_out`, `cancelled`). |
| `automation.run.get` | `{ run_id }` | Returns run metadata, bound `thread_id`, worktree info, diff stats, `CostBreakdown`, and recent items. |
| `automation.run.cancel` | `{ run_id }` | Cancels an active run (`turn.cancel` + full process-tree cleanup) and marks it `cancelled`. |
| `automation.run.apply` | `{ run_id, target_branch?, mode?: "merge" \| "patch", cleanup_worktree?: bool }` | Applies a `needs_review` run's isolated worktree changes via `worktree.apply` and transitions status to `applied`. |
| `automation.run.discard` | `{ run_id }` | Removes the run's temporary worktree via `worktree.remove` and transitions status to `discarded`. |

### 6.3 Daemon Lifecycle RPCs & Server Notifications

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `daemon.status` | `{}` | Returns `{ installed, running, pid?, platform, service_name, server_url?, auto_start, scheduler_leader }`. |
| `daemon.install` | `{ auto_start?: bool = true }` | Installs the per-user Windows Task Scheduler / macOS `launchd` / Linux `systemd --user` service and starts it if requested. |
| `daemon.uninstall` | `{}` | Stops and removes the per-user OS background service definition cleanly. |
| `daemon.start` / `daemon.stop` | `{}` | Starts or gracefully stops the background `tobi-app-server` daemon. |

Server-to-client broadcast notifications (delivered over WebSocket `/ws` and `stdio` listeners):
- `automation.updated`: emitted on create/update/delete/enable/disable/trust/repo-hash-change.
- `automation.run.started`: `{ run_id, automation_id, thread_id, trigger_kind, worktree_id? }`.
- `automation.run.updated`: `{ run_id, status, cost_usd?, pricing_source?, diff_add?, diff_del? }`.
- `automation.run.completed`: `{ run_id, automation_id, thread_id, status, needs_review }`.

### 6.4 Automations Error Codes (`-32015` .. `-32019`)

Continuing Tobi's standard JSON-RPC error range in [PROTOCOL.md](PROTOCOL.md#8-standard-error-codes):

| Code | Name | Meaning |
|---|---|---|
| `-32015` | `AUTOMATION_NOT_FOUND` | Unknown `automation_id`. |
| `-32016` | `AUTOMATION_UNTRUSTED` | Attempted to enable or trigger an untrusted or modified (stale-hash) `.tobi/automations/*.toml` automation. |
| `-32017` | `AUTOMATION_ALREADY_RUNNING` | Trigger rejected by `concurrency_policy = "skip_if_running"` or `cooldown_s`. |
| `-32018` | `AUTOMATION_BUDGET_EXCEEDED` | Run or daily cost/token/turn guardrail exceeded. |
| `-32019` | `AUTOMATION_RUN_NOT_FOUND` | Unknown `run_id` or invalid state transition for `apply` / `discard` / `cancel`. |

---

## 7. Shipped Capabilities, Conformance & Desktop Parity

Tobi ships the complete Automations, Triggers, Sinks & Daemon stack as a single unified architecture across `tobi-app-server`, `tobi` CLI, `Tobi Desktop`, and `tobi-plugin-sdk`:

- **Core Scheduler & Persistence**: SQLite `automations` / `automation_trust` / `automation_runs` tables, single-leader lock (`~/.tobi/run/scheduler.lock`), 5-field `cron` + stdlib `zoneinfo` + sleep/wake coalescing, and `.tobi/automations/*.toml` SHA-256 trust pinning (`-32016 AUTOMATION_UNTRUSTED` on stale hashes).
- **Triggers & Inbound Hooks**: `schedule`, `manual`, debounced `file_watch` & `git_event` pollers, HMAC-SHA256 verified `POST /automations/webhook/<automation_id>`, and plugin-contributed `plugin_event` triggers (`[[capabilities.triggers]]`, `ctx.host.emit_trigger(...)` -> `automation.trigger_event`).
- **Execution, Guardrails & Review Inbox**: Mandatory isolated Git worktrees (`auto/<automation_id>/<run_id>`) for mutating policies, honest `CostModel` enforcement (`max_cost_usd_per_run`/`day`, falling back to `max_tokens_per_run` when `pricing_source == "estimated_ratio"`), concurrency/cooldown/dedup guards, Review Inbox (`apply` / `discard` / `thread.attach`), and `[delivery].sinks` fan-out (`[[capabilities.sinks]]` -> `RunDeliveryPayload`).
- **OS Daemon & Pure-RPC Desktop**: Per-user `tobi daemon` across Windows Task Scheduler (`tobi_harness.sandbox.subproc` with `CREATE_NO_WINDOW`), macOS `launchd`, and Linux `systemd --user`; `Tobi Desktop` (`AutomationsView.tsx`) attaches cleanly via `~/.tobi/run/server.json` with 100% `en`/`zh` `i18n.tsx` parity and zero `localStorage` state.
- **Golden Conformance Reference**: [`plugins/golden-v1/golden-automation-hook/`](../plugins/golden-v1/golden-automation-hook/) exercises end-to-end plugin triggers (`@app.trigger("golden.ci_failed")`) and delivery sinks (`@app.sink("golden-notify")`) inside `test_golden_conformance.py`.
