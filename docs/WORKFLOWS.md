# Tobi Workflows Specification (Design RFC)

> **Status:** Design Draft (v1)  
> **Language:** English · [简体中文](zh-CN/WORKFLOWS.md)

This document specifies **Tobi Workflows**—the evolution of [Tobi Automations](AUTOMATIONS.md) from single-thread background jobs into a durable, multi-stage, hybrid **deterministic + multi-agent** orchestration engine built directly on `tobi-app-server`'s existing microkernel primitives.

Related documents:
- [ENVIRONMENT.md](ENVIRONMENT.md) — Scalable Sandbox Environment (`.tobi/env.yaml`, Three-Tier Storage, `sandbox-oci`, and Scale APIs — prerequisite foundation)
- [AUTOMATIONS.md](AUTOMATIONS.md) — Current single-stage Automations, triggers, Review Inbox, SHA-256 trust pinning, and `tobi daemon`
- [../ARCHITECTURE.md](../ARCHITECTURE.md) — System topology, `CompactContextEngine`, and security model
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 transport, `Thread`/`Turn`/`Item`, and error codes
- [PLUGINS.md](PLUGINS.md) — `SandboxSession`, plugin triggers, and delivery sinks
- [BROWSER.md](BROWSER.md) — Embedded and headless `BrowserSession` for exploratory QA stages
- [../AGENTS.md](../AGENTS.md) — Hard architectural invariants

---

## 1. Motivation & Core Philosophy

Single-shot automations execute an entire task (`plan -> code -> test -> polish`) inside one monolithic `Thread` with one frozen model and one frozen sandbox. In real engineering workflows, that breaks down in five ways:

1. **Context & Privilege Pollution**: Exploratory file reads from planning pollute the KV window of coding and testing; meanwhile, planning should run `read-only` on a strong reasoning model, coding should run `workspace-write`, and linting/unit tests should run deterministically at zero token cost.
2. **Environment & Artifact Handoff**: Real pipelines prepare an environment once (`setup`), hand it to a coder, and distribute the resulting state to multiple isolated verifiers (deterministic checks, cloud-sandbox integration tests, exploratory browser QA).
3. **Bounded Feedback Loops**: Failures should not simply abort a run—they should feed structured reproduction evidence back to the coding stage for bounded repair loops before escalating to a human in the Review Inbox.
4. **Zero-Loss Cross-Agent Traceability**: Unlike human teams that lose context across handoffs, every Tobi stage is a durable `Thread` backed by `SessionStore` and `ArchiveStore`. Downstream agents can stay **isolated by default** yet inspect upstream execution traces on demand.
5. **Concurrent Multi-Event Contention**: When bursts of issues or Slack mentions arrive touching the same software component, blind parallel dispatch creates merge conflicts and duplicated work.

Tobi Workflows solves these without inventing a second runtime or breaking any `AGENTS.md` invariant.

---

## 2. Hard Invariants & Backward Compatibility

1. **100% Backward Compatible with Automations**:
   - A single-step Automation (`.tobi/automations/*.toml` or SQLite `automations` row) is treated as a degenerate 1-stage Workflow (`[[stages]]` with a single `agent` stage).
   - Existing `automation.*` RPCs, triggers (`schedule`, `manual`, `file_watch`, `git_event`, `webhook`, `plugin_event`), `tobi daemon`, and Review Inbox flows remain fully supported.
2. **One `Thread` per `agent` Stage (No Mid-Thread Sandbox/Toolset Mutation)**:
   - Each `agent` stage allocates its own durable `Thread` with its own frozen `model`, `ToolRegistry`, static prefix, `sandbox_backend`, and `sandbox_policy`.
   - When a downstream `verify` stage fails and loops back to `code`, the engine **resumes the existing `code` stage `Thread`** with a new `Turn`—preserving warm upstream KV-cache hits without violating Frozen Toolset or No Mid-Task Sandbox Switching (`-32005`, `-32006`).
3. **Stage-Level Git Checkpoints & Sandbox Snapshots**:
   - Every mutating stage concludes by recording an internal Git checkpoint commit (`refs/tobi/wf/<run_id>/<stage_id>/<attempt>`) inside the run's isolated worktree (`wf/<workflow_id>/<run_id>`).
   - When heavy environment setup is required (e.g., cloud sandboxes such as InstaBox), the `setup` or `code` stage may additionally capture a `SandboxBackend` snapshot so downstream verifiers or debug sessions restore the full runtime state without re-running `setup` from scratch.
