"""Runtime wiring: translate parsed CLI args into transport + action.

Kept separate from :mod:`tobi_cli.cli` so argument parsing stays unit-testable
without touching transports or the network.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from ._runtime_client import (
    _can_use_fullscreen_tui,
    _InMemoryArchive,
    _launch_python_tui,
    _open_client,
    _resolve_tui_mode,
    _try_build_kernel,
    _workspace_root,
)
from ._runtime_mgmt import (
    _cmd_auth,
    _cmd_management,
    _init_plugin_scaffold,
    _maybe_first_run_onboarding,
    _parse_kv_pairs,
)
from ._runtime_session import (
    _cmd_session,
    _create_thread,
    _read_stdin,
    _resolve_thread,
    _start_initial_turn,
)


async def dispatch(args: argparse.Namespace) -> int:
    """Dispatch parsed CLI arguments to the appropriate subcommand or session runner."""
    cmd = args.command

    if cmd == "acp":
        from .acp import run_acp

        # Reuse the shared kernel (persistent, with in-memory fallback so the
        # adapter still runs in constrained/CI environments).
        return await run_acp(_try_build_kernel())

    if cmd == "tui":
        return await _cmd_tui(args)

    if cmd == "doctor":
        return await _cmd_doctor(args)

    if cmd == "serve":
        return await _cmd_serve(args)

    if cmd in ("remote-control", "rc"):
        return await _cmd_remote(args)

    if cmd == "attach":
        return await _cmd_attach(args)

    if cmd in ("auth", "connect"):
        return await _cmd_auth(args)

    if cmd in ("mcp", "plugin", "marketplace", "automation", "automations", "daemon"):
        return await _cmd_management(args)

    # Default: interactive / prompt / print / continue / resume
    return await _cmd_session(args)


async def _cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import format_doctor, run_doctor

    report = await run_doctor(fix=getattr(args, "fix", False))
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write(format_doctor(report) + "\n")
    if "ok" in report:
        # Authoritative harness verdict (optional checks like ripgrep/git-bash
        # do not fail the run).
        failed = not bool(report["ok"])
    else:
        failed = any(c.get("status") == "fail" for c in report.get("checks", []))
    return 1 if failed else 0


async def _cmd_serve(args: argparse.Namespace) -> int:
    """Start a standalone tobi-app-server. Delegates to the harness server."""
    try:  # pragma: no cover - depends on harness
        from tobi_harness import app_server as harness_app_server  # type: ignore
    except Exception:  # noqa: BLE001
        sys.stderr.write("tobi-harness app_server not available\n")
        return 1
    serve = None
    for name in ("serve", "run_server", "main"):
        fn = getattr(harness_app_server, name, None)
        if callable(fn):
            serve = fn
            break
    if serve is None:
        sys.stderr.write("no server entrypoint found in tobi_harness.app_server\n")
        return 1
    import inspect

    kwargs: dict[str, Any] = {
        "host": getattr(args, "host", "127.0.0.1"),
        "port": getattr(args, "port", 8765),
    }
    daemon_flag = bool(getattr(args, "daemon", False))
    try:
        params = inspect.signature(serve).parameters
        if daemon_flag or "daemon" in params:
            kwargs["daemon"] = daemon_flag
    except (TypeError, ValueError):
        if daemon_flag:
            kwargs["daemon"] = True
    result = serve(**kwargs)
    if inspect.isawaitable(result):
        await result
    return 0


async def _cmd_remote(args: argparse.Namespace) -> int:
    client, _ = await _open_client(args)
    try:
        params = {"thread_id": args.thread} if getattr(args, "thread", None) else {}
        info = await client.call("remote.info", params)
        sys.stdout.write(json.dumps(info, indent=2) + "\n")
        return 0
    finally:
        await client.close()


async def _cmd_tui(args: argparse.Namespace) -> int:
    """List or probe pluggable Python and native TUI frontends without loading Textual/Kernel."""
    from .tui_frontends import discover_tui_frontends, probe_native_tui

    action = getattr(args, "action", "list")
    target = getattr(args, "target", None)
    as_json = bool(getattr(args, "json", False))
    descs = discover_tui_frontends(workspace_root=_workspace_root())

    if action == "list":
        if as_json:
            sys.stdout.write(
                json.dumps({"frontends": [d.to_dict() for d in descs]}, indent=2) + "\n"
            )
            return 0
        sys.stdout.write(
            f"{'ID':<18} {'RUNTIME':<8} {'MODES':<18} {'PRI':>4}  {'AVAIL':<5}  {'SOURCE':<10} DETAILS\n"
        )
        for d in descs:
            modes_s = ",".join(d.modes)
            avail_s = "yes" if d.available else "no"
            detail = d.unavailable_reason or (
                d.command[0] if d.command else d.entry or d.description
            )
            sys.stdout.write(
                f"{d.id:<18} {d.runtime:<8} {modes_s:<18} {d.priority:>4}  "
                f"{avail_s:<5}  {d.source:<10} {detail}\n"
            )
        return 0

    # probe
    by_id = {d.id.lower(): d for d in descs}
    targets = [by_id[target.lower()]] if target and target.lower() in by_id else None
    if target and targets is None:
        msg = f"Unknown TUI frontend: {target!r}"
        if as_json:
            sys.stdout.write(json.dumps({"error": msg}, indent=2) + "\n")
        else:
            sys.stderr.write(msg + "\n")
        return 1
    if targets is None:
        targets = [d for d in descs if d.runtime == "native"] or descs

    results: list[dict[str, Any]] = []
    any_ok = False
    for d in targets:
        entry = d.to_dict()
        if d.runtime == "native":
            probe_data = probe_native_tui(d)
            entry["probe"] = probe_data
            entry["probe_ok"] = probe_data is not None
            if probe_data is not None:
                any_ok = True
        else:
            entry["probe"] = {"runtime": "python", "id": d.id, "modes": list(d.modes)}
            entry["probe_ok"] = d.available
            if d.available:
                any_ok = True
        results.append(entry)

    if as_json:
        payload: Any = results[0] if (target and len(results) == 1) else {"frontends": results}
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        for item in results:
            status = (
                "OK"
                if item["probe_ok"]
                else f"FAIL ({item.get('unavailable_reason') or 'probe failed'})"
            )
            sys.stdout.write(f"{item['id']} [{item['runtime']}]: {status}\n")
            if item.get("probe"):
                sys.stdout.write(f"  probe: {json.dumps(item['probe'])}\n")
    return 0 if any_ok else 1


async def _cmd_attach(args: argparse.Namespace) -> int:
    from .tui_frontends import TuiLaunchContext, launch_native_tui, resolve_tui_frontend

    mode = _resolve_tui_mode(args)
    ws = _workspace_root()
    try:
        frontend = resolve_tui_frontend(
            getattr(args, "tui_frontend", None), mode=mode, workspace_root=ws
        )
    except RuntimeError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2

    thread_id = args.target
    since = getattr(args, "since_seq", None)
    if frontend.runtime == "native":
        extra = ["--isolated"] if getattr(args, "isolated", False) else []
        return launch_native_tui(
            frontend,
            TuiLaunchContext(
                workspace_root=ws,
                mode=mode,
                thread_id=thread_id,
                since_seq=since,
                extra_args=extra,
            ),
        )

    client, _ = await _open_client(args)
    try:
        snapshot = await client.attach(thread_id, since)
        snap = snapshot if isinstance(snapshot, dict) else None
        return await _launch_python_tui(
            frontend,
            client,
            mode=mode,
            thread_id=thread_id,
            workspace_root=ws,
            snapshot=snap,
        )
    finally:
        await client.close()


__all__ = [
    "_InMemoryArchive",
    "_can_use_fullscreen_tui",
    "_cmd_attach",
    "_cmd_auth",
    "_cmd_doctor",
    "_cmd_management",
    "_cmd_remote",
    "_cmd_serve",
    "_cmd_session",
    "_cmd_tui",
    "_create_thread",
    "_init_plugin_scaffold",
    "_launch_python_tui",
    "_maybe_first_run_onboarding",
    "_open_client",
    "_parse_kv_pairs",
    "_read_stdin",
    "_resolve_thread",
    "_resolve_tui_mode",
    "_start_initial_turn",
    "_try_build_kernel",
    "_workspace_root",
    "dispatch",
]
