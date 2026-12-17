"""``tobi`` command-line entrypoint (argparse).

Implements the full invocation/flag surface from ``docs/COMMANDS.md`` section 2:
interactive, prompt, ``-c/--continue``, ``-r/--resume``, headless ``-p/--print``
with ``--output-format``, ``--stdio-rpc``, and management subcommands
``serve`` / ``attach`` / ``remote-control`` (``rc``) / ``doctor`` / ``mcp`` /
``plugin`` / ``auth`` / ``acp``.
"""

from __future__ import annotations

import argparse
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

from . import __version__

DEFAULT_PRINT_IDLE_TIMEOUT_S = 120.0
DEFAULT_TUI_IDLE_TIMEOUT_S = 300.0

PROFILES = ["frontier-cloud", "midtier-fast", "local-vllm"]
EFFORTS = ["low", "medium", "high", "max"]
SANDBOXES = ["read-only", "workspace-write", "danger-full-access"]
PERMISSION_MODES = ["ask", "auto", "full"]
OUTPUT_FORMATS = ["text", "json", "stream-json"]
TUI_MODES = ["auto", "fullscreen", "inline"]

# permission-mode -> (sandbox_policy, approval_policy)
PERMISSION_TO_POLICY = {
    "ask": ("read-only", "always-ask"),
    "auto": ("workspace-write", "on-request"),
    "full": ("danger-full-access", "never"),
}


def _read_cli_config(workspace_root: str | None = None) -> dict[str, Any]:
    """Read merged ``[cli]`` settings from user and workspace ``config.toml``."""
    env_home = os.environ.get("TOBI_HOME", "").strip()
    user_cfg_path = (Path(env_home) if env_home else Path.home() / ".tobi") / "config.toml"
    paths: list[Path] = [user_cfg_path]
    if workspace_root:
        paths.append(Path(workspace_root) / ".tobi" / "config.toml")
    merged: dict[str, Any] = {}
    for p in paths:
        if not p.is_file():
            continue
        try:
            parsed = tomllib.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        cli_tbl = parsed.get("cli")
        if isinstance(cli_tbl, dict):
            merged.update(cli_tbl)
    return merged


