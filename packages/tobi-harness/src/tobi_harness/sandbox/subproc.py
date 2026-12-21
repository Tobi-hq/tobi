"""Cross-platform, Windows-safe subprocess helpers.

Guarantees:
  * Always defaults ``stdin=subprocess.DEVNULL`` so spawning under a parent with
    an invalid/closed stdin handle (pytest capture, Electron GUI without console)
    never fails with ``WinError 6: invalid handle``.
  * On Windows (``sys.platform == "win32"``), passes
    ``CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`` so Electron Desktop never
    flashes transient console windows and process-tree termination isolates
    children cleanly.
  * On POSIX, async spawns start a new session (``start_new_session=True``) so
    ``os.killpg`` can clean up the full tree.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from typing import Any


def win_creationflags(*, new_group: bool = True) -> int:
    """Return Windows creation flags (0 on non-Windows)."""
    if sys.platform != "win32":
        return 0
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    if new_group:
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    return flags


def run_sync(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    text: bool = True,
    encoding: str | None = None,
    errors: str | None = None,
    stdin: Any = subprocess.DEVNULL,
    retries: int = 1,
) -> subprocess.CompletedProcess[Any]:
    """Run a child process synchronously with Windows handle & console safety."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": text,
        "timeout": timeout,
        "stdin": stdin,
    }
    if text:
        kwargs["encoding"] = "utf-8" if encoding is None else encoding
        kwargs["errors"] = "replace" if errors is None else errors
    else:
        if encoding is not None:
            kwargs["encoding"] = encoding
        if errors is not None:
            kwargs["errors"] = errors
    if cwd is not None:
        kwargs["cwd"] = cwd
    if env is not None:
        kwargs["env"] = env
    if sys.platform == "win32":
        kwargs["creationflags"] = win_creationflags(new_group=False)

    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            return subprocess.run(argv, **kwargs)
        except OSError:
            if attempt < attempts - 1:
                time.sleep(0.05 * (attempt + 1))
                continue
            raise
    raise AssertionError("unreachable")  # pragma: no cover


async def spawn_async(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    stdin: Any = asyncio.subprocess.DEVNULL,
    limit: int | None = None,
) -> asyncio.subprocess.Process:
    """Spawn an async child process with process-tree isolation."""
    kwargs: dict[str, Any] = {
        "stdin": stdin,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
    }
    if limit is not None:
        kwargs["limit"] = limit
    if cwd is not None:
        kwargs["cwd"] = cwd
    if env is not None:
        kwargs["env"] = env
    if sys.platform == "win32":
        kwargs["creationflags"] = win_creationflags(new_group=True)
    else:
        kwargs["start_new_session"] = True
    return await asyncio.create_subprocess_exec(*argv, **kwargs)


__all__ = ["run_sync", "spawn_async", "win_creationflags"]
