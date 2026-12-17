"""Universal Command Registry: server-side slash command definitions.

All non-UI slash commands live here so ``tobi`` CLI, ``Tobi Desktop``, and
Remote-Control share identical behavior. Client-local commands (``/help``,
``/copy``, ``/theme``, ``/vim``, ``/exit``) are intentionally absent — they run
in the client only.
"""

from __future__ import annotations

from typing import Any


def _cmd(
    name: str,
    description: str,
    *,
    aliases: list[str] | None = None,
    category: str = "session",
    scope: str = "thread",
    args_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "aliases": aliases or [],
        "args_schema": args_schema or {"type": "object", "properties": {}},
        "description": description,
        "scope": scope,
        "category": category,
    }


def core_commands() -> list[dict[str, Any]]:
    """Return the built-in server-registered slash command catalog."""
    return [
        _cmd("clear", "Start a fresh Thread in the same workspace.", aliases=["new", "reset"]),
        _cmd("compact", "Trigger context compaction.", aliases=["fold"], category="context"),
        _cmd("context", "Show live context budget and compacted segments.", category="context"),
        _cmd("resume", "List or attach to an existing Thread.", category="session"),
        _cmd(
            "rewind",
            "Restore workspace from a pre-turn checkpoint.",
            aliases=["checkpoint", "undo"],
        ),
        _cmd("fork", "Branch a new Thread from the current ledger."),
        _cmd(
            "rename",
            "Update the Thread title.",
            args_schema={"type": "object", "properties": {"title": {"type": "string"}}},
        ),
        _cmd("btw", "Ephemeral KV-warm side-channel query.", category="context"),
        _cmd("export", "Export canonical transcript + telemetry.", category="inspection"),
        _cmd("plan", "Toggle plan-mode structured planning.", category="model"),
        _cmd(
            "goal",
            "Toggle Goal Mode (thorough autonomous execution until verified).",
            category="model",
            scope="global",
        ),
        _cmd(
            "grill-me",
            "Relentless interactive interview to stress-test a plan or design.",
            aliases=["grill"],
            category="model",
            scope="global",
        ),
        _cmd("model", "Update active model / profile.", category="model"),
        _cmd("effort", "Adjust reasoning effort.", category="model"),
        _cmd("fast", "Toggle fast-tier profile.", category="model"),
        _cmd("permissions", "Inspect/adjust ApprovalPolicy.", category="model"),
        _cmd("sandbox", "Inspect SandboxPolicy.", category="model"),
        _cmd(
            "ports",
            "List, forward, or stop sandbox forwarded ports.",
            category="inspection",
        ),
        _cmd(
            "connect",
            "Configure or switch LLM providers.",
            aliases=["provider"],
            category="settings",
            scope="global",
        ),
        _cmd("config", "Read or update persistent configuration.", category="settings"),
        _cmd(
            "init", "Generate or refine repository AGENTS.md.", category="settings", scope="global"
        ),
        _cmd("memory", "Inspect or edit AGENTS.md / rules / memory.", category="settings"),
        _cmd("mcp", "List/toggle MCP servers.", category="extensions", scope="global"),
        _cmd(
            "plugins",
            "List/toggle native Python plugins.",
            aliases=["plugin"],
            category="extensions",
            scope="global",
        ),
        _cmd(
            "reload",
            (
                "Reload plugins, themes, UI slots, and commands; pass --apply (or 'thread') "
                "to re-freeze the current thread with new tools/static prefix while preserving "
                "conversation history."
            ),
            aliases=["reload-plugins"],
            category="extensions",
            scope="thread",
            args_schema={
                "type": "object",
                "properties": {
                    "apply": {"type": "boolean", "default": False},
                    "mode": {"type": "string", "enum": ["runtime", "thread"]},
                },
            },
        ),
        _cmd("skills", "List discovered SKILL.md skills.", category="extensions", scope="global"),
        _cmd("agents", "List subagent profiles / active runs.", category="extensions"),
        _cmd(
            "tasks",
            "List, inspect logs, or stop background shell tasks.",
            aliases=["bg"],
            category="extensions",
        ),
        _cmd("hooks", "Inspect registered middleware hooks.", category="extensions"),
        _cmd("diff", "Show current workspace diff.", category="inspection"),
        _cmd(
            "review",
            "Structured code review over working tree diff.",
            category="inspection",
            scope="global",
        ),
        _cmd(
            "cost",
            "Complete token accounting + USD spend.",
            aliases=["usage", "stats"],
            category="inspection",
        ),
        _cmd("status", "Show Thread ID, seq, model, sandbox, digest.", category="inspection"),
        _cmd(
            "doctor",
            "Run cross-platform runtime health checks.",
            category="diagnostics",
            scope="global",
        ),
        _cmd(
            "remote-control",
            "Show Remote-Control pairing info.",
            aliases=["rc", "teleport"],
            category="diagnostics",
            scope="global",
        ),
        _cmd("pin", "Pin a segment so compaction keeps it verbatim.", category="context"),
        _cmd("unpin", "Unpin a segment.", category="context"),
        _cmd("archive", "Fetch raw archived step outputs.", category="context"),
        _cmd("worktree", "Manage isolated Git worktrees.", category="worktree"),
        _cmd(
            "automations",
            "Manage background automations, trust pinning, and Review Inbox.",
            aliases=["auto"],
            category="automations",
            scope="global",
            args_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "run",
                            "enable",
                            "disable",
                            "trust",
                            "runs",
                            "apply",
                            "discard",
                        ],
                    },
                    "target": {"type": "string"},
                },
            },
        ),
    ]


__all__ = ["core_commands"]