4. **Strict Isolation for `parallel` Branches**:
   - Branches inside a `parallel` stage MUST NOT share a writable working directory or local network ports. Each branch receives either a fresh detached temporary worktree checked out at the upstream checkpoint SHA or an independent `SandboxSession` instance/fork.
5. **Side-Effect Quarantine**:
   - Stages inside retryable loops (`plan`, `code`, `verify`) are strictly confined to the isolated worktree/sandbox and MUST NOT emit external side effects (pushing branches, opening PRs, posting Slack/GitHub replies). External delivery happens exclusively in the terminal `[delivery]` phase or after human approval in the Review Inbox.
6. **Zero Silent Repo Execution**:
   - Repo-shared `.tobi/workflows/*.yaml` files follow the exact same **SHA-256 content-hash trust pinning** rules as `.tobi/automations/*.toml` (disabled and untrusted by default; any disk edit invalidates trust).
7. **Non-Turing-Complete Orchestration DSL**:
   - Workflow YAML defines only static structure: sequential stages, parallel fan-out, bounded `on_fail` loops, and human gates. Complex branching logic belongs inside deterministic `shell` scripts (exit code + JSON output) or `agent` structured verdicts—never in a custom expression language.

---

## 3. Architecture Overview

```mermaid
flowchart TD
    Events["Inbound Events (Issues / Slack / Webhook / Cron / Manual)"] --> Window["Batch Window (optional debounce)"]
    Window --> Triage["Read-Only Intake Dispatcher Agent (optional)"]
    Triage -->|"dispatch_new / queue_behind"| Queue["Kernel Concurrency Queue (concurrency_group lock)"]
    Triage -->|"merge_or_dedup"| Queue
    Triage -->|"escalate_to_human"| Inbox["Review Inbox"]

    Queue --> Setup["Stage: setup (shell / snapshot)"]
    Setup --> Plan["Stage: plan (agent, read-only) -> plan.md + test_charter.json"]
    Plan --> Gate1{"Optional Human Gate"}
    Gate1 --> Code["Stage: code (agent, workspace-write) -> checkpoint + change_notes"]
    Code --> Verify["Stage: verify (parallel)"]

    subgraph VerifyGroup["Parallel Verification (Isolated Worktrees / Sandboxes)"]
        Hard["Hard Gate (shell): lint / typecheck / unit tests"]
        Soft["Soft Gate (agent): exploratory QA / browser testing"]
    end

    Verify --> Hard
    Verify --> Soft
    Hard --> Eval{"All Passed?"}
    Soft --> Eval
    Eval -->|"Fail & loops < max_loops (resume code Thread)"| Code
    Eval -->|"Pass or max_loops reached"| Draft["Lightweight Draft Capture -> Draft Pool"]
    Draft --> Inbox
    Draft -.->|"Async / Periodic"| Curator["Sidecar Curator Agent (cross-run distillation)"]
    Curator -->|"Verified .tobi/tools & .tobi/rules proposals"| Inbox
```

---

## 4. Stage Primitives & Acceptance Contract

### 4.1 Four Minimal Stage Types

| `kind` | Purpose | Execution Primitive |
|---|---|---|
| `shell` | Deterministic environment prep, lint, typecheck, unit tests, static checks (zero LLM tokens) | `SandboxSession.run` (via `tobi_harness.sandbox.subproc` on local OS); outputs structured exit status + optional JSON report |
| `agent` | Reasoning, planning, coding, exploratory QA, browser testing | Dedicated durable `Thread` with stage-specific `model`, `sandbox_backend`, `sandbox_policy`, `ptc_enabled`, `browser_enabled`, and `trace_access` |
| `parallel` | Concurrent fan-out of independent `shell` and/or `agent` branches | Each branch executes in its own isolated temporary worktree or forked `SandboxSession` anchored to the upstream checkpoint SHA |
| `gate` | Human-in-the-loop pause point (e.g., review `plan.md` before coding) | Persists a durable `PendingApproval` / stage pause; human can `thread.attach`, edit upstream output, and resume or abort |

### 4.2 Acceptance Contract (`test_charter`) & Hard/Soft Verification

To prevent both **context misalignment** between coding and testing and **reward hacking** (coders weakening tests or abusing a "dispute" escape hatch):

