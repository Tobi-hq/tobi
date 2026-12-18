"""``SandboxLauncher`` honoring ``SandboxPolicy`` (read-only / workspace-write /
danger-full-access), native OS sandbox wrappers, host env scrubbing, Win32 Job
Objects, real-time incremental streaming output, and full process-tree cleanup.

Policy semantics (Codex-style, see ARCHITECTURE.md §6):
  * ``read-only``          — no writes; commands may still read the workspace.
  * ``workspace-write``    — writes confined to ``workspace_root`` (``.git`` RO).
  * ``danger-full-access`` — unrestricted host execution.
"""

from __future__ import annotations

import asyncio
import codecs
import inspect
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tobi_core.seams import SandboxLauncher as SandboxLauncherProto
from tobi_core.types import SandboxPolicy

from .os_sandbox import (
    OsSandboxStatus,
    WindowsJobObject,
    detect_os_sandbox,
    scrub_env,
    wrap_argv_for_sandbox,
)
from .process_tree import kill_process_tree
from .shell_resolver import ShellSpec, is_blacklisted, resolve_shell
from .subproc import spawn_async


@dataclass
class SandboxResult:
    """Structured outcome of a single :class:`SandboxLauncher` command execution."""

    argv: list[str]
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_s: float = 0.0
    policy: str = "workspace-write"
    blocked: bool = False
    sandbox_enforcement: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the execution result into the RPC/tool result dictionary."""
        return {
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "timed_out": self.timed_out,
            "duration_s": self.duration_s,
            "policy": self.policy,
            "blocked": self.blocked,
            "argv": self.argv,
            "sandbox_enforcement": dict(self.sandbox_enforcement),
        }


@dataclass
class SandboxLauncher(SandboxLauncherProto):
    """Cross-platform subprocess launcher enforcing sandbox policy and tree cleanup."""

    workspace_root: str
    policy: SandboxPolicy = "workspace-write"
    shell: ShellSpec | None = None
    user_shell_pref: str | None = None
    isolate_network: bool = False
    allow_sandbox_fallback: bool = True
    _procs: list[Any] = field(default_factory=list)
    _jobs: dict[int, WindowsJobObject] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.shell is None:
            self.shell = resolve_shell(user_pref=self.user_shell_pref)

    # -- honest enforcement status ----------------------------------------
    def sandbox_status(self) -> OsSandboxStatus:
        """Return an honest report of active OS sandbox confinement."""
        return detect_os_sandbox(
            policy=self.policy,
            isolate_network=self.isolate_network,
            workspace_root=self.workspace_root,
        )

    @property
    def os_enforced(self) -> bool:
        """Return True iff native OS filesystem confinement is active for this launcher."""
        return self.sandbox_status().enforced

    # -- policy checks -----------------------------------------------------
    def command_allowed(self, command: str) -> tuple[bool, str]:
        """Check whether ``command`` is permitted under the active sandbox policy."""
        from ..kernel.approval_rules import classify_command_risk

        if self.policy == "danger-full-access":
            assessment = classify_command_risk(
                command,
                policy=self.policy,
                workspace_root=self.workspace_root,
                os_enforced=False,
            )
            if assessment.blocked_in_sandbox or assessment.permission_override == "deny":
                return False, assessment.reason
            return True, ""
        assessment = classify_command_risk(
            command,
            policy=self.policy,
            workspace_root=self.workspace_root,
            os_enforced=self.os_enforced,
        )
        if assessment.blocked_in_sandbox or assessment.permission_override == "deny":
            return False, assessment.reason
        return True, ""

    # -- helpers -----------------------------------------------------------
    def _terminate_proc(self, proc: Any, job: WindowsJobObject | None) -> None:
        if job is not None:
            job.terminate(1)
        kill_process_tree(proc.pid)

    # -- run ---------------------------------------------------------------
    async def run(
        self,
        argv: list[str] | str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        command: str | None = None,
        env: dict[str, str] | None = None,
        on_chunk: Callable[[str, str], Any] | None = None,
    ) -> dict[str, Any]:
        """Run a command. ``argv`` may be a shell command string or an argv list.

        When ``on_chunk`` is provided, ``proc.stdout`` and ``proc.stderr`` are
        read incrementally and concurrently in real time, invoking
        ``on_chunk("stdout" | "stderr", text_chunk)`` as chunks arrive before
        the subprocess exits.
        """
        is_str_cmd = isinstance(argv, str)
        if is_str_cmd:
            command = command or argv
            real_argv: list[str] = []
        else:
            real_argv = list(argv)
            command = command or " ".join(real_argv)

        default_enforcement = self.sandbox_status().to_dict()

        if real_argv and is_blacklisted(real_argv[0]):
            return SandboxResult(
                argv=real_argv,
                exit_code=126,
                stderr="blacklisted shell",
                policy=self.policy,
                blocked=True,
                sandbox_enforcement=default_enforcement,
            ).to_dict()

        allowed, reason = self.command_allowed(command)
        if not allowed:
            return SandboxResult(
                argv=real_argv,
                exit_code=126,
                stderr=reason,
                policy=self.policy,
                blocked=True,
                sandbox_enforcement=default_enforcement,
            ).to_dict()

        if is_str_cmd or not real_argv:
            if command and self.shell is not None:
                real_argv = self.shell.wrap(command)
            else:
                return SandboxResult(
                    argv=[],
                    exit_code=2,
                    stderr="empty command" if not command else "no supported shell available",
                    policy=self.policy,
                    sandbox_enforcement=default_enforcement,
                ).to_dict()

        effective_cwd = cwd or self.workspace_root
        try:
            wrapped_argv, enforcement = wrap_argv_for_sandbox(
                real_argv,
                workspace_root=self.workspace_root,
                policy=self.policy,
                cwd=effective_cwd,
                isolate_network=self.isolate_network,
                allow_fallback=self.allow_sandbox_fallback,
            )
        except RuntimeError as exc:
            return SandboxResult(
                argv=real_argv,
                exit_code=126,
                stderr=str(exc),
                policy=self.policy,
                blocked=True,
                sandbox_enforcement=default_enforcement,
            ).to_dict()

        child_env = scrub_env(
            os.environ,
            extra_env=env,
            policy=self.policy,
            workspace_root=self.workspace_root,
        )
        existing_upper = {k.upper() for k in child_env}
        if "PYTHONUTF8" not in existing_upper:
            child_env["PYTHONUTF8"] = "1"
        if "PYTHONIOENCODING" not in existing_upper:
            child_env["PYTHONIOENCODING"] = "utf-8"

        start = time.monotonic()
        proc = await spawn_async(
            wrapped_argv,
            cwd=effective_cwd,
            env=child_env,
        )
        job: WindowsJobObject | None = None
        if sys.platform == "win32":
            job = WindowsJobObject()
            if job.active:
                job.assign_pid(proc.pid)
                self._jobs[proc.pid] = job
            else:
                job.close()
                job = None

        self._procs.append(proc)
        timed_out = False
        stdout_text = ""
        stderr_text = ""

        try:
            if on_chunk is not None:
                stdout_parts: list[str] = []
                stderr_parts: list[str] = []

                async def _read_stream(
                    stream: asyncio.StreamReader | None,
                    stream_name: str,
                    sink: list[str],
                ) -> None:
                    if stream is None:
                        return
                    decoder = codecs.getincrementaldecoder("utf-8")("replace")
                    while True:
                        raw = await stream.read(4096)
                        if not raw:
                            tail = decoder.decode(b"", final=True)
                            if tail:
                                sink.append(tail)
                                cb_res = on_chunk(stream_name, tail)
                                if inspect.isawaitable(cb_res):
                                    await cb_res
                            break
                        text = decoder.decode(raw, final=False)
                        if text:
                            sink.append(text)
                            cb_res = on_chunk(stream_name, text)
                            if inspect.isawaitable(cb_res):
                                await cb_res

                async def _stream_all() -> None:
                    await asyncio.gather(
                        _read_stream(proc.stdout, "stdout", stdout_parts),
                        _read_stream(proc.stderr, "stderr", stderr_parts),
                        proc.wait(),
                    )

                try:
                    await asyncio.wait_for(_stream_all(), timeout=timeout)
                except TimeoutError:
                    timed_out = True
                    self._terminate_proc(proc, job)
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except Exception:  # noqa: BLE001
                        pass
                except BaseException:
                    self._terminate_proc(proc, job)
                    raise
                stdout_text = "".join(stdout_parts)
                stderr_text = "".join(stderr_parts)
            else:
                try:
                    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                except TimeoutError:
                    timed_out = True
                    self._terminate_proc(proc, job)
                    try:
                        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=2.0)
                    except Exception:  # noqa: BLE001
                        out_b, err_b = b"", b""
                except BaseException:
                    self._terminate_proc(proc, job)
                    raise
                stdout_text = (out_b or b"").decode("utf-8", errors="replace")
                stderr_text = (err_b or b"").decode("utf-8", errors="replace")
        finally:
            if proc in self._procs:
                self._procs.remove(proc)
            if job is not None:
                self._jobs.pop(proc.pid, None)
                job.close()

        duration = time.monotonic() - start
        return SandboxResult(
            argv=wrapped_argv,
            exit_code=proc.returncode if proc.returncode is not None else -1,
            stdout=stdout_text,
            stderr=stderr_text,
            timed_out=timed_out,
            duration_s=duration,
            policy=self.policy,
            sandbox_enforcement=enforcement.to_dict(),
        ).to_dict()

    async def cleanup(self) -> None:
        """Terminate all tracked child processes and close active Win32 Job Objects."""
        for pid, job in list(self._jobs.items()):
            job.terminate(1)
            job.close()
            self._jobs.pop(pid, None)
        for proc in list(self._procs):
            kill_process_tree(proc.pid)
        self._procs.clear()


__all__ = ["SandboxLauncher", "SandboxResult"]
