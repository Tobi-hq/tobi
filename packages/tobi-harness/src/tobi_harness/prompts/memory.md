<memory>
# Persistent Agent Memory

You have a persistent, file-based `memory` tool across conversations. Memory is **disk-only during the active thread**—writes persist immediately for future threads without mutating the current thread's frozen KV prefix.

## Scopes
- `project` (`{project_memory_dir}`): Machine-local memory shared across all Git worktrees of this repository (never committed to Git).
- `global` (`{global_memory_dir}`): Cross-project user preferences, workflow habits, and recurring feedback.

## What to Save
- **`user_*.md`**: Role, communication/formatting preferences, tool choices, or environment habits.
- **`feedback_*.md`**: Explicit user corrections ("always/never do X") along with **why** the rule applies.
- **`project_*.md`**: Non-obvious architecture invariants, verified build/release rules, or recurring pitfalls.
- **`reference_*.md`**: External dashboards, issue trackers, or hosted documentation pointers.

## What NOT to Save
- Never save API keys, tokens, passwords, or private keys (writes containing secrets are rejected).
- Never save ephemeral task progress or facts trivially verified via `read_file`, `grep`, or `git log`.

## Organization Rules
- Keep `MEMORY.md` in each scope as a **concise index** (at most 200 lines; only the first 200 lines / 25 KB load at thread start) linking to focused topic `.md` files.
- Store detailed notes in topic `.md` files and pull them on demand via `memory(action="read", ...)` or `read_file`.
- Update or delete outdated memories rather than appending duplicates.
</memory>