def resolve_turn_timeout(
    cli_timeout: float | None = None,
    *,
    workspace_root: str | None = None,
    default: float = DEFAULT_TUI_IDLE_TIMEOUT_S,
) -> float | None:
    """Resolve per-event idle timeout in seconds (``None`` disables idle timeout).

    Precedence: explicit ``--timeout`` / arg > ``[cli].turn_timeout_s`` > ``default``.
    Values ``<= 0`` disable the idle timeout.
    """
    raw: Any = cli_timeout
    if raw is None:
        cfg = _read_cli_config(workspace_root)
        raw = cfg.get("turn_timeout_s")
    if raw is None:
        return float(default) if default > 0 else None
    if isinstance(raw, bool):
        return float(default) if default > 0 else None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default) if default > 0 else None
    return val if val > 0 else None


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level ``tobi`` CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tobi",
        description="Tobi — model-agnostic coding agent harness (tobi CLI).",
        add_help=True,
    )
    parser.add_argument("--version", action="version", version=f"tobi {__version__}")

    # NOTE: the interactive prompt positional is handled by :func:`main` (see
    # ``_split_prompt``) rather than declared here, because argparse subparsers
    # would otherwise greedily consume ``tobi "<prompt>"`` as a subcommand.
    parser.add_argument(
        "-c",
        "--continue",
        dest="continue_session",
        action="store_true",
        help="Attach to the most recently updated thread.",
    )
    parser.add_argument(
        "-r",
        "--resume",
        nargs="?",
        const="",
        default=None,
        metavar="ID|NAME",
        help="Resume a specific thread by id or title (picker if omitted).",
    )
    parser.add_argument(
        "-p",
        "--print",
        dest="print_prompt",
        nargs="?",
        const="",
        default=None,
        metavar="PROMPT",
        help="Headless single-turn print mode.",
    )
    parser.add_argument(
        "--output-format",
        choices=OUTPUT_FORMATS,
        default="text",
        help="Output format for -p (default: text).",
    )
    parser.add_argument(
        "--stdio-rpc",
        action="store_true",
        help="Run tobi-app-server over stdio JSONL for headless automation.",
    )
    parser.add_argument(
        "--isolated",
        action="store_true",
        help="Run with an isolated private server instead of attaching to the shared local server.",
    )

    # Thread configuration flags.
    parser.add_argument(
        "--provider",
        default=None,
        help="Configured provider name from ~/.tobi/config.toml.",
    )
    parser.add_argument("--model", default=None, help="LLM model identifier.")
    parser.add_argument(
        "--profile", choices=PROFILES, default=None, help="ModelCapabilityProfile preset."
    )
    parser.add_argument("--effort", choices=EFFORTS, default=None, help="Reasoning effort budget.")
    parser.add_argument("--plan", action="store_true", help="Start with plan-mode plugin active.")
    parser.add_argument("--sandbox", choices=SANDBOXES, default=None, help="SandboxPolicy.")
    parser.add_argument(
        "--sandbox-backend",
        default=None,
        help="Built-in or plugin SandboxBackend ID (bound at thread start).",
    )
    parser.add_argument(
        "--permission-mode", choices=PERMISSION_MODES, default=None, help="UI security tier."
    )
    parser.add_argument("--worktree", action="store_true", help="Create an isolated git worktree.")
    parser.add_argument(
        "--bare", action="store_true", help="Skip plugin/MCP/skill/AGENTS.md auto-discovery."
    )
    parser.add_argument(
        "--tui",
        choices=TUI_MODES,
        default=None,
        help="Interactive TUI mode: fullscreen (Textual), inline (scrollback REPL), or auto.",
    )
    parser.add_argument(
        "--tui-frontend",
        default=None,
        help="TUI frontend plugin: python (default), native, auto, or a plugin frontend ID (e.g. native-cpp).",
    )
    parser.add_argument(
        "--append-system-prompt",
        default=None,
        help="Append instructions to the static system prefix.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=(
            "Per-event idle timeout in seconds while waiting for a turn "
            "(0 disables; overrides [cli].turn_timeout_s)."
        ),
    )
    parser.add_argument(
        "-d",
        "--debug",
        nargs="?",
        const="*",
        default=None,
        metavar="FILTER",
        help="Structured diagnostic logging on stderr (optional subsystem filter).",
    )

    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # serve
    p_serve = sub.add_parser("serve", help="Start standalone tobi-app-server.")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument(
        "--daemon",
        action="store_true",
        help="Run headless daemon scheduler loop and write ~/.tobi/run/server.json (0600).",
    )

    # attach
    p_attach = sub.add_parser("attach", help="Attach to an existing thread/url.")
    p_attach.add_argument("target", help="thread_id or url")
    p_attach.add_argument("--since-seq", type=int, default=None)

    # remote-control / rc
    for alias in ("remote-control", "rc"):
        p_rc = sub.add_parser(alias, help="Show remote-control pairing info.")
        p_rc.add_argument("--thread", default=None)

    # doctor
    p_doc = sub.add_parser("doctor", help="Run cross-platform health checks.")
    p_doc.add_argument("--fix", action="store_true")
    p_doc.add_argument("--json", action="store_true", help="Emit raw JSON.")

    # mcp
    p_mcp = sub.add_parser("mcp", help="Manage MCP servers.")
    p_mcp.add_argument(
        "action", nargs="?", choices=["list", "add", "remove", "status"], default="list"
    )
    p_mcp.add_argument("rest", nargs="*")

    # plugin
    p_plugin = sub.add_parser("plugin", help="Manage Stable Tier and Kernel Tier plugins.")
    p_plugin.add_argument(
        "action",
        nargs="?",
        choices=[
            "list",
            "install",
            "uninstall",
            "enable",
            "disable",
            "configure",
            "reload",
            "init",
            "sdk-path",
        ],
        default="list",
    )
    p_plugin.add_argument("rest", nargs="*")
    p_plugin.add_argument(
        "--local", dest="local_path", default=None, help="Local plugin directory path."
    )
    p_plugin.add_argument("--url", default=None, help="Direct git/tarball/wheel URL.")
    p_plugin.add_argument("--source", default=None, help="Marketplace source alias.")
    p_plugin.add_argument("--version", default=None, help="Plugin version to install.")
    p_plugin.add_argument(
        "-y",
        "--yes",
        "--accept-permissions",
        dest="accepted_permissions",
        action="store_true",
        help="Accept requested plugin permissions.",
    )
    p_plugin.add_argument(
        "--set",
        dest="settings_kv",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Setting key=value pair for configure.",
    )
    p_plugin.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    # marketplace
    p_mkt = sub.add_parser("marketplace", help="Manage federated Git plugin marketplaces.")
    p_mkt.add_argument(
        "action",
        nargs="?",
        choices=["sources", "add", "remove", "sync", "search", "detail"],
        default="sources",
    )
    p_mkt.add_argument("rest", nargs="*")
    p_mkt.add_argument("--branch", default="main", help="Git branch for marketplace source.")
    p_mkt.add_argument(
        "--capability",
        choices=["backend", "sandbox", "frontend", "skills"],
        default=None,
        help="Filter search by capability.",
    )
    p_mkt.add_argument(
        "--trust-tier",
        choices=["official", "verified", "community", "local"],
        default=None,
        help="Filter search by trust tier.",
    )
    p_mkt.add_argument("--source", default=None, help="Filter by marketplace source alias.")
    p_mkt.add_argument("--limit", type=int, default=20, help="Maximum search results.")
    p_mkt.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    # auth & connect
    p_auth = sub.add_parser("auth", help="Manage provider credentials, models, and pricing.")
    p_auth.add_argument(
        "action",
        nargs="?",
        choices=["login", "logout", "status", "models", "pricing"],
        default="status",
    )
    _add_provider_config_flags(p_auth, include_logout=True)

    p_connect = sub.add_parser(
        "connect", help="Interactive wizard to configure a provider (alias of `tobi auth login`)."
    )
    _add_provider_config_flags(p_connect, include_logout=False)

    # acp
    sub.add_parser("acp", help="Run the ACP JSON-RPC 2.0 stdio adapter.")

    # automation / automations
    p_auto = sub.add_parser(
        "automation",
        aliases=["automations"],
        help="Manage background automations, trust pinning, and Review Inbox.",
    )
    p_auto.add_argument(
        "action",
        nargs="?",
        choices=["list", "run", "enable", "disable", "trust", "runs", "apply", "discard", "logs"],
        default="list",
    )
    p_auto.add_argument("rest", nargs="*")
    p_auto.add_argument("--workspace", default=None, help="Target workspace root path.")
    p_auto.add_argument("--sha256", default=None, help="Explicit SHA-256 hash for trust pinning.")
    p_auto.add_argument(
        "--policy",
        choices=["merge", "patch", "cherry_pick"],
        default="merge",
        help="Apply policy for needs_review worktree runs.",
    )
    p_auto.add_argument(
        "--mode",
        choices=["worktree", "read_only"],
        default=None,
        help="Override automation run execution mode.",
    )
    p_auto.add_argument("--status", default=None, help="Filter automation runs by status.")
    p_auto.add_argument("--lines", type=int, default=100, help="Number of log lines to show.")
    p_auto.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    # daemon
    p_daemon = sub.add_parser(
        "daemon",
        help="Manage the Tobi background OS daemon / scheduler service.",
    )
    p_daemon.add_argument(
        "action",
        nargs="?",
        choices=["install", "uninstall", "start", "stop", "status", "logs"],
        default="status",
    )
    p_daemon.add_argument(
        "--no-auto-start",
        dest="auto_start",
        action="store_false",
        default=True,
        help="Do not configure auto-start at OS login when installing daemon.",
    )
    p_daemon.add_argument("--lines", type=int, default=100, help="Number of daemon log lines.")
    p_daemon.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    # tui
    p_tui = sub.add_parser("tui", help="List or probe pluggable TUI frontends.")
    p_tui.add_argument(
        "action",
        nargs="?",
        choices=["list", "probe"],
        default="list",
        help="Subcommand action (list or probe).",
    )
    p_tui.add_argument("target", nargs="?", default=None, help="Frontend ID for `probe`.")
    p_tui.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    return parser


