"""Auto-discovery and on-demand launch for the shared local ``tobi-app-server``.

Enables live cross-client chat and approval mirroring across ``tobi`` TUI,
Tobi Desktop (Electron), and native TUI frontends without requiring users to
manually run ``tobi serve`` first. Automatically detects and atomically cleans
up stale ``~/.tobi/run/server.json`` descriptors (corrupt JSON, dead PID, or
unreachable/unhealthy port) without racing a live server.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
_LAUNCH_LOCK_STALE_S = 15.0
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_STILL_ACTIVE = 259
_WIN_ERROR_ACCESS_DENIED = 5


def _tobi_home() -> Path:
    env = os.environ.get("TOBI_HOME", "").strip()
    return Path(env) if env else Path.home() / ".tobi"


def _server_info_path() -> Path:
    return _tobi_home() / "run" / "server.json"


def _launch_lock_path() -> Path:
    return _tobi_home() / "run" / "server.launch.lock"


def _normalize_ws_url(url: str) -> str:
    parsed = urlsplit(url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    netloc = parsed.netloc
    path = parsed.path or "/ws"
    if path == "/":
        path = "/ws"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{scheme}://{netloc}{path}{query}"


def _pid_is_alive(pid: int) -> bool:
    """Cross-platform zero-dependency process liveness check."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform == "win32":
        win_dll_cls = getattr(ctypes, "WinDLL", None)
        if win_dll_cls is None:
            return True
        try:
            kernel32 = win_dll_cls("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_uint32),
            ]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
        except (AttributeError, OSError):
            return True
        handle = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if not handle:
            err = ctypes.get_last_error()
            return err == _WIN_ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_uint32(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok and exit_code.value == _WIN_STILL_ACTIVE)
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _unlink_if_unchanged(path: Path, expected_raw: bytes) -> bool:
    """Atomically unlink ``path`` only if its bytes still match ``expected_raw``.

    Prevents a stale-file cleanup from deleting a fresh ``server.json`` written
    concurrently by a newly started healthy server.
    """
    try:
        current_raw = path.read_bytes()
    except OSError:
        return False
    if current_raw != expected_raw:
        return False
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _inspect_server_info(
    path: Path, *, timeout: float = 0.75
) -> tuple[dict[str, Any] | None, str | None, bytes | None]:
    """Read and validate ``server.json``.

    Returns ``(connection_info, stale_reason, raw_bytes)``.
    ``stale_reason`` is ``None`` when healthy or when the file does not exist.
    """
    try:
        raw_bytes = path.read_bytes()
    except FileNotFoundError:
        return None, None, None
    except OSError:
        return None, None, None

    try:
        info = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, "corrupt_json", raw_bytes
    if not isinstance(info, dict):
        return None, "corrupt_json", raw_bytes

    raw_pid = info.get("pid")
    if raw_pid is not None:
        if not isinstance(raw_pid, int) or isinstance(raw_pid, bool) or raw_pid <= 0:
            return None, "invalid_pid", raw_bytes
        if not _pid_is_alive(raw_pid):
            return None, "dead_pid", raw_bytes

    url = str(info.get("url") or "").strip().rstrip("/")
    if not url:
        host = str(info.get("host") or "").strip()
        port = info.get("port")
        if host and isinstance(port, int) and not isinstance(port, bool) and port > 0:
            url = f"http://{host}:{port}"
    if not url:
        return None, "invalid_url", raw_bytes

    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or hostname not in _LOOPBACK_HOSTS:
        return None, "invalid_url", raw_bytes

    health_url = f"{parsed.scheme}://{parsed.netloc}/health"
    req = urllib.request.Request(health_url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None, "unhealthy_port", raw_bytes
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return None, "unreachable_port", raw_bytes

    if not isinstance(body, dict) or body.get("status") != "ok":
        return None, "unhealthy_port", raw_bytes

    port_val = parsed.port or (443 if parsed.scheme == "https" else 80)
    token = str(info.get("token") or "").strip() or None
    return (
        {
            "host": hostname,
            "port": port_val,
            "url": f"{parsed.scheme}://{parsed.netloc}",
            "ws_url": _normalize_ws_url(f"{parsed.scheme}://{parsed.netloc}/ws"),
            "token": token,
            "pid": raw_pid,
        },
        None,
        raw_bytes,
    )


def cleanup_stale_server_info(timeout: float = 0.5) -> dict[str, Any]:
    """Detect and atomically remove a stale ``server.json`` (corrupt/dead PID/dead port)."""
    path = _server_info_path()
    info, reason, raw_bytes = _inspect_server_info(path, timeout=timeout)
    if info is not None or reason is None or raw_bytes is None:
        return {"removed": False, "reason": None, "healthy": info is not None, "path": str(path)}
    removed = _unlink_if_unchanged(path, raw_bytes)
    return {"removed": removed, "reason": reason, "healthy": False, "path": str(path)}


def probe_shared_server(
    timeout: float = 0.75, *, cleanup_stale: bool = True
) -> dict[str, Any] | None:
    """Inspect ``~/.tobi/run/server.json`` and verify ``GET /health`` responds ok.

    When ``cleanup_stale`` is True (default), automatically removes stale
    descriptors (corrupt JSON, dead PID, or unreachable/unhealthy port) only if
    the file has not been replaced concurrently by a healthy server.
    """
    path = _server_info_path()
    info, reason, raw_bytes = _inspect_server_info(path, timeout=timeout)
    if info is not None:
        return info
    if cleanup_stale and reason is not None and raw_bytes is not None:
        _unlink_if_unchanged(path, raw_bytes)
    return None


@contextmanager
def _acquire_launch_lock(wait_timeout: float = 2.0):
    """Best-effort cross-process lock around spawning a fresh shared server."""
    lock_path = _launch_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    acquired = False
    deadline = time.monotonic() + max(0.2, wait_timeout)
    while time.monotonic() < deadline:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            try:
                st = lock_path.stat()
                if (time.time() - st.st_mtime) > _LAUNCH_LOCK_STALE_S:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            time.sleep(0.05)
        except OSError:
            break
    try:
        yield acquired
    finally:
        if acquired:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass


def _build_detached_server_cmd(workspace_root: str | None = None) -> list[str]:
    custom = os.environ.get("TOBI_APP_SERVER", "").strip()
    if custom:
        cmd = [custom]
    else:
        py_exe = Path(sys.executable)
        if sys.platform == "win32":
            pythonw = py_exe.with_name("pythonw.exe")
            if pythonw.is_file():
                py_exe = pythonw
        cmd = [str(py_exe), "-m", "tobi_harness.app_server"]
    cmd.extend(["--host", "127.0.0.1", "--port", "0"])
    if workspace_root:
        cmd.extend(["--workspace", workspace_root])
    return cmd


def ensure_shared_server(
    workspace_root: str | None = None, *, timeout: float = 6.0
) -> dict[str, Any] | None:
    """Return connection info for a healthy shared local server, starting one if needed."""
    existing = probe_shared_server(timeout=0.5, cleanup_stale=True)
    if existing is not None:
        return existing

    with _acquire_launch_lock(wait_timeout=min(2.0, max(0.3, timeout * 0.4))):
        # Re-check inside lock in case another client just finished starting it.
        existing = probe_shared_server(timeout=0.5, cleanup_stale=True)
        if existing is not None:
            return existing

        cmd = _build_detached_server_cmd(workspace_root)
        env = dict(os.environ)
        pkg_paths = [
            p
            for p in sys.path
            if isinstance(p, str)
            and p
            and (
                Path(p, "tobi_harness").is_dir()
                or Path(p, "tobi_core").is_dir()
                or Path(p, "tobi_cli").is_dir()
            )
        ]
        if pkg_paths and not env.get("PYTHONPATH"):
            env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(pkg_paths))

        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": workspace_root or os.getcwd(),
            "env": env,
        }
        if sys.platform == "win32":
            # Note: combining DETACHED_PROCESS with CREATE_NO_WINDOW is invalid in Win32.
            flags = 0
            for flag_name in (
                "CREATE_NO_WINDOW",
                "CREATE_NEW_PROCESS_GROUP",
            ):
                flags |= int(getattr(subprocess, flag_name, 0))
            if flags:
                popen_kwargs["creationflags"] = flags
        else:
            popen_kwargs["start_new_session"] = True

        try:
            subprocess.Popen(cmd, **popen_kwargs)
        except OSError:
            return None

        deadline = time.monotonic() + max(0.5, timeout)
        while time.monotonic() < deadline:
            info = probe_shared_server(timeout=0.35, cleanup_stale=False)
            if info is not None:
                return info
            time.sleep(0.08)
    return None


__all__ = [
    "cleanup_stale_server_info",
    "ensure_shared_server",
    "probe_shared_server",
]
