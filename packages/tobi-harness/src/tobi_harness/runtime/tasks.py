"""Background shell task manager for single-agent async execution.

Lets the coding agent start long-running commands (builds, test suites, dev
servers) in the background or auto-detach after a ``wait_ms`` timeout, inspect
tailed logs, send stdin input, wait for completion, or terminate the full
process tree cleanly via ``tobi_harness.sandbox.process_tree``.

Respects ``AGENTS.md`` invariants:
  * All subprocesses spawn via ``tobi_harness.sandbox.subproc.spawn_async``
    (``CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`` on Windows,
    ``start_new_session=True`` on POSIX; blacklisted shells rejected).
  * Sandbox policy (``read-only`` / ``workspace-write`` /
    ``danger-full-access``) and ``command_allowed`` checks run before spawn.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..sandbox.os_sandbox import WindowsJobObject, scrub_env, wrap_argv_for_sandbox
from ..sandbox.process_tree import kill_process_tree
from ..sandbox.shell_resolver import is_blacklisted
from ..sandbox.subproc import spawn_async

MAX_LOG_LINES = 2000
MAX_LOG_BYTES = 512 * 1024


def _task_uid() -> str:
    return f"tsk_{uuid.uuid4().hex[:12]}"


@dataclass
class BackgroundTask:
    """In-memory handle + ring buffer for one background shell task."""

    task_id: str
    thread_id: str
    command: str
    cwd: str
    policy: str
    label: str | None = None
    is_daemon: bool = False
    status: str = "running"  # running | completed | failed | killed
    pid: int | None = None
    exit_code: int | None = None
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    started_mono: float = field(default_factory=time.monotonic)
    ended_at: float | None = None
    ended_mono: float | None = None
    process: asyncio.subprocess.Process | None = None
    lines: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    total_lines: int = 0
    _total_bytes: int = 0
    _reader_tasks: list[asyncio.Task[Any]] = field(default_factory=list)
    _wait_task: asyncio.Task[Any] | None = None
    _job: WindowsJobObject | None = None
    _sandbox: Any = None
    _exec_id: str | None = None
    _streamed_any: bool = False
    done_event: asyncio.Event = field(default_factory=asyncio.Event)

    def duration_s(self) -> float:
        end = self.ended_mono if self.ended_mono is not None else time.monotonic()
        return round(max(0.0, end - self.started_mono), 3)

    def append_line(self, stream_name: str, text: str) -> None:
        clean = text.rstrip("\r\n")
        self.lines.append((stream_name, clean))
        self.total_lines += 1
        self._total_bytes += len(clean.encode("utf-8", errors="replace"))
        while self._total_bytes > MAX_LOG_BYTES and len(self.lines) > 1:
            _, dropped = self.lines.popleft()
            self._total_bytes -= len(dropped.encode("utf-8", errors="replace"))

    def format_logs(self, *, tail_lines: int = 100, offset: int | None = None) -> dict[str, Any]:
        all_items = list(self.lines)
        start_idx = max(0, self.total_lines - len(all_items))
        if offset is not None and offset >= start_idx:
            rel = offset - start_idx
            sliced = all_items[rel:]
        else:
            count = max(1, int(tail_lines))
            sliced = all_items[-count:]
        formatted = [
            f"[{stream}] {line}" if stream == "stderr" else line for stream, line in sliced
        ]
        return {
            "task_id": self.task_id,
            "status": self.status,
            "exit_code": self.exit_code,
            "total_lines": self.total_lines,
            "returned_lines": len(sliced),
            "next_offset": self.total_lines,
            "output": "\n".join(formatted),
        }

    def to_dict(self) -> dict[str, Any]:
        tail_preview = [line for _, line in list(self.lines)[-3:]]
        return {
            "task_id": self.task_id,
            "thread_id": self.thread_id,
            "command": self.command,
            "label": self.label or self.command[:48],
            "cwd": self.cwd,
            "policy": self.policy,
            "is_daemon": self.is_daemon,
            "status": self.status,
            "pid": self.pid,
            "exit_code": self.exit_code,
            "error": self.error,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_s": self.duration_s(),
            "total_lines": self.total_lines,
            "tail_preview": "\n".join(tail_preview),
        }


class BackgroundTaskManager:
    """Manages per-thread background shell processes & real-time log streaming."""

    def __init__(
        self,
        *,
        on_update: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> None:
        self._tasks: dict[str, BackgroundTask] = {}
        self._on_update = on_update

    def _notify(self, task: BackgroundTask) -> None:
        if self._on_update is None:
            return
        try:
            res = self._on_update(task.thread_id, task.to_dict())
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        except Exception:  # noqa: BLE001
            pass

    async def start(
        self,
        thread_id: str,
        command: str,
        *,
        sandbox: Any,
        cwd: str | None = None,
        is_daemon: bool = False,
        wait_ms: int | None = None,
        label: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Start a command inside ``sandbox`` in the background (or wait up to ``wait_ms``)."""
        cmd = str(command or "").strip()
        if not cmd:
            return {"ok": False, "blocked": True, "exit_code": 2, "error": "empty command"}

        # Route container / remote / proxied sandboxes natively through
        # `sandbox.exec(..., stream=True, exec_id=...)` so background tasks run
        # inside the isolated sandbox instead of escaping onto the host.
        sandbox_kind = getattr(sandbox, "kind", None)
        sandbox_fs_mode = getattr(sandbox, "fs_mode", None)
        sandbox_backend_id = str(getattr(sandbox, "backend_id", "") or "")
        is_isolated_sandbox = (
            sandbox_fs_mode == "proxied"
            or sandbox_kind in ("local_container", "remote_cloud", "remote_container", "cloud_vm")
            or (sandbox_backend_id and sandbox_backend_id != "local-os")
        )
        if is_isolated_sandbox:
            if not callable(getattr(sandbox, "exec", None)):
                backend_label = sandbox_backend_id or str(
                    sandbox_kind or sandbox_fs_mode or "isolated"
                )
                return {
                    "ok": False,
                    "blocked": True,
                    "exit_code": 126,
                    "error": (
                        f"background shell tasks are not supported under sandbox backend "
                        f"{backend_label!r} (no sandbox.exec implementation)"
                    ),
                }
            if hasattr(sandbox, "command_allowed"):
                allowed, reason = sandbox.command_allowed(cmd)
                if not allowed:
                    return {"ok": False, "blocked": True, "exit_code": 126, "error": reason}
            return await self._start_sandbox_task(
                thread_id,
                cmd,
                sandbox=sandbox,
                cwd=cwd,
                is_daemon=is_daemon,
                wait_ms=wait_ms,
                label=label,
                env=env,
            )

        # Check sandbox policy on both SandboxLauncher and SandboxSession.
        if hasattr(sandbox, "command_allowed"):
            allowed, reason = sandbox.command_allowed(cmd)
            if not allowed:
                return {"ok": False, "blocked": True, "exit_code": 126, "error": reason}

        work_dir = cwd or getattr(sandbox, "workspace_root", None) or os.getcwd()
        workspace_root = str(getattr(sandbox, "workspace_root", None) or work_dir)
        launcher_obj = getattr(sandbox, "_launcher", sandbox)
        shell = getattr(launcher_obj, "shell", None)
        if shell is not None and hasattr(shell, "wrap"):
            argv = shell.wrap(cmd)
        else:
            from ..sandbox.shell_resolver import resolve_shell

            resolved = resolve_shell()
            argv = resolved.wrap(cmd)

        if argv and is_blacklisted(argv[0]):
            return {
                "ok": False,
                "blocked": True,
                "exit_code": 126,
                "error": f"blacklisted shell: {argv[0]}",
            }

        policy = getattr(sandbox, "policy", "workspace-write")
        isolate_network = bool(getattr(launcher_obj, "isolate_network", False))
        allow_fallback = bool(getattr(launcher_obj, "allow_sandbox_fallback", True))
        try:
            wrapped_argv, _enforcement = wrap_argv_for_sandbox(
                argv,
                workspace_root=workspace_root,
                policy=policy,
                cwd=work_dir,
                isolate_network=isolate_network,
                allow_fallback=allow_fallback,
            )
        except RuntimeError as exc:
            return {"ok": False, "blocked": True, "exit_code": 126, "error": str(exc)}

        proc_env = scrub_env(
            os.environ,
            extra_env=env,
            policy=policy,
            workspace_root=workspace_root,
        )
        existing_upper = {k.upper() for k in proc_env}
        if "PYTHONUTF8" not in existing_upper:
            proc_env["PYTHONUTF8"] = "1"
        if "PYTHONIOENCODING" not in existing_upper:
            proc_env["PYTHONIOENCODING"] = "utf-8"

        proc = await spawn_async(
            wrapped_argv,
            cwd=work_dir,
            env=proc_env,
            stdin=asyncio.subprocess.PIPE,
        )
        job: WindowsJobObject | None = None
        if sys.platform == "win32":
            job = WindowsJobObject()
            if job.active:
                job.assign_pid(proc.pid)
            else:
                job.close()
                job = None
        task = BackgroundTask(
            task_id=_task_uid(),
            thread_id=thread_id,
            command=cmd,
            cwd=work_dir,
            policy=str(policy),
            label=label.strip() if isinstance(label, str) and label.strip() else None,
            is_daemon=bool(is_daemon),
            pid=proc.pid,
            process=proc,
            _job=job,
        )
        self._tasks[task.task_id] = task
        task._reader_tasks = [
            asyncio.create_task(self._pump_stream(task, proc.stdout, "stdout")),
            asyncio.create_task(self._pump_stream(task, proc.stderr, "stderr")),
        ]
        task._wait_task = asyncio.create_task(self._wait_process(task))
        self._notify(task)

        # Optionally wait briefly to see if fast commands finish before backgrounding.
        if wait_ms is not None and int(wait_ms) > 0:
            wait_sec = max(0.05, float(wait_ms) / 1000.0)
            try:
                await asyncio.wait_for(task.done_event.wait(), timeout=wait_sec)
            except TimeoutError:
                logs = task.format_logs(tail_lines=40)
                return {
                    "ok": True,
                    "backgrounded": True,
                    "exit_code": 0,
                    "task": task.to_dict(),
                    "output": logs["output"],
                }
            logs = task.format_logs(tail_lines=200)
            return {
                "ok": task.status == "completed",
                "backgrounded": False,
                "exit_code": task.exit_code if task.exit_code is not None else 0,
                "task": task.to_dict(),
                "output": logs["output"],
                "error": task.error,
            }

        return {
            "ok": True,
            "backgrounded": True,
            "exit_code": 0,
            "task": task.to_dict(),
            "output": "",
        }

    async def _start_sandbox_task(
        self,
        thread_id: str,
        cmd: str,
        *,
        sandbox: Any,
        cwd: str | None,
        is_daemon: bool,
        wait_ms: int | None,
        label: str | None,
        env: dict[str, str] | None,
    ) -> dict[str, Any]:
        """Run a background task natively inside a container/remote ``SandboxSession``."""
        task_id = _task_uid()
        exec_id = f"bg_{task_id}"
        work_dir = cwd or str(getattr(sandbox, "workspace_root", None) or "")
        policy = str(getattr(sandbox, "policy", "workspace-write"))
        task = BackgroundTask(
            task_id=task_id,
            thread_id=thread_id,
            command=cmd,
            cwd=work_dir,
            policy=policy,
            label=label.strip() if isinstance(label, str) and label.strip() else None,
            is_daemon=bool(is_daemon),
            _sandbox=sandbox,
            _exec_id=exec_id,
        )
        self._tasks[task.task_id] = task
        task._wait_task = asyncio.create_task(
            self._run_sandbox_exec(task, sandbox, cmd, cwd=cwd, env=env)
        )
        self._notify(task)

        if wait_ms is not None and int(wait_ms) > 0:
            wait_sec = max(0.05, float(wait_ms) / 1000.0)
            try:
                await asyncio.wait_for(task.done_event.wait(), timeout=wait_sec)
            except TimeoutError:
                logs = task.format_logs(tail_lines=40)
                return {
                    "ok": True,
                    "backgrounded": True,
                    "exit_code": 0,
                    "task": task.to_dict(),
                    "output": logs["output"],
                }
            logs = task.format_logs(tail_lines=200)
            return {
                "ok": task.status == "completed",
                "backgrounded": False,
                "exit_code": task.exit_code if task.exit_code is not None else 0,
                "task": task.to_dict(),
                "output": logs["output"],
                "error": task.error,
            }

        return {
            "ok": True,
            "backgrounded": True,
            "exit_code": 0,
            "task": task.to_dict(),
            "output": "",
        }

    async def _run_sandbox_exec(
        self,
        task: BackgroundTask,
        sandbox: Any,
        cmd: str,
        *,
        cwd: str | None,
        env: dict[str, str] | None,
    ) -> None:
        def _append_chunk(stream_name: str, chunk: str) -> None:
            if not chunk:
                return
            task._streamed_any = True
            for ln in chunk.splitlines():
                task.append_line(stream_name, ln)

        def _on_chunk(*args: Any) -> None:
            if len(args) == 1 and isinstance(args[0], dict):
                payload = args[0]
                stream_name = str(payload.get("stream") or "stdout")
                chunk = str(payload.get("chunk") or "")
                _append_chunk(stream_name, chunk)
            elif len(args) >= 2:
                _append_chunk(str(args[0] or "stdout"), str(args[1] or ""))
            elif len(args) == 1:
                _append_chunk("stdout", str(args[0] or ""))

        try:
            res = await sandbox.exec(
                cmd,
                cwd=cwd,
                env=env,
                timeout_s=None,
                stream=True,
                on_chunk=_on_chunk,
                exec_id=task._exec_id,
            )
            res_dict = res if isinstance(res, dict) else {}
            if not task._streamed_any:
                for stream_name in ("stdout", "stderr"):
                    chunk = str(res_dict.get(stream_name) or "")
                    if chunk:
                        for ln in chunk.splitlines():
                            task.append_line(stream_name, ln)
            rc = int(res_dict.get("exit_code", 0) or 0)
            task.exit_code = rc
            if task.status != "killed":
                if res_dict.get("blocked"):
                    task.status = "failed"
                    task.error = str(res_dict.get("stderr") or "blocked by sandbox policy")
                else:
                    task.status = "completed" if rc == 0 else "failed"
                    if rc != 0 and not task.error:
                        task.error = (
                            str(res_dict.get("stderr") or "").strip()
                            or f"process exited with code {rc}"
                        )
        except asyncio.CancelledError:
            if task.status == "running":
                task.status = "killed"
        except Exception as exc:  # noqa: BLE001
            if task.status != "killed":
                task.status = "failed"
                task.error = str(exc)
        finally:
            task.ended_at = time.time()
            task.ended_mono = time.monotonic()
            task.done_event.set()
            self._notify(task)

    async def _pump_stream(
        self,
        task: BackgroundTask,
        stream: asyncio.StreamReader | None,
        stream_name: str,
    ) -> None:
        if stream is None:
            return
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace")
                task.append_line(stream_name, text)
        except (asyncio.CancelledError, OSError):
            pass

    async def _wait_process(self, task: BackgroundTask) -> None:
        proc = task.process
        if proc is None:
            task.done_event.set()
            return
        try:
            rc = await proc.wait()
            if task._reader_tasks:
                await asyncio.gather(*task._reader_tasks, return_exceptions=True)
            task.exit_code = int(rc)
            if task.status != "killed":
                task.status = "completed" if rc == 0 else "failed"
                if rc != 0 and not task.error:
                    task.error = f"process exited with code {rc}"
        except asyncio.CancelledError:
            if task._job is not None:
                task._job.terminate(1)
            if task.pid is not None and task.status == "running":
                kill_process_tree(task.pid)
                task.status = "killed"
        except Exception as exc:  # noqa: BLE001
            task.status = "failed"
            task.error = str(exc)
        finally:
            if task._job is not None:
                task._job.close()
                task._job = None
            task.ended_at = time.time()
            task.ended_mono = time.monotonic()
            task.done_event.set()
            self._notify(task)

    def get_task(self, task_id: str) -> BackgroundTask | None:
        return self._tasks.get(task_id)

    def list_tasks(
        self, thread_id: str | None = None, *, include_finished: bool = True
    ) -> list[dict[str, Any]]:
        items = list(self._tasks.values())
        if thread_id:
            items = [t for t in items if t.thread_id == thread_id]
        if not include_finished:
            items = [t for t in items if t.status == "running"]
        items.sort(key=lambda t: t.started_at, reverse=True)
        return [t.to_dict() for t in items]

    def read_logs(
        self,
        task_id: str,
        *,
        tail_lines: int = 100,
        offset: int | None = None,
    ) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"unknown task_id: {task_id}")
        return task.format_logs(tail_lines=tail_lines, offset=offset)

    async def wait_task(self, task_id: str, *, timeout_s: float = 30.0) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"unknown task_id: {task_id}")
        timed_out = False
        if not task.done_event.is_set():
            try:
                await asyncio.wait_for(task.done_event.wait(), timeout=max(0.1, float(timeout_s)))
            except TimeoutError:
                timed_out = True
        logs = task.format_logs(tail_lines=120)
        return {
            "task": task.to_dict(),
            "timed_out": timed_out,
            "logs": logs,
        }

    async def send_input(self, task_id: str, text: str) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"unknown task_id: {task_id}")
        if task._sandbox is not None:
            return {
                "ok": False,
                "error": (
                    f"stdin input is not supported for remote/container background task {task_id}"
                ),
            }
        proc = task.process
        if task.status != "running" or proc is None or proc.stdin is None:
            return {"ok": False, "error": f"task {task_id} is not running or has closed stdin"}
        payload = text if text.endswith("\n") else f"{text}\n"
        try:
            proc.stdin.write(payload.encode("utf-8"))
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "task_id": task_id, "bytes_written": len(payload.encode("utf-8"))}

    async def kill_task(self, task_id: str) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"unknown task_id: {task_id}")
        if task.status == "running":
            task.status = "killed"
            if task._sandbox is not None and callable(getattr(task._sandbox, "cancel", None)):
                try:
                    await task._sandbox.cancel(task._exec_id)
                except Exception:  # noqa: BLE001
                    pass
            if task._job is not None:
                task._job.terminate(1)
            if task.pid is not None:
                kill_process_tree(task.pid)
            if task.process is not None and task.process.stdin is not None:
                try:
                    task.process.stdin.close()
                except Exception:  # noqa: BLE001
                    pass
            try:
                await asyncio.wait_for(task.done_event.wait(), timeout=3.0)
            except TimeoutError:
                if task._wait_task is not None and not task._wait_task.done():
                    task._wait_task.cancel()
                task.ended_at = time.time()
                task.ended_mono = time.monotonic()
                task.done_event.set()
                self._notify(task)
        return {"ok": True, "killed": True, "task": task.to_dict()}

    async def cleanup_thread(self, thread_id: str, *, include_daemons: bool = False) -> int:
        targets = [
            t
            for t in self._tasks.values()
            if t.thread_id == thread_id
            and t.status == "running"
            and (include_daemons or not t.is_daemon)
        ]
        for t in targets:
            await self.kill_task(t.task_id)
        return len(targets)

    async def shutdown(self) -> int:
        running = [t for t in self._tasks.values() if t.status == "running"]
        for t in running:
            await self.kill_task(t.task_id)
        return len(running)


__all__ = ["BackgroundTask", "BackgroundTaskManager"]
