---
name: sandbox-scaling
description: Decide when and how to snapshot, fork/scale isolated sandboxes, relay Tier-2 build artifacts, and clean up temporary instances using `sandbox_manage`.
---

# Sandbox Scaling & Snapshot Playbook

Use `sandbox_manage` deliberately—never spin up extra sandboxes for trivial single-file edits, and always clean up temporary forks when done.

## When NOT to Scale
- Small single-line fixes, reading code, or linear single-agent debugging → stay in the current sandbox.
- Never attempt to switch the current thread's bound sandbox backend mid-thread (forbidden by invariant).

## When to Use `sandbox_manage`
1. **Before Risky Changes (Snapshots)**:
   - Before major dependency upgrades, schema migrations, or broad refactors, call `sandbox_manage(action="snapshot_save", name="pre-refactor")`.
2. **Parallel Write Subagents (`worktree` Fork)**:
   - When delegating 2–4 concurrent editing subagents that might touch overlapping build/test environments or ports, call `sandbox_manage(action="fork", count=N, workspace_mode="worktree")`.
3. **Parallel Read-Only Verification with Build Relay**:
   - After building artifacts once, call `sandbox_manage(action="artifact_export", destination="relay")` followed by `sandbox_manage(action="fork", count=N, workspace_mode="readonly", relay_artifacts=true)` so test/QA runners skip redundant compilation.
4. **A/B Implementation Comparison**:
   - Fork 2 isolated instances (`workspace_mode="worktree"`), benchmark both approaches independently, merge the winner, and destroy the other.

## Mandatory Cleanup
- Always call `sandbox_manage(action="destroy_fork", instance_id=...)` once temporary forked instances finish so host/cloud resources are reclaimed promptly.
- Keep `count` conservative (`<= 4`). If `sandbox_manage(action="status")` shows the backend lacks `supports_fork` or `supports_snapshots`, fall back cleanly to standard single-sandbox or Git worktree workflows.
