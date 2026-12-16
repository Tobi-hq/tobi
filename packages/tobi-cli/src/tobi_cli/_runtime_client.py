"""Client transport selection, kernel fallback, and TUI mode resolution."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from .client import RpcClient, make_transport


def _workspace_root() -> str:
    return os.environ.get("TOBI_WORKSPACE_ROOT") or os.getcwd()


async def _open_client(args: argparse.Namespace) -> tuple[RpcClient, Any]:
    """Open an RpcClient.

    For interactive TUI and ``attach`` sessions (unless ``--isolated`` / pytest),
    prefers attaching to the shared local ``tobi-app-server`` over WebSocket so
    Desktop and multiple TUI sessions mirror chats and approvals in real time.
    Falls back cleanly to an in-process kernel or ``tobi-app-server --stdio``.
    """
    cmd = getattr(args, "command", None)
    prefer_shared_server = cmd == "attach" or (
        cmd is None
        and getattr(args, "print_prompt", None) is None
        and not bool(getattr(args, "stdio_rpc", False))
    )
    if (
        prefer_shared_server
        and not getattr(args, "isolated", False)
        and os.environ.get("TOBI_ISOLATED") != "1"
        and not os.environ.get("PYTEST_CURRENT_TEST")
    ):
        try:
            import asyncio

            from ._shared_server import ensure_shared_server

            info = await asyncio.to_thread(ensure_shared_server, _workspace_root())
            if info and info.get("ws_url"):
                transport = make_transport("ws", url=str(info["ws_url"]), token=info.get("token"))
                client = RpcClient(transport)
                await client.start()
                return client, None
        except Exception:  # noqa: BLE001 - fall back to local kernel/stdio
            pass

    from . import _runtime as _rt

    kernel = _rt._try_build_kernel()
    if kernel is not None:
        transport = make_transport("inprocess", kernel=kernel)
        client = RpcClient(transport)
        await client.start()
        return client, kernel
    # Fallback: spawn tobi-app-server over stdio.
    argv = [os.environ.get("TOBI_APP_SERVER", "tobi-app-server")]
    transport = make_transport("stdio", argv=argv, cwd=_workspace_root())
    client = RpcClient(transport)
    await client.start()
    return client, None


def _try_build_kernel() -> Any:
    """Best-effort in-process kernel via the harness, if importable.

    Prefers the shared :class:`ServerKernel` with its persistent stores. If the
    default persistent stores cannot be created (e.g. a read-only/sandboxed
    environment), falls back to an in-memory kernel so headless/CI runs still
    work; returns ``None`` if the harness is unavailable entirely (caller then
    spawns ``tobi-app-server`` over stdio).
    """
    try:  # pragma: no cover - depends on harness app_server
        from .acp import build_local_kernel

        return build_local_kernel()
    except Exception:  # noqa: BLE001
        pass
    try:  # pragma: no cover - in-memory fallback
        from tobi_harness.kernel import ServerKernel
        from tobi_harness.stores.session_store import SessionStore

        return ServerKernel(store=SessionStore(":memory:"), archive=_InMemoryArchive())
    except Exception:  # noqa: BLE001
        return None


class _InMemoryArchive:
    """Non-persistent archive stand-in used only for the in-memory fallback."""

    def __init__(self) -> None:
        self._steps: dict[str, dict[int, str]] = {}

    def archive_step(self, thread_id: str, meta: Any, raw: str) -> str:
        self._steps.setdefault(thread_id, {})[meta.step] = raw
        return f"mem://{thread_id}/{meta.step}"

    def get_steps(self, thread_id: str, step_ids: list[int]) -> list[dict[str, Any]]:
        store = self._steps.get(thread_id, {})
        return [{"step_id": s, "content": store.get(s, "")} for s in step_ids]

    def write_meta(self, thread_id: str, meta: dict[str, Any]) -> None:
        return None

    def list_steps(self, thread_id: str) -> list[int]:
        return sorted(self._steps.get(thread_id, {}))


def _resolve_tui_mode(args: argparse.Namespace) -> str:
    explicit = getattr(args, "tui", None)
    if explicit in ("fullscreen", "inline", "auto"):
        return str(explicit)
    try:
        from tobi_harness.providers import load_config

        cfg_mode = load_config(workspace_root=_workspace_root()).get("tui_mode")
        if cfg_mode in ("fullscreen", "inline", "auto"):
            return str(cfg_mode)
    except Exception:  # noqa: BLE001
        pass
    return "auto"


def _can_use_fullscreen_tui(mode: str) -> bool:
    if mode == "inline":
        return False
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
    except Exception:  # noqa: BLE001
        return False
    try:
        import textual  # noqa: F401
    except ImportError:
        return False
    return True


async def _launch_python_tui(
    frontend: Any,
    client: RpcClient,
    *,
    mode: str,
    thread_id: str | None,
    workspace_root: str,
    snapshot: dict[str, Any] | None,
    initial_prompt: str | None = None,
    open_resume_picker: bool = False,
    initial_threads: list[dict[str, Any]] | None = None,
) -> int:
    fid = getattr(frontend, "id", "") if frontend is not None else ""
    entry = getattr(frontend, "entry", "") if frontend is not None else ""
    if fid not in ("python-fullscreen", "python-inline") and entry and ":" in entry:
        import importlib
        import inspect

        mod_name, _, attr = entry.partition(":")
        mod = importlib.import_module(mod_name)
        fn = getattr(mod, attr)
        res = fn(
            client,
            thread_id=thread_id,
            workspace_root=workspace_root,
            snapshot=snapshot,
            initial_prompt=initial_prompt,
        )
        if inspect.isawaitable(res):
            return int((await res) or 0)
        return int(res or 0)

    use_fullscreen = (fid == "python-fullscreen") or (
        fid != "python-inline" and _can_use_fullscreen_tui(mode)
    )
    if use_fullscreen:
        from .tui_app import run_fullscreen_tui

        return await run_fullscreen_tui(
            client,
            thread_id=thread_id,
            workspace_root=workspace_root,
            snapshot=snapshot,
            initial_prompt=initial_prompt,
            open_resume_picker=open_resume_picker,
            initial_threads=initial_threads,
        )
    from .tui import TuiSession

    tui = TuiSession(
        client,
        thread_id=thread_id,
        workspace_root=workspace_root,
        snapshot=snapshot,
    )
    return await tui.run(initial_prompt=initial_prompt)