1. **Authoritative Test Charter (`plan` stage)**:
   - Before any code is written, the `plan` stage produces two distinct artifacts:
     - `plan.md`: implementation plan for the `code` stage.
     - `test_charter.json`: authoritative acceptance criteria (e.g., `feat: <behavior under input X>`, `fix: <repro condition Y no longer fails>`).
   - Both `code` and `verify` receive `test_charter.json`. The `code` stage MUST NOT mutate `test_charter.json`.
2. **Testability Hints (`code` stage)**:
   - After modifying code, the `code` stage emits `change_notes.md` describing modified entry points, how to exercise the change, and assumptions. This gives QA indirect guidance without letting the coder grade its own homework.
3. **Hard vs. Soft Gates (`verify` stage)**:
   - **Hard Gates (`shell`)**: Deterministic checks (`ruff`, `pytest`, `tsc`, build). Any non-zero exit triggers an automatic loop-back to `code` (up to `max_loops`).
   - **Soft Gates (`agent`)**: Exploratory QA or `BrowserSession` testing driven by `test_charter.json` + `git diff` + `change_notes.md`. A soft-gate failure MUST include minimal reproduction evidence (command, logs, failing assertion, or screenshot artifact) before looping back.
   - **Natural Escalation**: If `code` cannot resolve failures within `max_loops`, the run halts cleanly and lands in the **Review Inbox** with the full stage history and diff for human judgment—no LLM `dispute` shortcut is exposed.

---

## 5. Isolated Execution, Transparent Traces (`workflow_inspect_stage`)

Every `agent` stage starts with a clean context containing only its declared `inputs` (structured artifacts + `git diff`) and a lightweight **Stage Trace Directory** (`stage_id -> { thread_id, attempt, status, checkpoint_sha }`).

When a downstream agent needs deeper context (e.g., why `code` introduced a guard clause, or exactly what `exploratory-qa` clicked before a crash), it calls the server-provided tool **`workflow_inspect_stage`**:

```json
{
  "stage_id": "code",
  "attempt": 1,
  "mode": "summary | tool_calls | errors_only | step",
  "step_id": 14,
  "query": "optional substring/regex filter"
}
```

- Backed directly by `SessionStore` and `ArchiveStore` (`~/.tobi/sessions/<thread_id>/steps/step_<N>.txt`), and callable inside **`ptc_exec`** so an agent can filter upstream traces in the sandbox under Tobi's wide-inside / narrow-outside compression budget without bloating its own prompt.
- **Anti-Anchoring Policy (`trace_access`)**: To avoid confirmation bias during independent verification, each stage declares its trace visibility policy:
  - `"none"`: Cannot inspect upstream agent threads (strict black-box).
  - `"blackbox_first"` *(default for QA / review stages)*: System prompt instructs the agent to complete independent black-box checks against `test_charter.json` first, and only inspect upstream `code` traces when investigating a concrete anomaly or reproduction failure.
  - `"full"` *(default for retried `code` and `curator` stages)*: Unrestricted read-only access to upstream stage threads and archived steps.

---

## 6. Multi-Event Contention: Read-Only Intake Dispatcher & `concurrency_group`

When multiple issues, webhooks, or Slack mentions arrive in bursts and potentially touch the same software component:

### 6.1 Two-Layer Concurrency Control

1. **Semantic Layer — Read-Only Intake Dispatcher Agent (Optional `[intake]` block)**:
   - Incoming events accumulate briefly in an optional debounce window (`batch_window_s`, e.g. `30s`) so bursts can be triaged together.
   - A lightweight **`read-only` Dispatcher Agent** inspects the incoming event batch, the repository's component map, and the list of currently `queued` / `running` / `needs_review` workflow runs, then emits a structured dispatch plan with one of four actions per event/cluster:
     - `dispatch_new`: Independent component -> launch immediately in a new isolated worktree.
     - `queue_behind`: Touches the same component as an active run -> assign the same `concurrency_group` key (e.g., `component:auth`) so it waits until the active run completes/applies.
     - `merge_or_dedup`: Duplicate or tightly coupled reports -> coalesce into a single workflow run (linking all source event IDs) to avoid duplicate work and merge conflicts.
     - `escalate_to_human`: Contradictory requirements or ambiguous intent -> route directly to Review Inbox without launching a mutating run.