def _add_provider_config_flags(p: argparse.ArgumentParser, *, include_logout: bool = False) -> None:
    p.add_argument("provider", nargs="?", default=None, help="Provider preset or custom name.")
    p.add_argument("--api-key", default=None, help="API key (stored in ~/.tobi/credentials.json).")
    p.add_argument("--api-base", default=None, help="Override API base URL.")
    p.add_argument(
        "--protocol",
        choices=["openai_chat", "openai_responses", "anthropic_messages", "gemini"],
        default=None,
        help="Native wire protocol.",
    )
    p.add_argument("--model", default=None, help="Default model for this provider.")
    p.add_argument(
        "--profile", choices=PROFILES, default=None, help="ModelCapabilityProfile preset."
    )
    p.add_argument(
        "--billing-mode",
        choices=["pay_as_you_go", "subscription", "self_hosted"],
        default=None,
        help="Cost-gating billing model.",
    )
    p.add_argument("--default", dest="set_default", action="store_true", default=True)
    p.add_argument("--no-default", dest="set_default", action="store_false")
    p.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    if include_logout:
        p.add_argument(
            "--remove-config",
            action="store_true",
            help="Also remove [providers.<name>] from config.toml on logout.",
        )
        p.add_argument(
            "--all",
            action="store_true",
            help="Remove all stored credentials on logout.",
        )


