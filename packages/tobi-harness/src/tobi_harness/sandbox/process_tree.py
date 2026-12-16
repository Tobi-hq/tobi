"""Deterministic process-tree cleanup.

On POSIX we run children in their own process group and ``killpg`` the group.
On Windows we prefer ``psutil`` recursive termination (optional dependency) and
fall back to ``taskkill /T /F``. No hard dependency on ``psutil``.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

from .subproc import run_sync

try:  # optional
    import psutil  # type: ignore

    _HAS_PSUTIL = True
except ImportError:  # pragma: no cover - environment dependent
    psutil = None  # type: ignore
    _HAS_PSUTIL = False


def kill_process_tree(pid: int, *, timeout: float = 5.0) -> None:
    """Terminate ``pid`` and all descendants, best-effort, never raising."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        _kill_windows(pid)
    else:
        _kill_posix(pid)


def _kill_posix(pid: int) -> None:
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if _HAS_PSUTIL:  # pragma: no cover - posix optional
        try:
            proc = psutil.Process(pid)  # type: ignore[attr-defined]
            for child in proc.children(recursive=True):
                try:
                    child.kill()
                except psutil.NoSuchProcess:  # type: ignore[attr-defined]
                    pass
        except Exception:  # noqa: BLE001
            pass


def _kill_windows(pid: int) -> None:
    if _HAS_PSUTIL:
        try:
            parent = psutil.Process(pid)  # type: ignore[attr-defined]
            procs = parent.children(recursive=True)
            procs.append(parent)
            for p in procs:
                try:
                    p.terminate()
                except Exception:  # noqa: BLE001
                    pass
            gone, alive = psutil.wait_procs(procs, timeout=3.0)  # type: ignore[attr-defined]
            for p in alive:
                try:
                    p.kill()
                except Exception:  # noqa: BLE001
                    pass
            return
        except Exception:  # noqa: BLE001
            pass
    # Fallback: taskkill the whole tree.
    try:
        run_sync(["taskkill", "/F", "/T", "/PID", str(pid)], timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def cleanup_handle(proc: subprocess.Popen) -> None:
    """Terminate a ``subprocess.Popen`` process and its entire descendant tree."""
    kill_process_tree(proc.pid)


__all__ = ["kill_process_tree", "cleanup_handle", "psutil", "_HAS_PSUTIL"]