2. **Kernel Layer — Hard `concurrency_group` Lock (`tobi-app-server`)**:
   - The Dispatcher only proposes labels; **mutual exclusion is strictly enforced by `tobi-app-server` in SQLite**.
   - At most one run per `(workspace_root, concurrency_group)` may hold an active mutating lease at a time; queued runs start in FIFO/priority order once the active slot releases.
   - **Post-hoc Safety Net**: Even if the Dispatcher mispredicts overlap, isolated worktrees guarantee zero silent overwrites; `worktree.apply` surfaces any merge conflict cleanly in the Review Inbox.

---

## 7. CircleCI-Style Stage Debug Env & Arbitrary-Stage Replay

Long-running multi-stage workflows must be debuggable without restarting from step 1:

1. **Enter Debug Environment (`workflow.stage.debug`)**:
   - For any failed, paused, or completed stage, the user clicks **Debug Stage** in `Tobi Desktop` (or runs `tobi workflow debug <run_id> <stage_id>`).
   - `tobi-app-server` materializes an interactive debug environment from that stage's persisted **Git Checkpoint Commit** (and **Sandbox Snapshot**, if captured on a cloud backend like InstaBox) and attaches a live interactive `Thread` (`thread.attach`) with full terminal, file explorer, and Inspector Sandbox metrics.
   - The user can inspect state manually in the terminal or collaborate with the agent directly inside that restored environment.
2. **Resume / Replay From Stage (`workflow.run.resume_from`)**:
   - After fixing code in the debug environment (which records a new checkpoint commit) or adjusting a stage prompt, the user triggers `workflow.run.resume_from(run_id, stage_id)`.
   - The state machine skips all already-succeeded upstream stages, restores their persisted artifacts and checkpoint SHA, and resumes execution from `stage_id` onward.
3. **Crash & Restart Recovery**:
   - Every stage transition is checkpointed in SQLite. If `tobi-app-server` restarts, loses network, or hits rate limits mid-run, interrupted runs recover cleanly from the last incomplete stage checkpoint without re-running completed stages or duplicating external deliveries.

---

## 8. Sidecar Curator Agent (Preventing Rule & Tool Pollution)

Allowing every individual workflow run to directly edit `.tobi/rules/` or `.tobi/tools/` causes **memory poisoning**: models routinely over-generalize one-off environment flakes into permanent rules.

Tobi decouples **capture** from **curation**:

1. **Mainline Draft Capture (Zero Friction)**:
   - At the end of a workflow run (especially runs that required ≥ 1 retry loop), a lightweight step appends structured candidate notes (recurring failure signatures, ad-hoc PTC verification scripts, trace pointers) to a workspace-scoped **Draft Pool** (`workflow_drafts` in SQLite).
   - Mainline code diffs in the Review Inbox stay clean and focused solely on the task's code changes.
2. **Asynchronous Sidecar Curator**:
   - A separate, scheduled (or threshold-triggered, e.g., every 5–10 drafts) **Curator Workflow** reads across multiple historical drafts and their linked `ArchiveStore` traces.
   - It filters out one-off flakes and synthesizes only **cross-run recurring patterns** into concrete proposals:
     - Reusable scripts -> `.tobi/tools/<name>.py` (still subject to human-only SHA-256 trust pinning).
     - Verified engineering conventions -> `.tobi/rules/<topic>.md`.
   - Proposals land in the **Review Inbox** as an isolated worktree diff for explicit human approval before taking effect.

---

## 9. Canonical `.tobi/workflows/*.yaml` Schema

