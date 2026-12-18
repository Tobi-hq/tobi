"""Interactive cross-platform PTY terminal sessions (Windows ConPTY & POSIX PTY).

Strictly honors AGENTS.md §6:
  * Blacklists ``powershell.exe`` (Windows PowerShell 5.1) and ``cmd.exe``.
  * Cleans up the full process tree on close via ``kill_process_tree``.
  * Zero third-party dependencies (stdlib ``ctypes`` ConPTY on Windows;
    stdlib ``pty`` / ``termios`` / ``fcntl`` on POSIX).
"""

from __future__ import annotations

import asyncio
import codecs
import os
import shutil
import subprocess
import sys
import threading
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .process_tree import kill_process_tree
from .shell_resolver import (
    _find_git_bash,
    _find_pwsh,
    _find_wsl,
    is_blacklisted,
)

_PWSH_STANDARD_PATHS = (
    r"C:\Program Files\PowerShell\7\pwsh.exe",
    r"C:\Program Files\PowerShell\7-preview\pwsh.exe",
)

_MAX_SCROLLBACK_CHUNKS = 512
_MAX_SCROLLBACK_BYTES = 65536


@dataclass
class InteractiveShellSpec:
    """Resolved interactive PTY shell metadata and launch argv."""

    kind: str  # "pwsh" | "git-bash" | "wsl" | "posix"
    label: str
    executable: str
    argv: list[str]


def _find_interactive_pwsh() -> str | None:
    found = _find_pwsh()
    if found:
        return found
    for cand in _PWSH_STANDARD_PATHS:
        if Path(cand).exists() and not is_blacklisted(cand):
            return cand
    return None


def list_interactive_shells(*, platform: str | None = None) -> list[dict[str, str]]:
    """Return available interactive shells in display priority order."""
    plat = platform or sys.platform
    out: list[dict[str, str]] = []
    if plat != "win32":
        seen: set[str] = set()
        env_sh = os.environ.get("SHELL")
        candidates = [
            c
            for c in (
                env_sh,
                shutil.which("zsh"),
                shutil.which("bash"),
                shutil.which("sh"),
                "/bin/sh",
            )
            if c
        ]
        for exe in candidates:
            if is_blacklisted(exe) or exe in seen or not Path(exe).exists():
                continue
            seen.add(exe)
            out.append({"kind": "posix", "label": Path(exe).name, "executable": exe})
        return out

    pwsh = _find_interactive_pwsh()
    if pwsh:
        out.append({"kind": "pwsh", "label": "PowerShell 7", "executable": pwsh})
    gb = _find_git_bash()
    if gb:
        out.append({"kind": "git-bash", "label": "Git Bash", "executable": gb})
    wsl = _find_wsl()
    if wsl:
        out.append({"kind": "wsl", "label": "WSL", "executable": wsl})
    return out