def _resolve_policies(args: argparse.Namespace) -> tuple[str | None, str | None]:
    """Derive sandbox_policy / approval_policy from --sandbox / --permission-mode."""
    sandbox = args.sandbox
    approval = None
    if args.permission_mode:
        perm_sandbox, approval = PERMISSION_TO_POLICY[args.permission_mode]
        if sandbox is None:
            sandbox = perm_sandbox
    return sandbox, approval


def _thread_create_params(args: argparse.Namespace, workspace_root: str) -> dict[str, Any]:
    sandbox, approval = _resolve_policies(args)
    params: dict[str, Any] = {"workspace_root": workspace_root}
    if getattr(args, "provider", None):
        params["provider"] = args.provider
    if args.model:
        params["model"] = args.model
    if args.profile:
        params["profile"] = args.profile
    if sandbox:
        params["sandbox_policy"] = sandbox
    if getattr(args, "sandbox_backend", None):
        params["sandbox_backend"] = args.sandbox_backend
    if approval:
        params["approval_policy"] = approval
    if getattr(args, "effort", None):
        params["reasoning_effort"] = args.effort
    if getattr(args, "plan", False):
        params["plan_mode"] = True
    if args.bare:
        params["bare"] = True
    if args.worktree:
        params["worktree"] = True
    if args.append_system_prompt:
        params["append_system_prompt"] = args.append_system_prompt
    if getattr(args, "print_prompt", None) is not None or bool(getattr(args, "stdio_rpc", False)):
        params["non_interactive"] = True
    return params


# ---------------------------------------------------------------------------
# Headless print mode
# ---------------------------------------------------------------------------


async def _run_print(args: argparse.Namespace, prompt: str, client: Any, thread_id: str) -> int:
    """Run one -p turn and print according to --output-format."""
    import json

    fmt = args.output_format
    events: list[dict[str, Any]] = []
    idle_timeout = resolve_turn_timeout(
        getattr(args, "timeout", None),
        workspace_root=os.getcwd(),
        default=DEFAULT_PRINT_IDLE_TIMEOUT_S,
    )

    await client.call("turn.start", {"thread_id": thread_id, "prompt": prompt})
    await _drain_until_turn_done(client, thread_id, events, fmt=fmt, idle_timeout=idle_timeout)

    if fmt == "text":
        sys.stdout.write(_last_assistant_text(events))
        sys.stdout.write("\n")
    elif fmt == "json":
        telemetry = _last_telemetry(events)
        summary = {
            "text": _last_assistant_text(events),
            "thread_id": thread_id,
            "telemetry": telemetry,
        }
        sys.stdout.write(json.dumps(summary, ensure_ascii=False) + "\n")
    # stream-json is emitted live inside _drain_until_turn_done.
    sys.stdout.flush()
    return 0


