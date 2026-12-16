"""Per-user OS-native background daemon manager (``tobi daemon``).

Supports:
  * **Windows**: Per-user Task Scheduler task (``TobiAppServer``) launching
    ``pythonw.exe -m tobi_cli serve --daemon`` (or packaged
    ``tobi-app-server.exe --daemon``) via ``schtasks.exe`` routed
    through :func:`tobi_harness.sandbox.subproc.run_sync` (``CREATE_NO_WINDOW``).
    Never invokes ``cmd.exe`` or ``powershell.exe`` (5.1).
  * **macOS**: Per-user ``launchd`` LaunchAgent (``hq.tobi.app-server.plist``).
  * **Linux**: Per-user ``systemd --user`` unit (``tobi-app-server.service``).
"""

from __future__ import annotations

import json
import plistlib
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .. import paths as _paths
from ..errors import INVALID_PARAMS, RpcError
from ..sandbox.subproc import run_sync

WINDOWS_TASK_NAME = "TobiAppServer"
MACOS_LABEL = "hq.tobi.app-server"
LINUX_UNIT_NAME = "tobi-app-server.service"


def _daemon_log_path() -> Path:
    fn = getattr(_paths, "daemon_log_path", None)
    if callable(fn):
        return fn()
    return _paths.run_dir() / "daemon.log"


def _scheduler_lock_path() -> Path:
    fn = getattr(_paths, "scheduler_lock_path", None)
    if callable(fn):
        return fn()
    return _paths.run_dir() / "scheduler.lock"


def resolve_daemon_command(python_executable: str | None = None) -> tuple[str, list[str]]:
    """Return ``(executable, arguments)`` for launching ``tobi-app-server`` cleanly."""
    raw_exe = str(python_executable or sys.executable)
    py = Path(raw_exe)
    basename = raw_exe.replace("\\", "/").rsplit("/", 1)[-1]
    stem = Path(basename).stem.lower()
    if (python_executable is None and getattr(sys, "frozen", False)) or stem in {
        "tobi",
        "tobi-app-server",
    }:
        if stem == "tobi-app-server":
            return str(py), ["--daemon"]
        sibling_name = (
            "tobi-app-server.exe"
            if (sys.platform == "win32" or basename.lower().endswith(".exe"))
            else "tobi-app-server"
        )
        sibling = py.with_name(sibling_name)
        if sibling.is_file():
            return str(sibling), ["--daemon"]
        return str(py), ["serve", "--daemon"]

    if sys.platform == "win32":
        pyw = py.with_name("pythonw.exe")
        exe = str(pyw if pyw.is_file() else py)
    else:
        exe = str(py)
    return exe, ["-m", "tobi_cli", "serve", "--daemon"]


def build_windows_task_xml(
    *,
    executable: str,
    arguments: list[str],
    auto_start: bool = True,
    working_directory: str | None = None,
) -> str:
    """Build a per-user Windows Task Scheduler 1.2 XML definition (zero shell wrappers)."""
    exe_esc = xml_escape(executable)
    args_esc = xml_escape(" ".join(arguments))
    wd_tag = (
        f"\n      <WorkingDirectory>{xml_escape(working_directory)}</WorkingDirectory>"
        if working_directory
        else ""
    )
    trigger_block = (
        """  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>"""
        if auto_start
        else """  <Triggers>
    <LogonTrigger>
      <Enabled>false</Enabled>
    </LogonTrigger>
  </Triggers>"""
    )
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Tobi per-user background app-server and automation scheduler</Description>
  </RegistrationInfo>
{trigger_block}
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>5</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{exe_esc}</Command>
      <Arguments>{args_esc}</Arguments>{wd_tag}
    </Exec>
  </Actions>
</Task>
"""


def build_macos_launchd_plist(
    *,
    executable: str,
    arguments: list[str],
    label: str = MACOS_LABEL,
    auto_start: bool = True,
    log_path: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> bytes:
    """Build a per-user macOS ``launchd`` LaunchAgent plist."""
    log_str = str(log_path or _daemon_log_path())
    payload: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": [executable, *arguments],
        "RunAtLoad": bool(auto_start),
        "KeepAlive": {"SuccessfulExit": False},
        "StandardOutPath": log_str,
        "StandardErrorPath": log_str,
    }
    if env:
        payload["EnvironmentVariables"] = dict(env)
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True)


def build_linux_systemd_unit(
    *,
    executable: str,
    arguments: list[str],
    log_path: str | Path | None = None,
    tobi_home_dir: str | Path | None = None,
) -> str:
    """Build a per-user Linux ``systemd --user`` unit file."""
    quoted_exe = f'"{executable}"' if any(ch.isspace() for ch in executable) else executable
    exec_start = " ".join([quoted_exe, *arguments])
    log_str = str(log_path or _daemon_log_path())
    env_line = f"\nEnvironment=TOBI_HOME={tobi_home_dir}" if tobi_home_dir else ""
    return f"""[Unit]
