# /automations — Background Automations, Triggers, Sinks & OS Daemon

Automations let `tobi-app-server` run scheduled, manual, file-watch, git-event, webhook, or plugin-event background tasks inside isolated Git worktrees that land in the Review Inbox (`needs_review`).

## Slash Command Usage

```
/automations                     List configured automations and status
/automations list                List configured automations
/automations runs [id]           List recent automation runs / Review Inbox
/automations run <id>            Trigger an automation run immediately
/automations enable <id>         Enable an automation
/automations disable <id>        Disable an automation
/automations trust <id>          Pin current SHA-256 hash of a repo automation
/automations apply <run_id>      Apply a needs_review worktree run to workspace
/automations discard <run_id>    Discard a needs_review worktree run
```

Alias: `/auto`.

## CLI Subcommands

### `tobi automation`

```bash
tobi automation list [--workspace <path>] [--json]
tobi automation run <id> [--workspace <path>] [--json]
tobi automation enable <id> [--workspace <path>]
tobi automation disable <id> [--workspace <path>]
tobi automation trust <id> [--workspace <path>] [--sha256 <hash>]
tobi automation runs [id] [--status <status>] [--workspace <path>] [--json]
tobi automation apply <run_id> [--policy merge|patch|cherry_pick]
tobi automation discard <run_id>
tobi automation logs <run_id> [--lines 100]
```

### `tobi daemon`

```bash
tobi daemon install [--no-auto-start] [--json]
tobi daemon uninstall [--json]
tobi daemon start [--json]
tobi daemon stop [--json]
tobi daemon status [--json]
tobi daemon logs [--lines 100]
tobi serve --daemon [--host 127.0.0.1] [--port 8765]
```

## Security & Trust Model

- Repo-shared `.tobi/automations/*.toml` files remain `untrusted` (`-32016 AUTOMATION_UNTRUSTED`) until pinned by SHA-256 content hash via `tobi automation trust` or `automation.trust`.
- Mutating runs default to isolated Git worktrees and land in `needs_review` for explicit `apply` or `discard`.
- Cost & token guardrails enforce `[guardrails]` `max_cost_usd_per_run`, `max_tokens_per_run`, `max_runs_per_day`, and `cooldown_seconds`.
