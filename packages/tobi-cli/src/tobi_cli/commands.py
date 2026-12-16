"""Client-side slash-command dispatch (COMMANDS.md section 1 & 3).

Hard invariant #8: only pure UI/terminal-local commands execute client-side:
``/help``, ``/copy``, ``/theme``, ``/vim``, ``/exit`` (and ``/quit`` alias).
**Every other** slash command routes to ``tobi-app-server`` via
``command.execute`` or a dedicated typed RPC. This module never reimplements
server-side behavior; it only maps a command name to the correct RPC.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Commands that MUST stay client-local (in addition to /help which merges
# command.list from the server).
CLIENT_LOCAL_COMMANDS = frozenset({"/help", "/copy", "/theme", "/vim", "/exit", "/quit"})

# Slash commands that map to a *dedicated typed RPC* rather than
# ``command.execute``. Value is the RPC method to call.
DEDICATED_RPC: dict[str, str] = {
    "/clear": "thread.create",
    "/new": "thread.create",
    "/reset": "thread.create",
    "/compact": "context.fold",
    "/fold": "context.fold",
    "/context": "context.inspect",
    "/resume": "thread.list",  # + thread.attach (handled specially)
    "/rewind": "turn.rollback",
    "/checkpoint": "turn.rollback",
    "/undo": "turn.rollback",
    "/fork": "thread.fork",
    "/rename": "thread.rename",
    "/btw": "context.btw",
    "/model": "thread.configure",
    "/effort": "thread.configure",
    "/fast": "thread.configure",
    "/permissions": "thread.configure",
    "/sandbox": "thread.configure",
    "/config": "config.get",  # /config key=val also uses config.set (special)
    "/pin": "context.pin",
    "/unpin": "context.pin",
    "/archive": "archive.get",
    "/diff": "git.diff",
    "/doctor": "doctor.check",
    "/remote-control": "remote.info",
    "/rc": "remote.info",
    "/teleport": "remote.info",
    "/cost": "context.inspect",
    "/usage": "context.inspect",
    "/stats": "context.inspect",
    "/mcp": "mcp.list",
    "/plugins": "plugin.list",
    "/plugin": "plugin.list",
    "/worktree": "worktree.list",
}

# Slash commands routed through the server-side command registry
# (``command.execute``).
COMMAND_EXECUTE = frozenset(
    {
        "/export",
        "/plan",
        "/init",
        "/memory",
        "/skills",
        "/agents",
        "/hooks",
        "/review",
        "/status",
        "/connect",
        "/provider",
        "/reload",
        "/reload-plugins",
        "/automations",
        "/auto",
    }
)

# Commands whose tokens carry a leading argument string (e.g. "/btw question").
_ARG_TAKING = frozenset(
    {
        "/help",
        "/btw",
        "/compact",
        "/fold",
        "/rename",
        "/fork",
        "/resume",
        "/rewind",
        "/export",
        "/plan",
        "/model",
        "/effort",
        "/fast",
        "/review",
        "/pin",
        "/unpin",
        "/archive",
        "/worktree",
        "/config",
        "/diff",
        "/connect",
        "/provider",
        "/reload",
        "/reload-plugins",
        "/automations",
        "/auto",
    }
)


@dataclass(frozen=True)
class ParsedCommand:
    """Normalized slash command parsed from raw user input."""

    name: str
    args: str = ""
    raw: str = ""


def parse_command(raw: str) -> ParsedCommand:
    """Parse ``"/name rest of args"`` into a :class:`ParsedCommand`."""
    text = raw.strip()
    if not text.startswith("/"):
        return ParsedCommand(name="", args=text, raw=raw)
    head, _, rest = text.partition(" ")
    return ParsedCommand(name=head.lower(), args=rest.strip(), raw=raw)


def is_client_local(name: str) -> bool:
    """Return True if ``name`` is a strictly client-local UI slash command."""
    return name in CLIENT_LOCAL_COMMANDS


def is_known(name: str) -> bool:
    """Return True if ``name`` is a recognized client-local or server slash command."""
    return name in CLIENT_LOCAL_COMMANDS or name in DEDICATED_RPC or name in COMMAND_EXECUTE


@dataclass
class CommandContext:
    """Ambient state needed to dispatch a slash command."""

    client: Any  # RpcClient
    thread_id: str | None = None
    workspace_root: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class CommandResult:
    """Outcome of a slash command dispatch."""

    handled: bool
    local: bool = False
    kind: str = "noop"  # "message" | "items" | "action" | "noop"
    output: Any = None
    method: str | None = None
    params: dict[str, Any] | None = None
    exit_requested: bool = False


async def dispatch(cmd: ParsedCommand, ctx: CommandContext) -> CommandResult:
    """Dispatch one parsed slash command.

    Client-local commands return a :class:`CommandResult` with ``local=True``;
    server commands perform the appropriate RPC(s) through ``ctx.client``.
    """
    name = cmd.name
    if not name:
        return CommandResult(handled=False)

    # ---- client-local (strict UI-only set) --------------------------------
    if name in ("/exit", "/quit"):
        return CommandResult(
            handled=True, local=True, kind="action", output="exit", exit_requested=True
        )
    if name == "/copy":
        return CommandResult(handled=True, local=True, kind="message", output=cmd.args or "copied")
    if name == "/theme":
        return CommandResult(handled=True, local=True, kind="message", output=cmd.args or "default")
    if name == "/vim":
        return CommandResult(handled=True, local=True, kind="message", output="toggled")
    if name == "/help":
        merged = await _build_help(ctx)
        if cmd.args:
            from .man import load_man_page, resolve_canonical_command

            canon = resolve_canonical_command(cmd.args)
            meta = next(
                (
                    c
                    for c in [*(merged.get("client") or []), *(merged.get("server") or [])]
                    if str(c.get("name", "")).lstrip("/").lower() == canon
                    or canon in [str(a).lstrip("/").lower() for a in (c.get("aliases") or [])]
                ),
                None,
            )
            loaded = load_man_page(cmd.args, fallback_meta=meta)
            if loaded is None:
                return CommandResult(
                    handled=True,
                    local=True,
                    kind="message",
                    output=f"No manual entry for '/{canon}'. Run /help to list all commands.",
                )
            resolved_name, md_text = loaded
            return CommandResult(
                handled=True,
                local=True,
                kind="man",
                output={"command": f"/{resolved_name}", "markdown": md_text},
            )
        return CommandResult(handled=True, local=True, kind="message", output=merged)

    # ---- server-side command registry -------------------------------------
    if name in COMMAND_EXECUTE:
        params: dict[str, Any] = {
            "command": name.lstrip("/"),
            "args": cmd.args,
            "raw_input": cmd.raw,
        }
        if ctx.thread_id:
            params["thread_id"] = ctx.thread_id
        result = await ctx.client.call("command.execute", params)
        return CommandResult(
            handled=True,
            kind=_kind_of(result),
            output=result,
            method="command.execute",
            params=params,
        )

    # ---- dedicated typed RPCs ---------------------------------------------
    if name in ("/rewind", "/checkpoint", "/undo") and not cmd.args.strip():
        params = {"command": "rewind", "args": "", "raw_input": cmd.raw}
        if ctx.thread_id:
            params["thread_id"] = ctx.thread_id
        result = await ctx.client.call("command.execute", params)
        return CommandResult(
            handled=True,
            kind=_kind_of(result),
            output=result,
            method="command.execute",
            params=params,
        )

    method = DEDICATED_RPC.get(name)
    if method is None:
        return CommandResult(handled=False)

    params = _params_for(name, cmd, ctx)
    # /resume with no arg lists threads; with arg resolves index/prefix or full thread_id and attaches.
    if name == "/resume" and cmd.args:
        raw_arg = cmd.args.strip()
        resolved_tid = raw_arg
        if raw_arg.isdigit() or not raw_arg.startswith("thr_") or len(raw_arg) < 20:
            list_params: dict[str, Any] = {"limit": 50}
            if ctx.workspace_root:
                list_params["workspace_root"] = ctx.workspace_root
            listed = await ctx.client.call("thread.list", list_params)
            threads = listed.get("threads") if isinstance(listed, dict) else None
            if isinstance(threads, list):
                if raw_arg.isdigit():
                    idx = int(raw_arg)
                    if 1 <= idx <= len(threads):
                        resolved_tid = str(threads[idx - 1].get("thread_id") or raw_arg)
                else:
                    matches = [
                        str(t.get("thread_id"))
                        for t in threads
                        if str(t.get("thread_id") or "").startswith(raw_arg)
                    ]
                    if len(matches) == 1:
                        resolved_tid = matches[0]
        method = "thread.attach"
        params = {"thread_id": resolved_tid, "since_seq": 0}
    if name == "/config":
        method = "config.set" if "=" in cmd.args else "config.get"
    if name == "/mcp" or name in ("/plugins", "/plugin") or name == "/worktree":
        sub = cmd.args.split(" ", 1)[0] if cmd.args else "list"
        params = _subcommand_params(name, sub, cmd, ctx, method)
        method = params.pop("_method", method)

    result = await ctx.client.call(method, params)
    return CommandResult(
        handled=True, kind=_kind_of(result), output=result, method=method, params=params
    )


def _params_for(name: str, cmd: ParsedCommand, ctx: CommandContext) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if ctx.thread_id:
        params["thread_id"] = ctx.thread_id
    args = cmd.args
    if name in ("/compact", "/fold"):
        if args:
            params["instructions"] = args
    elif name == "/btw":
        params["question"] = args
    elif name in ("/rename",):
        params["title"] = args
    elif name == "/fork":
        if args:
            params["title"] = args
    elif name in ("/pin", "/unpin"):
        if name == "/pin":
            tokens = args.split()
            if tokens:
                _apply_pin_target(params, tokens[0])
        params["pinned"] = name == "/pin"
    elif name == "/archive":
        step_ids = [int(t) for t in args.replace(",", " ").split() if t.isdigit()]
        params["step_ids"] = step_ids
    elif name in ("/model", "/effort", "/fast"):
        if args:
            key = (
                "reasoning_effort"
                if name == "/effort"
                else ("fast" if name == "/fast" else "model")
            )
            params[key] = args
    elif name == "/config" and "=" in args:
        key, _, value = args.partition("=")
        params["key"] = key.strip()
        params["value"] = value.strip()
    elif name == "/diff":
        if args:
            params["path"] = args
    elif name in ("/cost", "/usage", "/stats", "/context"):
        pass  # context.inspect just needs thread_id
    elif name in ("/rewind", "/checkpoint", "/undo"):
        if args:
            params["target_turn_id"] = args
        params["restore_workspace"] = True
    return params


def _apply_pin_target(params: dict[str, Any], token: str) -> None:
    if token.startswith("seg"):
        params["segment_id"] = token
    elif ".." in token:
        lo, _, hi = token.partition("..")
        if lo.isdigit() and hi.isdigit():
            params["step_range"] = [int(lo), int(hi)]
    elif "-" in token:
        lo, _, hi = token.partition("-")
        if lo.isdigit() and hi.isdigit():
            params["step_range"] = [int(lo), int(hi)]
    elif token.isdigit():
        params["step_range"] = [int(token), int(token)]


def _subcommand_params(
    name: str, sub: str, cmd: ParsedCommand, ctx: CommandContext, default_method: str
) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if ctx.thread_id:
        params["thread_id"] = ctx.thread_id
    if name == "/worktree":
        mapping = {
            "new": "worktree.create",
            "create": "worktree.create",
            "list": "worktree.list",
            "apply": "worktree.apply",
            "remove": "worktree.remove",
            "rm": "worktree.remove",
        }
        params["_method"] = mapping.get(sub, "worktree.list")
        if ctx.workspace_root:
            params["workspace_root"] = ctx.workspace_root
        rest = cmd.args.partition(" ")[2].strip()
        if rest:
            if params["_method"] == "worktree.create":
                params["name"] = rest
            elif params["_method"] in ("worktree.apply", "worktree.remove"):
                params["worktree_id"] = rest
    elif name == "/mcp":
        params["_method"] = "mcp.list"
    elif name in ("/plugins", "/plugin"):
        params["_method"] = "plugin.list"
    return params


async def _build_help(ctx: CommandContext) -> dict[str, Any]:
    """Merge client-local UI commands with server ``command.list``."""
    local = [
        {"name": "/help", "scope": "client", "description": "Show this help."},
        {"name": "/copy", "scope": "client", "description": "Copy last output to clipboard."},
        {"name": "/theme", "scope": "client", "description": "Switch TUI theme."},
        {"name": "/vim", "scope": "client", "description": "Toggle vim keybindings."},
        {
            "name": "/exit",
            "aliases": ["/quit"],
            "scope": "client",
            "description": "Exit the client.",
        },
    ]
    server: list[dict[str, Any]] = []
    try:
        params = {"thread_id": ctx.thread_id} if ctx.thread_id else {}
        result = await ctx.client.call("command.list", params)
        if isinstance(result, list):
            server = result
        elif isinstance(result, dict):
            server = result.get("commands", []) or []
    except Exception:  # noqa: BLE001 - help must never crash
        server = []
    normalized_server: list[dict[str, Any]] = []
    for item in server:
        if isinstance(item, dict):
            entry = dict(item)
            raw_name = str(entry.get("name", "")).lstrip("/")
            if raw_name:
                entry["name"] = f"/{raw_name}"
            if isinstance(entry.get("aliases"), list):
                entry["aliases"] = [
                    f"/{str(a).lstrip('/')}" for a in entry["aliases"] if str(a).strip()
                ]
            normalized_server.append(entry)
        else:
            raw_s = str(item).lstrip("/")
            normalized_server.append({"name": f"/{raw_s}", "description": ""})
    return {"client": local, "server": normalized_server}


def _kind_of(result: Any) -> str:
    if isinstance(result, dict) and "kind" in result:
        return str(result["kind"])
    return "items" if isinstance(result, list) else "message"