```yaml
id: issue-to-verified-patch
name: Issue to Verified Patch
description: Plan with acceptance contract, implement, verify in parallel, and land in Review Inbox.
icon: account_tree

trigger:
  kind: webhook              # Same trigger kinds as Automations
  batch_window_s: 30         # Optional burst aggregation window

intake:
  enabled: true
  model: midtier-fast
  sandbox_policy: read-only
  prompt: Classify incoming events by component, assign concurrency_group, merge duplicates, or escalate conflicts.

guardrails:
  max_cost_usd_per_run: 3.00
  max_cost_usd_per_day: 15.00
  max_tokens_per_run: 600000
  max_loops: 3               # Hard upper bound on verify -> code retries
  timeout_s: 2400

workspace:
  worktree_isolation: required
  snapshot_after_setup: true # Reuse SandboxBackend snapshot when supported

stages:
  - id: setup
    kind: shell
    run: python -m pytest --collect-only

  - id: plan
    kind: agent
    model: frontier-reasoning
    sandbox_policy: read-only
    outputs: [plan.md, test_charter.json]
    prompt: Analyze the issue and codebase. Produce plan.md and an authoritative test_charter.json.

  - id: plan-gate
    kind: gate
    mode: optional_review    # always | optional_review | never
    inputs: [plan.md, test_charter.json]

  - id: code
    kind: agent
    sandbox_policy: workspace-write
    inputs: [plan.md, test_charter.json]
    outputs: [change_notes.md]
    trace_access: full       # Can inspect QA failure traces on retry
    prompt: Implement plan.md satisfying test_charter.json. Emit change_notes.md.

  - id: verify
    kind: parallel
    on_fail:
      goto: code
      pass_outputs: true
    branches:
      - id: hard-checks
        kind: shell
        run: ruff check packages/ && pytest packages/tobi-harness
      - id: exploratory-qa
        kind: agent
        sandbox_backend: instabox
        sandbox_policy: workspace-write
        browser_enabled: true
        ptc_enabled: true
        trace_access: blackbox_first
        inputs: [test_charter.json, change_notes.md]
        prompt: Independently test the patch against test_charter.json. On failure, provide minimal reproduction steps/artifacts.

distill:
  capture_drafts: true       # Append lightweight candidate notes to Draft Pool

delivery:
  desktop_notification: on_review_or_error
  sinks: []                  # Executed only after terminal completion / approval
```

---

## 10. SQLite Persistence, JSON-RPC Surface & Error Codes

### 10.1 SQLite Tables (`~/.tobi/state.sqlite`)

Extending `SessionStore` alongside existing `automations*` tables:

| Table | Purpose |
|---|---|
| `workflows` | Personal workflow definitions (`id`, `workspace_root`, `source`, `definition_json`, `enabled`, `next_run_at`, `created_at`, `updated_at`). Single-stage automations project seamlessly into the same view. |
| `workflow_trust` | SHA-256 trust pinning for `.tobi/workflows/*.yaml` (same semantics as `automation_trust`). |
| `workflow_runs` | Durable run state machine (`run_id`, `workflow_id`, `concurrency_group`, `status`, `current_stage_id`, `loop_count`, `worktree_id`, `worktree_path`, `base_sha`, `head_sha`, `cost_usd`, `pricing_source`, `total_tokens`, `started_at`, `finished_at`). |
| `workflow_stage_runs` | Per-stage/attempt execution records (`stage_run_id`, `run_id`, `stage_id`, `branch_id?`, `attempt`, `kind`, `status`, `thread_id?`, `sandbox_backend?`, `sandbox_snapshot_id?`, `checkpoint_sha?`, `artifacts_json`, `verdict`, `cost_usd`, `started_at`, `finished_at`). |
| `workflow_drafts` | Workspace-scoped Draft Pool entries captured from runs (`draft_id`, `workspace_root`, `run_id`, `stage_run_id`, `category`, `summary`, `evidence_json`, `status: "pending" \| "curated" \| "dismissed"`, `created_at`). |

### 10.2 JSON-RPC 2.0 Surface (`workflow.*`)

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `workflow.list` / `workflow.get` | `{ workspace_root?, workflow_id? }` | Lists/fetches user + repo workflows (including projected single-stage automations) with `trust_state` and recent runs. |
| `workflow.create` / `workflow.update` / `workflow.delete` | `{ workspace_root, definition, ... }` | CRUD for personal workflows. |
| `workflow.trust` | `{ workspace_root, workflow_id, sha256, granted_sandbox_policy? }` | Pins SHA-256 hash for `.tobi/workflows/*.yaml`. |
| `workflow.run.trigger` | `{ workflow_id, workspace_root?, event_payload?, concurrency_group? }` | Enqueues a run (routing through `[intake]` Dispatcher when configured). |
| `workflow.run.list` / `workflow.run.get` | `{ run_id?, workflow_id?, status?, limit? }` | Returns run metadata plus the full `stages[]` execution graph, loop counters, checkpoints, and cost breakdown. |
| `workflow.run.cancel` | `{ run_id }` | Cancels active stage(s) with full process-tree cleanup and releases `concurrency_group`. |
| `workflow.run.resume_from` | `{ run_id, stage_id, checkpoint_sha? }` | Replays/resumes the workflow from `stage_id` using persisted upstream artifacts and checkpoint SHA. |
| `workflow.stage.debug` | `{ run_id, stage_id, attempt? }` | Materializes an interactive debug worktree/sandbox snapshot from the stage checkpoint and returns `{ thread_id, worktree_path, sandbox_id? }` for immediate `thread.attach`. |
| `workflow.stage.approve` | `{ run_id, stage_id, decision: "continue" \| "abort", edited_artifacts? }` | Resolves a `gate` stage pause. |
| `workflow.run.apply` / `workflow.run.discard` | `{ run_id, ... }` | Review Inbox actions identical to `automation.run.apply` / `discard`. |
| `workflow.draft.list` / `workflow.curator.run` | `{ workspace_root, status? }` | Inspects the Draft Pool or manually triggers the Sidecar Curator. |