def resolve_interactive_shell(
    *,
    requested: str | None = None,
    user_pref: str | None = None,
    custom_path: str | None = None,
    platform: str | None = None,
) -> InteractiveShellSpec | None:
    """Resolve an interactive shell executable and launch argv."""
    plat = platform or sys.platform

    def _from_token(tok: str) -> InteractiveShellSpec | None:
        raw = tok.strip()
        if not raw or raw.lower() in {"auto", "system", "default"}:
            return None
        low = raw.lower()
        if plat == "win32":
            if low in {"pwsh", "powershell 7", "powershell7"}:
                exe = _find_interactive_pwsh()
                return InteractiveShellSpec("pwsh", "PowerShell 7", exe, [exe]) if exe else None
            if low in {"git-bash", "git bash", "gitbash", "bash"}:
                exe = _find_git_bash()
                return (
                    InteractiveShellSpec("git-bash", "Git Bash", exe, [exe, "--login", "-i"])
                    if exe
                    else None
                )
            if low in {"wsl", "wsl2"}:
                exe = _find_wsl()
                return InteractiveShellSpec("wsl", "WSL", exe, [exe]) if exe else None
            if low == "custom" and custom_path:
                raw = custom_path.strip()

        if is_blacklisted(raw):
            raise ValueError(f"Shell {raw!r} is blacklisted (use PowerShell 7 or Git Bash instead)")
        exe_path = raw if Path(raw).exists() else shutil.which(raw)
        if not exe_path or is_blacklisted(exe_path):
            return None
        name_low = Path(exe_path).name.lower()
        if plat == "win32":
            if "bash" in name_low:
                return InteractiveShellSpec(
                    "git-bash", "Git Bash", exe_path, [exe_path, "--login", "-i"]
                )
            if "wsl" in name_low:
                return InteractiveShellSpec("wsl", "WSL", exe_path, [exe_path])
            return InteractiveShellSpec("pwsh", Path(exe_path).stem, exe_path, [exe_path])
        return InteractiveShellSpec("posix", Path(exe_path).name, exe_path, [exe_path, "-i"])

    if requested:
        spec = _from_token(requested)
        if spec is not None:
            return spec

    if user_pref:
        try:
            spec = _from_token(user_pref)
            if spec is not None:
                return spec
        except ValueError:
            pass

    if plat != "win32":
        sh = os.environ.get("SHELL") or shutil.which("bash") or shutil.which("sh") or "/bin/sh"
        if sh and not is_blacklisted(sh):
            return InteractiveShellSpec("posix", Path(sh).name, sh, [sh, "-i"])
        return None

    pwsh = _find_interactive_pwsh()
    if pwsh:
        return InteractiveShellSpec("pwsh", "PowerShell 7", pwsh, [pwsh])
    gb = _find_git_bash()
    if gb:
        return InteractiveShellSpec("git-bash", "Git Bash", gb, [gb, "--login", "-i"])
    wsl = _find_wsl()
    if wsl:
        return InteractiveShellSpec("wsl", "WSL", wsl, [wsl])
    return None


