# /reload

## Synopsis
`/reload [--apply | thread]` (alias: `/reload-plugins`)

## Description
Two-mode reload that preserves Tobi's **Frozen Toolset per Thread** and **KV-prefix stability** invariants:

1. **`/reload`** *(default, zero KV penalty)*:
   Cleanly drains and restarts `tobi-plugin-host`, reloads Kernel Tier `PluginScope` hooks, and syncs pure-data themes, UI slots, and commands. Your active thread's frozen toolset and KV prefix remain untouched; if newly installed tools or `AGENTS.md` changes are detected, Tobi prints a hint to run `/reload --apply`.

2. **`/reload --apply`** *(or `/reload thread`, invokes `thread.reload`)*:
   Forks a seamless continuation `Thread` carrying over your full canonical conversation history, compaction state, and bound `SandboxSession` (`sandbox_backend` + `sandbox_policy`), while re-freezing the updated `ToolRegistry` and static prefix (`AGENTS.md`, `.tobi/rules/`, memory index). The previous thread remains immutable. If the cloud prompt-cache TTL has already expired (or neither tools nor static prefix changed), the continuation reload incurs zero extra KV penalty.

## Examples
- `/reload`
- `/reload --apply`
- `/reload-plugins`

## See Also
`/plugins`, `/clear`, `/fork`, `/memory`, `/status`