Broadcast notifications: `workflow.updated`, `workflow.run.updated`, `workflow.stage.updated`, `workflow.run.completed`.

### 10.3 Workflow Error Codes (`-32025` .. `-32030`)

Continuing [PROTOCOL.md](PROTOCOL.md#8-standard-error-codes):

| Code | Name | Meaning |
|---|---|---|
| `-32025` | `WORKFLOW_NOT_FOUND` | Unknown `workflow_id` or `run_id`. |
| `-32026` | `WORKFLOW_UNTRUSTED` | Attempted to enable or run an untrusted or modified `.tobi/workflows/*.yaml`. |
| `-32027` | `WORKFLOW_INVALID_GRAPH` | Cycle outside bounded `on_fail`, unknown `goto` target, or invalid stage definition. |
| `-32028` | `WORKFLOW_LOOP_LIMIT_EXCEEDED` | Stage retry loop reached `max_loops` (run transitioned to `needs_review`). |
| `-32029` | `WORKFLOW_STAGE_NOT_RESUMABLE` | Missing checkpoint SHA/snapshot or invalid run state for `resume_from` / `stage.debug`. |
| `-32030` | `WORKFLOW_CONCURRENCY_CONFLICT` | Failed to acquire `concurrency_group` lease under non-queuing policy. |

---

## 11. Desktop UI & Phased Rollout

### 11.1 `Tobi Desktop` Experience (Pure RPC)

- **Unified Entry**: Upgrade the existing **Automations** sidebar view into **Workflows** (single-stage automations remain first-class "Quick / 1-Stage" workflows so there is zero conceptual duplication).
- **Pipeline Run View**: Selecting a run renders a CI-style vertical/horizontal stage graph showing each stage's status, model/sandbox badge, duration, token/cost receipt, and loop badge (`Attempt 2/3`).
- **One-Click Drill-Down & Debug**:
  - Clicking any `agent` stage opens its `Thread` (`thread.attach`) to inspect live reasoning, tool calls, and `FoldedSegmentItem`s.
  - Clicking **Debug Stage** invokes `workflow.stage.debug` and opens the restored environment directly.
  - Clicking **Resume From Here** invokes `workflow.run.resume_from`.
- **No Drag-and-Drop Canvas in V1**: Authoring stays declarative YAML + AI-assisted generation/editing; visual DAG rendering is read-only for run observability first.

### 11.2 Phased Implementation Roadmap

- **V1 (Core Engine & Pipeline UI)**:
  - SQLite `workflow_*` tables + backward-compatible adapter for existing `automations`.
  - Durable stage state machine supporting `shell`, `agent`, `parallel` (isolated worktrees), `gate`, bounded `on_fail` loops (reusing `code` `Thread`), and Git Checkpoint Commits.
  - `workflow_inspect_stage` tool with `trace_access` policies (`none` / `blackbox_first` / `full`) + PTC integration.
  - `workflow.stage.debug` & `workflow.run.resume_from` (local worktree checkpoint restoration).
  - Desktop Pipeline Run View + Review Inbox integration.
- **V2 (Scale, Cloud Snapshots & Self-Improvement)**:
  - Read-only `[intake]` Dispatcher Agent + `batch_window_s` + kernel `concurrency_group` queue.
  - Cross-sandbox snapshot handoff (InstaBox `save_snapshot` / `create --snapshot` after `setup` and for `workflow.stage.debug`).
  - Draft Pool (`workflow_drafts`) + scheduled **Sidecar Curator** workflow proposing `.tobi/tools/` and `.tobi/rules/` updates into Review Inbox.