async def _drain_until_turn_done(
    client: Any,
    thread_id: str,
    events: list,
    *,
    fmt: str = "text",
    idle_timeout: float | None = DEFAULT_PRINT_IDLE_TIMEOUT_S,
) -> None:
    import asyncio
    import json

    # Wait for a terminal turn event; idle_timeout resets on every streamed event
    # so active long-running multi-step turns never abort prematurely.
    while True:
        try:
            if idle_timeout is None:
                envelope = await client.next_event()
            else:
                envelope = await asyncio.wait_for(client.next_event(), timeout=idle_timeout)
        except (TimeoutError, Exception):  # noqa: BLE001
            break
        events.append(envelope)
        params = envelope.get("params") or {}
        if fmt == "stream-json":
            sys.stdout.write(
                json.dumps(
                    {"event": params.get("event"), "payload": params.get("payload", {})},
                    ensure_ascii=False,
                )
                + "\n"
            )
            sys.stdout.flush()
        ev = params.get("event")
        payload = params.get("payload") or {}
        if ev in ("turn.completed", "turn.failed", "turn.cancelled") or (
            ev == "error" and isinstance(payload, dict) and bool(payload.get("turn_id"))
        ):
            break


def _last_assistant_text(events: list[dict[str, Any]]) -> str:
    for env in reversed(events):
        payload = (env.get("params") or {}).get("payload") or {}
        if payload.get("kind") == "assistant_message" and payload.get("text"):
            return payload["text"]
    return ""


def _last_telemetry(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    for env in reversed(events):
        payload = (env.get("params") or {}).get("payload") or {}
        if payload.get("kind") == "telemetry":
            return payload.get("telemetry", payload)
    return None


# ---------------------------------------------------------------------------
# Main dispatch
# ---------------------------------------------------------------------------

# Known subcommand names (kept in sync with ``build_parser``).
_SUBCOMMANDS = frozenset(
    {
        "serve",
        "attach",
        "remote-control",
        "rc",
        "doctor",
        "mcp",
        "plugin",
        "marketplace",
        "automation",
        "automations",
        "daemon",
        "auth",
        "connect",
        "acp",
        "tui",
    }
)


# Flags that consume the following token as their value. Used by
# :func:`_split_prompt` so a value (e.g. ``json`` for ``--output-format``) is
# never mistaken for the interactive prompt.
_VALUE_FLAGS = frozenset(
    {
        "--provider",
        "--model",
        "--profile",
        "--effort",
        "--sandbox",
        "--sandbox-backend",
        "--permission-mode",
        "--append-system-prompt",
        "--timeout",
        "--tui",
        "--tui-frontend",
        "-d",
        "--debug",
        "--output-format",
        "-r",
        "--resume",
    }
)


def _split_prompt(argv: list[str]) -> tuple[list[str], str | None]:
    """Separate a leading interactive prompt from subcommand/flags.

    ``tobi "<prompt>"`` and ``tobi --model m "<prompt>"`` must NOT be parsed as
    a subcommand. The first bare token (not consumed as a flag value) that is
    not a known subcommand is treated as the prompt, preserving all flags.
    """
    out: list[str] = []
    prompt: str | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok.startswith("-"):
            out.append(tok)
            nxt = argv[i + 1] if i + 1 < len(argv) else None
            if nxt is not None and not nxt.startswith("-"):
                if tok in ("-p", "--print"):
                    # -p consumes the following token as its prompt.
                    out.append(nxt)
                    i += 2
                    continue
                # Flags with a *required* value always consume the next token.
                if tok in _VALUE_FLAGS:
                    out.append(nxt)
                    i += 2
                    continue
            i += 1
            continue
        # First bare token: subcommand or prompt.
        if prompt is None and tok in _SUBCOMMANDS:
            out.extend(argv[i:])
            return out, None
        if prompt is None:
            prompt = tok
        else:
            # Combine subsequent bare tokens into the prompt.
            prompt = f"{prompt} {tok}"
        i += 1
    return out, prompt


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the ``tobi`` command."""
    try:
        from tobi_harness.tls import configure_tls

        configure_tls()
    except Exception:  # noqa: BLE001
        pass
    raw = list(sys.argv[1:] if argv is None else argv)
    rest, prompt = _split_prompt(raw)
    parser = build_parser()
    args = parser.parse_args(rest)
    args.prompt = prompt

    import asyncio

    from ._runtime import dispatch

    try:
        return asyncio.run(dispatch(args))
    except KeyboardInterrupt:
        sys.stderr.write("\ninterrupted\n")
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