Description=Tobi per-user app-server and automation scheduler
After=network.target

[Service]
Type=simple
ExecStart={exec_start}
Restart=on-failure
RestartSec=5
StandardOutput=append:{log_str}
StandardError=append:{log_str}{env_line}

[Install]
WantedBy=default.target
"""


class DaemonManager:
    """Cross-platform per-user OS service manager for ``tobi serve --daemon``."""

    def __init__(
        self,
        *,
        platform: str | None = None,
        home_dir: Path | None = None,
        python_executable: str | None = None,
        runner: Any = None,
    ) -> None:
        self.platform = platform or sys.platform
        self._explicit_home = home_dir
        self._python_executable = python_executable
        self._runner = runner or run_sync

    @property
    def tobi_home(self) -> Path:
        """Resolved Tobi home directory used for daemon runtime metadata."""
        return self._explicit_home if self._explicit_home is not None else _paths.tobi_home()

    @property
    def log_path(self) -> Path:
        """Path to the background daemon log file."""
        if self._explicit_home is not None:
            return self._explicit_home / "run" / "daemon.log"
        return _daemon_log_path()

    @property
    def server_json_path(self) -> Path:
        """Path to the running app-server discovery ``server.json`` file."""
        if self._explicit_home is not None:
            return self._explicit_home / "run" / "server.json"
        return _paths.server_info_path()

    @property
    def service_name(self) -> str:
        """OS-native service identifier (Task Scheduler, launchd, or systemd user unit)."""
        if self.platform == "win32":
            return WINDOWS_TASK_NAME
        if self.platform == "darwin":
            return MACOS_LABEL
        return LINUX_UNIT_NAME

    def _service_file_path(self) -> Path:
        if self.platform == "win32":
            return self.tobi_home / "run" / f"{WINDOWS_TASK_NAME}.xml"
        if self.platform == "darwin":
            return Path.home() / "Library" / "LaunchAgents" / f"{MACOS_LABEL}.plist"
        return Path.home() / ".config" / "systemd" / "user" / LINUX_UNIT_NAME

    def _read_server_info(self) -> dict[str, Any] | None:
        p = self.server_json_path
        if not p.is_file():
            return None
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return raw if isinstance(raw, dict) else None

    def _probe_health(self, info: dict[str, Any] | None) -> bool:
        if not info:
            return False
        url = str(info.get("url") or "").rstrip("/")
        if not url:
            return False
        req = urllib.request.Request(f"{url}/health", method="GET")
        token = info.get("token")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:  # noqa: S310
                return 200 <= int(getattr(resp, "status", 200)) < 300
        except (OSError, urllib.error.URLError, ValueError):
            return False

    def _is_installed_os(self) -> bool:
        if self.platform == "win32":
            res = self._runner(["schtasks.exe", "/Query", "/TN", WINDOWS_TASK_NAME], timeout=10)
            return getattr(res, "returncode", 1) == 0
        if self.platform == "darwin":
            return self._service_file_path().is_file()
        return self._service_file_path().is_file()

    def status(self) -> dict[str, Any]:
        """Inspect daemon installation, live health, PID, and scheduler leadership."""
        info = self._read_server_info()
        running = self._probe_health(info)
        try:
            installed = self._is_installed_os()
        except OSError:
            installed = False
        lock_file = (
            self.tobi_home / "run" / "scheduler.lock"
            if self._explicit_home is not None
            else _scheduler_lock_path()
        )
        scheduler_leader = lock_file.exists() and running
        return {
            "installed": installed,
            "running": running,
            "pid": info.get("pid") if (info and running) else None,
            "platform": self.platform,
            "service_name": self.service_name,
            "server_url": info.get("url") if (info and running) else None,
            "auto_start": installed,
            "scheduler_leader": scheduler_leader,
            "log_path": str(self.log_path),
        }

    def install(self, *, auto_start: bool = True) -> dict[str, Any]:
        """Install the OS-native user daemon service definition and optionally start it."""
        exe, args = resolve_daemon_command(self._python_executable)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        svc_path = self._service_file_path()
        svc_path.parent.mkdir(parents=True, exist_ok=True)

        if self.platform == "win32":
            xml_text = build_windows_task_xml(executable=exe, arguments=args, auto_start=auto_start)
            svc_path.write_bytes(xml_text.encode("utf-16"))
            res = self._runner(
                ["schtasks.exe", "/Create", "/TN", WINDOWS_TASK_NAME, "/XML", str(svc_path), "/F"],
                timeout=30,
            )
            if getattr(res, "returncode", 1) != 0:
                raise RpcError(
                    INVALID_PARAMS,
                    f"schtasks /Create failed: {getattr(res, 'stderr', '')[:300]}",
                )
            if auto_start:
                self._runner(["schtasks.exe", "/Run", "/TN", WINDOWS_TASK_NAME], timeout=15)
        elif self.platform == "darwin":
            plist_bytes = build_macos_launchd_plist(
                executable=exe,
                arguments=args,
                auto_start=auto_start,
                log_path=self.log_path,
                env={"TOBI_HOME": str(self.tobi_home)} if self._explicit_home else None,
            )
            svc_path.write_bytes(plist_bytes)
            self._runner(["launchctl", "unload", str(svc_path)], timeout=15)
            res = self._runner(["launchctl", "load", "-w", str(svc_path)], timeout=15)
            if getattr(res, "returncode", 1) != 0:
                raise RpcError(
                    INVALID_PARAMS,
                    f"launchctl load failed: {getattr(res, 'stderr', '')[:300]}",
                )
        else:
            unit_text = build_linux_systemd_unit(
                executable=exe,
                arguments=args,
                log_path=self.log_path,
                tobi_home_dir=self.tobi_home if self._explicit_home else None,
            )
            svc_path.write_text(unit_text, encoding="utf-8")
            self._runner(["systemctl", "--user", "daemon-reload"], timeout=15)
            flag = "--now" if auto_start else ""
            cmd = ["systemctl", "--user", "enable", *([flag] if flag else []), LINUX_UNIT_NAME]
            res = self._runner(cmd, timeout=20)
            if getattr(res, "returncode", 1) != 0:
                raise RpcError(
                    INVALID_PARAMS,
                    f"systemctl --user enable failed: {getattr(res, 'stderr', '')[:300]}",
                )

        return {"installed": True, "auto_start": auto_start, **self.status()}

    def uninstall(self) -> dict[str, Any]:
        """Stop and remove the OS-native user daemon service definition."""
        svc_path = self._service_file_path()
        if self.platform == "win32":
            self._runner(["schtasks.exe", "/End", "/TN", WINDOWS_TASK_NAME], timeout=15)
            self._runner(["schtasks.exe", "/Delete", "/TN", WINDOWS_TASK_NAME, "/F"], timeout=15)
        elif self.platform == "darwin":
            if svc_path.exists():
                self._runner(["launchctl", "unload", "-w", str(svc_path)], timeout=15)
        else:
            self._runner(["systemctl", "--user", "disable", "--now", LINUX_UNIT_NAME], timeout=15)
            self._runner(["systemctl", "--user", "daemon-reload"], timeout=15)

        if svc_path.is_file():
            svc_path.unlink(missing_ok=True)
        return {"uninstalled": True, **self.status()}

    def start(self) -> dict[str, Any]:
        """Start the installed OS-native user daemon service."""
        if self.platform == "win32":
            res = self._runner(["schtasks.exe", "/Run", "/TN", WINDOWS_TASK_NAME], timeout=15)
        elif self.platform == "darwin":
            res = self._runner(["launchctl", "start", MACOS_LABEL], timeout=15)
        else:
            res = self._runner(["systemctl", "--user", "start", LINUX_UNIT_NAME], timeout=15)
        if getattr(res, "returncode", 1) != 0:
            raise RpcError(
                INVALID_PARAMS,
                f"Failed to start {self.service_name}: {getattr(res, 'stderr', '')[:300]}",
            )
        return {"started": True, **self.status()}

    def stop(self) -> dict[str, Any]:
        """Stop the running OS-native user daemon service."""
        if self.platform == "win32":
            res = self._runner(["schtasks.exe", "/End", "/TN", WINDOWS_TASK_NAME], timeout=15)
        elif self.platform == "darwin":
            res = self._runner(["launchctl", "stop", MACOS_LABEL], timeout=15)
        else:
            res = self._runner(["systemctl", "--user", "stop", LINUX_UNIT_NAME], timeout=15)
        if getattr(res, "returncode", 1) != 0:
            raise RpcError(
                INVALID_PARAMS,
                f"Failed to stop {self.service_name}: {getattr(res, 'stderr', '')[:300]}",
            )
        return {"stopped": True, **self.status()}

    def logs(self, *, lines: int = 100) -> dict[str, Any]:
        """Return the trailing ``lines`` of the daemon log file."""
        p = self.log_path
        if not p.is_file():
            return {"log_path": str(p), "lines": [], "text": ""}
        all_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = all_lines[-max(1, int(lines)) :]
        return {"log_path": str(p), "lines": tail, "text": "\n".join(tail)}


__all__ = [
    "DaemonManager",
    "LINUX_UNIT_NAME",
    "MACOS_LABEL",
    "WINDOWS_TASK_NAME",
    "build_linux_systemd_unit",
    "build_macos_launchd_plist",
    "build_windows_task_xml",
    "resolve_daemon_command",
]
