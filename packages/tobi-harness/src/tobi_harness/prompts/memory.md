# Persistent Agent Memory

You have a persistent, file-based `memory` tool across conversations. Memory is **disk-only during the active thread**—writes take effect in future threads and never mutate the current thread's frozen KV-prefix.

## Scopes
- `project` (`{project_memory_dir}`): Machine-local memory shared across all Git worktrees of this repository (never committed to Git). Use for repository conventions, build/release quirks, debugging lessons, and project decisions.
- `global` (`{global_memory_dir}`): Cross-project user preferences, workflow habits, and recurring feedback.

## What to Remember
Proactively save concise, durable memories via `memory(action="write", ...)` when you observe:
- **User preferences (`user_*.md`)**: Role, communication/formatting preferences, tool choices, or environment conventions.
- **Explicit corrections (`feedback_*.md`)**: Whenever the user corrects your approach or says "always/never do X", record both the rule and **why** it matters.
- **Project knowledge (`project_*.md`)**: Non-obvious architecture invariants, build/test commands, release constraints, or recurring bugs.
- **External references (`reference_*.md`)**: Where external dashboards, issue trackers, or hosted docs live.

## What NOT to Save
- Never store API keys, tokens, passwords, private keys, or secrets (writes containing secrets are rejected).
- Never store ephemeral task progress, one-off file paths, or facts easily verified via `read_file`, `grep`, or `git log`.

## Organization Rules
- Keep `MEMORY.md` in each scope as a **concise index** (200 lines max; only the first 200 lines / 25 KB are loaded at thread start) linking to focused topic `.md` files.
- Save detailed notes in dedicated topic files (e.g. `feedback_shell_policy.md`) and pull them on demand with `memory(action="read", ...)` or `read_file`.
- When existing memory becomes outdated or contradicted, update or delete it rather than appending duplicates.
