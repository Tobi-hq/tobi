"""Non-interactive session execution, thread resolution, and stdin helpers."""

from __future__ import annotations

import argparse
import json
import sys

from . import _runtime as _rt
from .client import RpcClient


async def _cmd_session(args: argparse.Namespace) -> int:
    """Interactive / prompt / print / continue / resume."""
    from .cli import _run_print

    ws = _rt._workspace_root()
    mode = _rt._resolve_tui_mode(args)
    is_headless = args.print_prompt is not None or bool(getattr(args, "stdio_rpc", False))
    frontend = None
    if not is_headless:
        from .tui_frontends import TuiLaunchContext, launch_native_tui, resolve_tui_frontend

        try:
            frontend = resolve_tui_frontend(
                getattr(args, "tui_frontend", None),
                mode=mode,
                workspace_root=ws,
            )
        except RuntimeError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 2

        if frontend.runtime == "native" and getattr(args, "resume", None) != "":
            resume_val = getattr(args, "resume", None)
            extra = ["--isolated"] if getattr(args, "isolated", False) else []
            return launch_native_tui(
                frontend,
                TuiLaunchContext(
                    workspace_root=ws,
                    mode=mode,
                    thread_id=resume_val if isinstance(resume_val, str) and resume_val else None,
                    continue_session=bool(getattr(args, "continue_session", False)),
                    prompt=args.prompt,
                    extra_args=extra,
                ),
            )

    _rt._maybe_first_run_onboarding(args)
    client, _kernel = await _rt._open_client(args)
    try:
        # Bare `-r` / `--resume` with no ID opens the interactive thread picker (or prints a clean list).
        if getattr(args, "resume", None) == "":
            listing = await client.call("thread.list", {"workspace_root": ws, "limit": 50})
            threads = listing if isinstance(listing, list) else listing.get("threads", [])
            if not threads:
                sys.stdout.write("No saved threads found in this workspace.\n")
                return 0
            if args.print_prompt is not None or not (sys.stdin.isatty() and sys.stdout.isatty()):
                if getattr(args, "output_format", "text") == "json":
                    sys.stdout.write(
                        json.dumps({"threads": threads}, indent=2, ensure_ascii=False, default=str)
                        + "\n"
                    )
                else:
                    from .tui_format import format_command_result

                    sys.stdout.write(
                        str(format_command_result("/resume", {"threads": threads}, use_rich=False))
                        + "\n"
                    )
                return 0
            if (
                frontend is not None
                and frontend.runtime == "python"
                and _rt._can_use_fullscreen_tui(mode)
            ):
                return await _rt._launch_python_tui(
                    frontend,
                    client,
                    mode=mode,
                    thread_id=None,
                    workspace_root=ws,
                    snapshot=None,
                    initial_prompt=args.prompt,
                    open_resume_picker=True,
                    initial_threads=threads,
                )
            from .tui_format import format_command_result

            sys.stdout.write(
                str(format_command_result("/resume", {"threads": threads}, use_rich=False)) + "\n"
            )
            sys.stdout.write("Select thread # to resume (or Enter to cancel): ")
            sys.stdout.flush()
            try:
                choice = input().strip()
            except EOFError:
                return 0
            if not choice:
                return 0
            if choice.isdigit() and 1 <= int(choice) <= len(threads):
                chosen_tid = str(
                    threads[int(choice) - 1].get("thread_id")
                    or threads[int(choice) - 1].get("threadId")
                    or ""
                )
            else:
                chosen_tid = choice
            if not chosen_tid:
                return 0
            if frontend is not None and frontend.runtime == "native":
                from .tui_frontends import TuiLaunchContext, launch_native_tui

                extra = ["--isolated"] if getattr(args, "isolated", False) else []
                return launch_native_tui(
                    frontend,
                    TuiLaunchContext(
                        workspace_root=ws,
                        mode=mode,
                        thread_id=chosen_tid,
                        prompt=args.prompt,
                        extra_args=extra,
                    ),
                )
            snap = await client.attach(chosen_tid, since_seq=0)
            return await _rt._launch_python_tui(
                frontend,
                client,
                mode=mode,
                thread_id=chosen_tid,
                workspace_root=ws,
                snapshot=snap if isinstance(snap, dict) else None,
                initial_prompt=args.prompt,
            )

        resuming = bool(getattr(args, "continue_session", False) or getattr(args, "resume", None))
        thread_id = await _resolve_thread(args, client)

        # Print / headless mode.
        if args.print_prompt is not None:
            prompt = args.print_prompt or _read_stdin()
            if thread_id is None:
                thread_id = await _create_thread(args, client)
            # Subscribe to live events before starting the turn so the print
            # mode can stream/drain them (in-process + stdio transports).
            await client.attach(thread_id)
            return await _run_print(args, prompt, client, thread_id)

        # Positional prompt starts Turn 1 in interactive mode.
        if thread_id is None:
            thread_id = await _create_thread(args, client)
        snapshot = await client.attach(thread_id, since_seq=0 if resuming else None)
        snap = snapshot if isinstance(snapshot, dict) else None
        return await _rt._launch_python_tui(
            frontend,
            client,
            mode=mode,
            thread_id=thread_id,
            workspace_root=ws,
            snapshot=snap,
            initial_prompt=args.prompt,
        )
    finally:
        await client.close()


async def _start_initial_turn(client: RpcClient, thread_id: str, prompt: str) -> None:
    try:
        await client.call("turn.start", {"thread_id": thread_id, "prompt": prompt})
    except Exception:  # noqa: BLE001 - best-effort initial prompt
        pass


async def _resolve_thread(args: argparse.Namespace, client: RpcClient) -> str | None:
    if getattr(args, "continue_session", False):
        listing = await client.call("thread.list", {"workspace_root": _rt._workspace_root()})
        threads = listing if isinstance(listing, list) else listing.get("threads", [])
        if threads:
            first = threads[0]
            return first.get("thread_id") or first.get("threadId")
        return None
    resume = getattr(args, "resume", None)
    if resume:
        listing = await client.call(
            "thread.list", {"workspace_root": _rt._workspace_root(), "limit": 50}
        )
        threads = listing if isinstance(listing, list) else listing.get("threads", [])
        if resume.isdigit():
            idx = int(resume)
            if 1 <= idx <= len(threads):
                return threads[idx - 1].get("thread_id") or threads[idx - 1].get("threadId")
        for t in threads:
            if resume in (t.get("thread_id"), t.get("threadId"), t.get("title")):
                tid = t.get("thread_id") or t.get("threadId")
                return tid
        prefix_matches = [
            str(t.get("thread_id") or t.get("threadId") or "")
            for t in threads
            if str(t.get("thread_id") or t.get("threadId") or "").startswith(resume)
        ]
        if len(prefix_matches) == 1:
            return prefix_matches[0]
        # Assume it is a raw thread_id; _cmd_session performs the single attach.
        return resume
    return None


async def _create_thread(args: argparse.Namespace, client: RpcClient) -> str:
    from .cli import _thread_create_params

    params = _thread_create_params(args, _rt._workspace_root())
    result = await client.call("thread.create", params)
    thread_id = (result or {}).get("thread_id") or (result or {}).get("threadId")
    return thread_id


def _read_stdin() -> str:
    try:
        if not sys.stdin.isatty():
            return sys.stdin.read()
    except Exception:  # noqa: BLE001
        pass
    return ""