def _build_pty_env(shell_kind: str, *, workspace_root: str | None = None) -> dict[str, str]:
    from .os_sandbox import scrub_env

    overrides = {
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    if shell_kind == "git-bash":
        overrides["CHERE_INVOKING"] = "1"
    scrubbed = scrub_env(
        os.environ,
        extra_env=overrides,
        policy="workspace-write",
        workspace_root=workspace_root,
    )
    if sys.platform != "win32":
        return scrubbed
    env: dict[str, str] = {}
    upper_seen: set[str] = set()
    for k, v in scrubbed.items():
        up = k.upper()
        if up in upper_seen:
            continue
        upper_seen.add(up)
        env[k] = v
    return env


def _clamp_size(cols: int, rows: int) -> tuple[int, int]:
    return max(2, min(500, int(cols))), max(2, min(500, int(rows)))


def _win32_build_cmdline(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv)


class _BasePtySession:
    def __init__(
        self,
        *,
        terminal_id: str,
        spec: InteractiveShellSpec,
        cwd: str,
        cols: int,
        rows: int,
        on_output: Callable[[str, str], None],
        on_exit: Callable[[str, int], None],
    ) -> None:
        self.terminal_id = terminal_id
        self.spec = spec
        self.cwd = cwd
        self.cols, self.rows = _clamp_size(cols, rows)
        self._on_output = on_output
        self._on_exit = on_exit
        self._write_lock = threading.Lock()
        self._scrollback: deque[str] = deque()
        self._scrollback_len = 0
        self._closed = False
        self._exited = False
        self._exit_code: int | None = None
        self.pid: int = 0

    def _record_output(self, chunk: str) -> None:
        if not chunk:
            return
        self._scrollback.append(chunk)
        self._scrollback_len += len(chunk)
        while (
            self._scrollback_len > _MAX_SCROLLBACK_BYTES
            or len(self._scrollback) > _MAX_SCROLLBACK_CHUNKS
        ):
            removed = self._scrollback.popleft()
            self._scrollback_len -= len(removed)
        self._on_output(self.terminal_id, chunk)

    def _notify_exit(self, code: int) -> None:
        if self._exited:
            return
        self._exited = True
        self._exit_code = code
        self._on_exit(self.terminal_id, code)

    def info(self) -> dict[str, Any]:
        return {
            "terminal_id": self.terminal_id,
            "shell": self.spec.executable,
            "shell_kind": self.spec.kind,
            "shell_label": self.spec.label,
            "cwd": self.cwd,
            "pid": self.pid,
            "cols": self.cols,
            "rows": self.rows,
            "exited": self._exited,
            "exit_code": self._exit_code,
        }

    def write(self, data: str) -> None:
        raise NotImplementedError

    def resize(self, cols: int, rows: int) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
    _STARTF_USESTDHANDLES = 0x00000100
    _EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    _CREATE_UNICODE_ENVIRONMENT = 0x00000400
    _INFINITE = 0xFFFFFFFF
    _ERROR_INSUFFICIENT_BUFFER = 122

    class _COORD(ctypes.Structure):
        _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class _STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [
            ("StartupInfo", _STARTUPINFOW),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    _kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.CreatePipe.restype = wintypes.BOOL

    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL

    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _kernel32.WriteFile.restype = wintypes.BOOL

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD

    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL

    _kernel32.CreatePseudoConsole.argtypes = [
        _COORD,
        wintypes.HANDLE,
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _kernel32.CreatePseudoConsole.restype = ctypes.c_long

    _kernel32.ResizePseudoConsole.argtypes = [wintypes.HANDLE, _COORD]
    _kernel32.ResizePseudoConsole.restype = ctypes.c_long

    _kernel32.ClosePseudoConsole.argtypes = [wintypes.HANDLE]
    _kernel32.ClosePseudoConsole.restype = None

    _kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL

    _kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL

    _kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    _kernel32.DeleteProcThreadAttributeList.restype = None

    _kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(_STARTUPINFOEXW),
        ctypes.POINTER(_PROCESS_INFORMATION),
    ]
    _kernel32.CreateProcessW.restype = wintypes.BOOL

    class _WinConPtySession(_BasePtySession):
        def __init__(
            self,
            *,
            terminal_id: str,
            spec: InteractiveShellSpec,
            cwd: str,
            cols: int,
            rows: int,
            on_output: Callable[[str, str], None],
            on_exit: Callable[[str, int], None],
        ) -> None:
            super().__init__(
                terminal_id=terminal_id,
                spec=spec,
                cwd=cwd,
                cols=cols,
                rows=rows,
                on_output=on_output,
                on_exit=on_exit,
            )
            self._hpc = wintypes.HANDLE()
            self._in_w = wintypes.HANDLE()
            self._out_r = wintypes.HANDLE()
            self._h_process = wintypes.HANDLE()
            self._attr_buf: Any = None
            self._spawn()

        def _spawn(self) -> None:
            pty_in_r = wintypes.HANDLE()
            pty_out_w = wintypes.HANDLE()
            if not _kernel32.CreatePipe(ctypes.byref(pty_in_r), ctypes.byref(self._in_w), None, 0):
                raise OSError(ctypes.get_last_error(), "CreatePipe (stdin) failed")
            if not _kernel32.CreatePipe(
                ctypes.byref(self._out_r), ctypes.byref(pty_out_w), None, 0
            ):
                err = ctypes.get_last_error()
                _kernel32.CloseHandle(pty_in_r)
                _kernel32.CloseHandle(self._in_w)
                raise OSError(err, "CreatePipe (stdout) failed")

            hr = _kernel32.CreatePseudoConsole(
                _COORD(self.cols, self.rows),
                pty_in_r,
                pty_out_w,
                0,
                ctypes.byref(self._hpc),
            )
            if hr != 0:
                _kernel32.CloseHandle(pty_in_r)
                _kernel32.CloseHandle(pty_out_w)
                _kernel32.CloseHandle(self._in_w)
                _kernel32.CloseHandle(self._out_r)
                raise OSError(hr, f"CreatePseudoConsole failed: HRESULT 0x{hr & 0xFFFFFFFF:08X}")

            attr_size = ctypes.c_size_t(0)
            _kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
            last_err = ctypes.get_last_error()
            if attr_size.value == 0 and last_err != _ERROR_INSUFFICIENT_BUFFER:
                self._cleanup_handles(pty_in_r, pty_out_w)
                raise OSError(last_err, "InitializeProcThreadAttributeList size query failed")

            self._attr_buf = ctypes.create_string_buffer(attr_size.value)
            attr_list_ptr = ctypes.cast(self._attr_buf, ctypes.c_void_p)
            if not _kernel32.InitializeProcThreadAttributeList(
                attr_list_ptr, 1, 0, ctypes.byref(attr_size)
            ):
                err = ctypes.get_last_error()
                self._cleanup_handles(pty_in_r, pty_out_w)
                raise OSError(err, "InitializeProcThreadAttributeList failed")

            attr_initialized = True
            try:
                if not _kernel32.UpdateProcThreadAttribute(
                    attr_list_ptr,
                    0,
                    _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
                    ctypes.c_void_p(self._hpc.value),
                    ctypes.sizeof(ctypes.c_void_p),
                    None,
                    None,
                ):
                    raise OSError(ctypes.get_last_error(), "UpdateProcThreadAttribute failed")

                si = _STARTUPINFOEXW()
                si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
                si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
                si.lpAttributeList = attr_list_ptr
                pi = _PROCESS_INFORMATION()

                env_map = _build_pty_env(self.spec.kind, workspace_root=self.cwd)
                env_block = "\0".join(f"{k}={v}" for k, v in env_map.items()) + "\0\0"
                env_buf = ctypes.create_string_buffer(env_block.encode("utf-16-le"))
                cmd_buf = ctypes.create_unicode_buffer(_win32_build_cmdline(self.spec.argv))

                ok = _kernel32.CreateProcessW(
                    None,
                    cmd_buf,
                    None,
                    None,
                    False,
                    _EXTENDED_STARTUPINFO_PRESENT | _CREATE_UNICODE_ENVIRONMENT,
                    ctypes.cast(env_buf, ctypes.c_void_p),
                    self.cwd,
                    ctypes.byref(si),
                    ctypes.byref(pi),
                )
                if not ok:
                    raise OSError(
                        ctypes.get_last_error(), f"CreateProcessW failed for {self.spec.executable}"
                    )

                self._h_process = pi.hProcess
                self.pid = int(pi.dwProcessId)
                _kernel32.CloseHandle(pi.hThread)
            except Exception:
                if attr_initialized:
                    _kernel32.DeleteProcThreadAttributeList(attr_list_ptr)
                self._cleanup_handles(pty_in_r, pty_out_w)
                raise
            finally:
                if attr_initialized:
                    _kernel32.DeleteProcThreadAttributeList(attr_list_ptr)
                self._attr_buf = None
                _kernel32.CloseHandle(pty_in_r)
                _kernel32.CloseHandle(pty_out_w)

            threading.Thread(
                target=self._read_loop, name=f"pty-read-{self.terminal_id}", daemon=True
            ).start()
            threading.Thread(
                target=self._wait_loop, name=f"pty-wait-{self.terminal_id}", daemon=True
            ).start()

        def _cleanup_handles(self, pty_in_r: wintypes.HANDLE, pty_out_w: wintypes.HANDLE) -> None:
            if self._hpc:
                _kernel32.ClosePseudoConsole(self._hpc)
                self._hpc = wintypes.HANDLE()
            for h in (pty_in_r, pty_out_w, self._in_w, self._out_r):
                if h:
                    _kernel32.CloseHandle(h)
            self._in_w = wintypes.HANDLE()
            self._out_r = wintypes.HANDLE()

        def _read_loop(self) -> None:
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            buf = ctypes.create_string_buffer(4096)
            read_bytes = wintypes.DWORD(0)
            while not self._closed:
                ok = _kernel32.ReadFile(self._out_r, buf, 4096, ctypes.byref(read_bytes), None)
                if not ok or read_bytes.value == 0:
                    break
                raw = buf.raw[: read_bytes.value]
                text = decoder.decode(raw, final=False)
                if text:
                    self._record_output(text)
            tail = decoder.decode(b"", final=True)
            if tail:
                self._record_output(tail)

        def _wait_loop(self) -> None:
            code = wintypes.DWORD(0)
            if self._h_process:
                _kernel32.WaitForSingleObject(self._h_process, _INFINITE)
                _kernel32.GetExitCodeProcess(self._h_process, ctypes.byref(code))
                _kernel32.CloseHandle(self._h_process)
                self._h_process = wintypes.HANDLE()
            self._notify_exit(int(code.value))

        def write(self, data: str) -> None:
            if self._closed or self._exited or not self._in_w:
                return
            raw = data.encode("utf-8", errors="replace")
            if not raw:
                return
            with self._write_lock:
                if self._closed or not self._in_w:
                    return
                total = len(raw)
                offset = 0
                written = wintypes.DWORD(0)
                while offset < total:
                    chunk = raw[offset:]
                    buf = ctypes.create_string_buffer(chunk, len(chunk))
                    if not _kernel32.WriteFile(
                        self._in_w, buf, len(chunk), ctypes.byref(written), None
                    ):
                        break
                    if written.value == 0:
                        break
                    offset += int(written.value)

        def resize(self, cols: int, rows: int) -> None:
            c, r = _clamp_size(cols, rows)
            self.cols, self.rows = c, r
            if self._closed or not self._hpc:
                return
            _kernel32.ResizePseudoConsole(self._hpc, _COORD(c, r))

        def close(self) -> None:
            if self._closed:
                return
            self._closed = True
            if self._hpc:
                _kernel32.ClosePseudoConsole(self._hpc)
                self._hpc = wintypes.HANDLE()
            if self.pid > 0:
                kill_process_tree(self.pid)
            if self._in_w:
                _kernel32.CloseHandle(self._in_w)
                self._in_w = wintypes.HANDLE()
            if self._out_r:
                _kernel32.CloseHandle(self._out_r)
                self._out_r = wintypes.HANDLE()


class _PosixPtySession(_BasePtySession):
    def __init__(
        self,
        *,
        terminal_id: str,
        spec: InteractiveShellSpec,
        cwd: str,
        cols: int,
        rows: int,
        on_output: Callable[[str, str], None],
        on_exit: Callable[[str, int], None],
    ) -> None:
        super().__init__(
            terminal_id=terminal_id,
            spec=spec,
            cwd=cwd,
            cols=cols,
            rows=rows,
            on_output=on_output,
            on_exit=on_exit,
        )
        import fcntl
        import pty
        import struct
        import termios

        master_fd, slave_fd = pty.openpty()
        winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, winsize)
        try:
            self._proc = subprocess.Popen(
                spec.argv,
                cwd=cwd,
                env=_build_pty_env(spec.kind, workspace_root=cwd),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                start_new_session=True,
                close_fds=True,
            )
        except Exception:
            os.close(master_fd)
            os.close(slave_fd)
            raise
        os.close(slave_fd)
        self._master_fd: int | None = master_fd
        self.pid = int(self._proc.pid)
        threading.Thread(
            target=self._read_loop, name=f"pty-read-{self.terminal_id}", daemon=True
        ).start()
        threading.Thread(
            target=self._wait_loop, name=f"pty-wait-{self.terminal_id}", daemon=True
        ).start()

    def _read_loop(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while not self._closed and self._master_fd is not None:
            try:
                chunk = os.read(self._master_fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            text = decoder.decode(chunk, final=False)
            if text:
                self._record_output(text)
        tail = decoder.decode(b"", final=True)
        if tail:
            self._record_output(tail)

    def _wait_loop(self) -> None:
        code = self._proc.wait()
        self._notify_exit(int(code))

    def write(self, data: str) -> None:
        if self._closed or self._exited or self._master_fd is None:
            return
        raw = data.encode("utf-8", errors="replace")
        if not raw:
            return
        with self._write_lock:
            if self._closed or self._master_fd is None:
                return
            try:
                os.write(self._master_fd, raw)
            except OSError:
                pass

    def resize(self, cols: int, rows: int) -> None:
        c, r = _clamp_size(cols, rows)
        self.cols, self.rows = c, r
        if self._closed or self._master_fd is None:
            return
        import fcntl
        import struct
        import termios

        try:
            winsize = struct.pack("HHHH", r, c, 0, 0)
            fcntl.ioctl(self._master_fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.pid > 0:
            kill_process_tree(self.pid)
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None


class TerminalManager:
    """Thread-safe registry of live interactive PTY sessions."""

    def __init__(
        self,
        *,
        on_output: Callable[[str, str], Any],
        on_exit: Callable[[str, int], Any],
    ) -> None:
        self._on_output = on_output
        self._on_exit = on_exit
        self._sessions: dict[str, _BasePtySession] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def _bind_loop(self) -> asyncio.AbstractEventLoop | None:
        if self._loop is not None and not self._loop.is_closed():
            return self._loop
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        return self._loop

    def _dispatch_output(self, terminal_id: str, chunk: str) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._on_output, terminal_id, chunk)
                return
            except RuntimeError:
                pass
        self._on_output(terminal_id, chunk)

    def _dispatch_exit(self, terminal_id: str, exit_code: int) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._on_exit, terminal_id, exit_code)
                return
            except RuntimeError:
                pass
        self._on_exit(terminal_id, exit_code)

    def create(
        self,
        *,
        cwd: str,
        cols: int = 80,
        rows: int = 24,
        requested_shell: str | None = None,
        user_pref: str | None = None,
        custom_path: str | None = None,
    ) -> dict[str, Any]:
        """Spawn a new interactive PTY session (ConPTY on Windows, ``pty`` on POSIX)."""
        self._bind_loop()
        spec = resolve_interactive_shell(
            requested=requested_shell,
            user_pref=user_pref,
            custom_path=custom_path,
        )
        if spec is None:
            raise RuntimeError(
                "No supported interactive shell found (pwsh >= 7.3, Git Bash, WSL, or POSIX sh)"
            )

        resolved_cwd = cwd
        if not resolved_cwd or not Path(resolved_cwd).is_dir():
            resolved_cwd = str(Path.home())

        tid = f"term_{uuid.uuid4().hex[:12]}"
        if sys.platform == "win32":
            session: _BasePtySession = _WinConPtySession(
                terminal_id=tid,
                spec=spec,
                cwd=resolved_cwd,
                cols=cols,
                rows=rows,
                on_output=self._dispatch_output,
                on_exit=self._dispatch_exit,
            )
        else:
            session = _PosixPtySession(
                terminal_id=tid,
                spec=spec,
                cwd=resolved_cwd,
                cols=cols,
                rows=rows,
                on_output=self._dispatch_output,
                on_exit=self._dispatch_exit,
            )
        with self._lock:
            self._sessions[tid] = session
        return session.info()

    def write(self, terminal_id: str, data: str) -> None:
        """Write UTF-8 input ``data`` into the interactive PTY session ``terminal_id``."""
        with self._lock:
            sess = self._sessions.get(terminal_id)
        if sess is None:
            raise KeyError(f"Unknown terminal_id: {terminal_id}")
        sess.write(data)

    def resize(self, terminal_id: str, cols: int, rows: int) -> None:
        """Resize the active PTY viewport to ``cols`` × ``rows``."""
        with self._lock:
            sess = self._sessions.get(terminal_id)
        if sess is None:
            raise KeyError(f"Unknown terminal_id: {terminal_id}")
        sess.resize(cols, rows)

    def close(self, terminal_id: str) -> None:
        """Terminate and remove the interactive PTY session ``terminal_id``."""
        with self._lock:
            sess = self._sessions.pop(terminal_id, None)
        if sess is not None:
            sess.close()

    def list_sessions(self) -> list[dict[str, Any]]:
        """Return metadata snapshots for all currently open PTY sessions."""
        with self._lock:
            return [s.info() for s in self._sessions.values()]

    def close_all(self) -> None:
        """Terminate and clear every managed PTY session."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for sess in sessions:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass


__all__ = [
    "InteractiveShellSpec",
    "TerminalManager",
    "list_interactive_shells",
    "resolve_interactive_shell",
]
