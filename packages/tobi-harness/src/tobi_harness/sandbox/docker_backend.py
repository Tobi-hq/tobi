"""Docker container isolation backend (``DockerSandboxBackend`` / ``DockerSandboxSession``).

Provides real kernel-level container isolation across Linux, macOS, and Windows
(via Docker Engine / Docker Desktop) while conforming to ``SandboxBackend`` and
``SandboxSession`` protocols in ``tobi_core.seams``.

Guarantees:
  * Stdlib-only (zero third-party dependencies).
  * All host subprocesses route through ``tobi_harness.sandbox.subproc``
    (``stdin=DEVNULL``, ``CREATE_NO_WINDOW`` on Windows).
  * Strict host environment scrubbing: host ``os.environ`` secrets are never
    forwarded into container ``-e`` flags or the host ``docker`` CLI subprocess.
  * Deterministic container cleanup (``docker rm -f <name>``) on timeout,
    cancel, cleanup, or destroy.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import shutil
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tobi_core.seams import SandboxBackend as SandboxBackendProto
from tobi_core.seams import SandboxSession as SandboxSessionProto
from tobi_core.types import (
    SandboxBackendInfo,
    SandboxCapabilities,
    SandboxFsMode,
    SandboxKind,
    SandboxPolicy,
    SandboxSessionState,
    SandboxSessionStatus,
)

from ..errors import INVALID_PARAMS, RpcError
from ..tools.core import MAX_GREP_MATCHES, MAX_READ_BYTES, resolve_within
from .local_session import (
    PLUGIN_HOST_UNAVAILABLE,
    PLUGIN_PERMISSION_DENIED,
    LocalOsSandboxSession,
    _uid,
)
from .process_tree import kill_process_tree
from .subproc import run_sync, spawn_async

DEFAULT_DOCKER_IMAGE = "python:3.12-slim"
_SAFE_CONTAINER_CHARS = re.compile(r"[^a-zA-Z0-9_.-]+")

# Minimal allowlist of host variables required by the ``docker`` CLI itself
# to connect to the local/configured Docker daemon. Arbitrary host variables
# and API keys / credentials are deliberately excluded.
_DOCKER_CLI_ALLOWED_ENV: frozenset[str] = frozenset(
    {
        "PATH",
        "PATHEXT",
        "HOME",
        "USER",
        "USERNAME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "XDG_RUNTIME_DIR",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
        "DOCKER_API_VERSION",
    }
)


@dataclass(frozen=True)
class DockerProbeResult:
    """Result of probing local Docker CLI + daemon availability."""

    available: bool
    binary: str | None = None
    server_version: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize probe state for health checks and RPC responses."""
        return {
            "available": self.available,
            "binary": self.binary,
            "server_version": self.server_version,
            "reason": self.reason,
        }


def _scrub_docker_cli_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build a minimal host environment for spawning the ``docker`` CLI binary."""
    src = base_env if base_env is not None else os.environ
    return {str(k): str(v) for k, v in src.items() if str(k).upper() in _DOCKER_CLI_ALLOWED_ENV}


def _resolve_docker_binary(docker_bin: str | None = None) -> str | None:
    if docker_bin:
        candidate = str(docker_bin).strip()
        if not candidate:
            return None
        if os.path.sep in candidate or (os.path.altsep and os.path.altsep in candidate):
            return candidate if Path(candidate).exists() else None
        return shutil.which(candidate) or (candidate if Path(candidate).exists() else None)
    return shutil.which("docker")


def probe_docker(
    docker_bin: str | None = None,
    *,
    timeout: float = 5.0,
) -> DockerProbeResult:
    """Probe whether the Docker CLI and daemon are available without raising."""
    binary = _resolve_docker_binary(docker_bin)
    if not binary:
        return DockerProbeResult(
            available=False,
            binary=None,
            reason="docker binary not found on PATH",
        )
    try:
        proc = run_sync(
            [binary, "info", "--format", "{{.ServerVersion}}"],
            env=_scrub_docker_cli_env(),
            timeout=max(0.5, float(timeout)),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return DockerProbeResult(
            available=False,
            binary=binary,
            reason=f"docker info failed: {exc}",
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return DockerProbeResult(
            available=False,
            binary=binary,
            reason=f"docker daemon unavailable: {detail[:240]}",
        )
    return DockerProbeResult(
        available=True,
        binary=binary,
        server_version=(proc.stdout or "").strip(),
        reason="",
    )


def _sanitize_container_name(raw: str) -> str:
    cleaned = _SAFE_CONTAINER_CHARS.sub("-", raw).strip("-.")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"tobi-{cleaned or 'sbx'}"
    return cleaned[:63]


def _redact_docker_argv(argv: list[str], *, cmd_argc: int = 0) -> list[str]:
    """Return a copy of a ``docker run`` argv with ``-e KEY=VALUE`` values redacted."""
    split_at = len(argv) - cmd_argc if cmd_argc > 0 else len(argv)
    prefix = argv[:split_at]
    tail = argv[split_at:]
    redacted: list[str] = []
    redact_next = False
    for part in prefix:
        if redact_next:
            redact_next = False
            if "=" in part:
                key, _ = part.split("=", 1)
                redacted.append(f"{key}=<redacted>")
            else:
                redacted.append(part)
            continue
        if part in ("-e", "--env"):
            redacted.append(part)
            redact_next = True
        elif part.startswith("--env=") and "=" in part[len("--env=") :]:
            key, _ = part[len("--env=") :].split("=", 1)
            redacted.append(f"--env={key}=<redacted>")
        else:
            redacted.append(part)
    redacted.extend(tail)
    return redacted


class DockerSandboxSession(SandboxSessionProto):
    """Container-isolated ``SandboxSession`` backed by ``docker run``.

    The workspace is bind-mounted at ``/workspace`` inside the container while
    pure-Python ``fs_*`` and ``git_*`` methods operate safely within
    ``workspace_root`` on the host (``fs_mode="host_shared"``).
    """

    def __init__(
        self,
        *,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy = "workspace-write",
        backend_id: str = "docker",
        session_id: str | None = None,
        image: str = DEFAULT_DOCKER_IMAGE,
        docker_bin: str | None = None,
        network: str | None = None,
        allow_network: bool = False,
        memory_limit: str | None = None,
        cpus: str | float | None = None,
        pids_limit: int | None = None,
    ) -> None:
        self.session_id = session_id or _uid("dkr")
        self.backend_id = backend_id
        self.thread_id = thread_id
        self.workspace_root = str(Path(workspace_root).resolve())
        self._policy: SandboxPolicy = policy
        self.fs_mode: SandboxFsMode = "host_shared"
        self.kind: SandboxKind = "local_container"
        self.image = (image or DEFAULT_DOCKER_IMAGE).strip() or DEFAULT_DOCKER_IMAGE
        self._docker_bin = docker_bin
        self._network = network
        self._allow_network = bool(allow_network)
        self._memory_limit = memory_limit
        self._cpus = str(cpus) if cpus is not None else None
        self._pids_limit = int(pids_limit) if pids_limit is not None else None
        self._state: SandboxSessionState = "ready"
        self._exec_seq = 0
        self._active_containers: set[str] = set()
        self._active_execs: dict[str, tuple[str, Any]] = {}
        self._fs_helper = LocalOsSandboxSession(
            thread_id=thread_id,
            workspace_root=self.workspace_root,
            policy=policy,
            backend_id=backend_id,
            session_id=self.session_id,
        )

    # -- policy & argv construction ---------------------------------------
    @property
    def policy(self) -> SandboxPolicy:
        """Active sandbox policy synchronized with the host FS helper."""
        return self._policy

    @policy.setter
    def policy(self, value: SandboxPolicy) -> None:
        self.set_policy(value)

    def set_policy(self, policy: SandboxPolicy) -> None:
        """Update the active sandbox policy and sync ``_fs_helper``."""
        self._policy = policy
        helper = getattr(self, "_fs_helper", None)
        if helper is not None:
            helper.policy = policy
            launcher = getattr(helper, "_launcher", None)
            if launcher is not None:
                launcher.policy = policy

    def command_allowed(self, command: str) -> tuple[bool, str]:
        """Enforce ``[permissions].deny`` rules while container isolation enforces FS/net."""
        from ..kernel.approval_rules import classify_command_risk

        assessment = classify_command_risk(
            command,
            policy=self.policy,
            workspace_root=self.workspace_root,
            os_enforced=True,
        )
        if assessment.permission_override == "deny":
            return False, assessment.reason
        return True, ""

    def _effective_workspace_write_network(self) -> str:
        if self._network is not None and str(self._network).strip():
            return str(self._network).strip()
        return "bridge" if self._allow_network else "none"

    def _container_workdir(self, cwd: str | None) -> str:
        if not cwd:
            return "/workspace"
        target = resolve_within(self.workspace_root, cwd)
        root = Path(self.workspace_root).resolve()
        if target == root:
            return "/workspace"
        rel = target.relative_to(root).as_posix().strip("/")
        return f"/workspace/{rel}" if rel else "/workspace"

    def _next_container_name(self, exec_id: str | None = None) -> str:
        self._exec_seq += 1
        suffix = exec_id if exec_id else str(self._exec_seq)
        return _sanitize_container_name(f"tobi-{self.session_id}-{suffix}")

    def build_docker_run_argv(
        self,
        command: str | list[str],
        *,
        container_name: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        docker_bin: str | None = None,
    ) -> list[str]:
        """Build the exact ``docker run`` argv enforcing ``self.policy`` and env scrubbing."""
        binary = docker_bin or self._docker_bin or "docker"
        workdir = self._container_workdir(cwd)
        ws_root = self.workspace_root
        git_path = Path(ws_root) / ".git"

        argv: list[str] = [binary, "run", "--rm", "--init", "--name", container_name]

        if self._memory_limit:
            argv.extend(["--memory", str(self._memory_limit)])
        if self._cpus:
            argv.extend(["--cpus", str(self._cpus)])
        if self._pids_limit is not None and self._pids_limit > 0:
            argv.extend(["--pids-limit", str(self._pids_limit)])

        if self.policy == "read-only":
            argv.extend(
                [
                    "--read-only",
                    "--network=none",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "-v",
                    f"{ws_root}:/workspace:ro",
                    "--tmpfs",
                    "/tmp:rw,noexec,nosuid",
                    "-w",
                    workdir,
                ]
            )
        elif self.policy == "workspace-write":
            net = self._effective_workspace_write_network()
            argv.extend(
                [
                    "--read-only",
                    f"--network={net}",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "-v",
                    f"{ws_root}:/workspace:rw",
                ]
            )
            if git_path.exists():
                argv.extend(["-v", f"{git_path}:/workspace/.git:ro"])
            argv.extend(["--tmpfs", "/tmp:rw", "-w", workdir])
        else:
            # danger-full-access: writable workspace, network allowed.
            argv.extend(["-v", f"{ws_root}:/workspace:rw", "-w", workdir])

        # Explicitly pass ONLY caller-provided env vars with explicit KEY=VALUE
        # (never bare `-e KEY`, which would pull from host os.environ).
        if env:
            for key in sorted(env):
                k = str(key)
                if not k or "=" in k or "\x00" in k:
                    raise RpcError(
                        INVALID_PARAMS,
                        f"Invalid environment variable name: {k!r}",
                    )
                argv.extend(["-e", f"{k}={env[key]}"])

        argv.append(self.image)
        if isinstance(command, str):
            argv.extend(["sh", "-c", command])
        else:
            argv.extend([str(part) for part in command])
        return argv

    # -- backward-compatible SandboxLauncher helper -----------------------
    async def run(
        self,
        argv: list[str] | str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        command: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Execute ``command`` or ``argv`` with ``SandboxLauncher.run`` semantics."""
        target_cmd: str | list[str] = command if command is not None else argv
        return await self.exec(target_cmd, cwd=cwd, env=env, timeout_s=timeout)

    # -- lifecycle --------------------------------------------------------
    async def status(self) -> SandboxSessionStatus:
        """Return current session lifecycle state and active container metadata."""
        return SandboxSessionStatus(
            session_id=self.session_id,
            backend_id=self.backend_id,
            thread_id=self.thread_id,
            state=self._state,
            kind=self.kind,
            fs_mode=self.fs_mode,
            workspace_root=self.workspace_root,
            policy=self.policy,
            health={
                "image": self.image,
                "active_containers": sorted(self._active_containers),
            },
        )

    async def suspend(self) -> SandboxSessionStatus:
        """Reject suspend; ephemeral ``docker run`` sessions do not pause/resume."""
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
            {"backend_id": self.backend_id},
        )

    async def resume(self) -> SandboxSessionStatus:
        """Reject resume; ephemeral ``docker run`` sessions do not pause/resume."""
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
            {"backend_id": self.backend_id},
        )

    async def destroy(self) -> None:
        """Force-remove all tracked containers and mark the session destroyed."""
        await self.cleanup()
        self._state = "destroyed"

    async def health(self) -> dict[str, Any]:
        """Probe Docker daemon availability and report honest session health."""
        probe = await asyncio.to_thread(probe_docker, self._docker_bin)
        return {
            "ok": self._state == "ready" and probe.available,
            "state": self._state,
            "docker_available": probe.available,
            "server_version": probe.server_version,
            "reason": probe.reason,
            "image": self.image,
            "active_containers": sorted(self._active_containers),
        }

    # -- execution & deterministic cleanup --------------------------------
    async def _force_remove_container(self, container_name: str, binary: str | None = None) -> bool:
        docker_cli = binary or _resolve_docker_binary(self._docker_bin)
        if not docker_cli:
            return False
        try:
            proc = await asyncio.to_thread(
                run_sync,
                [docker_cli, "rm", "-f", container_name],
                env=_scrub_docker_cli_env(),
                timeout=10.0,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    async def exec(
        self,
        command: str | list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_s: float | None = None,
        stream: bool = False,
        on_chunk: Any = None,
        exec_id: str | None = None,
    ) -> dict[str, Any]:
        """Run a command inside an isolated ephemeral container with deterministic cleanup."""
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")

        if isinstance(command, str):
            if not command.strip():
                return {
                    "exit_code": 2,
                    "stdout": "",
                    "stderr": "empty command",
                    "timed_out": False,
                    "duration_s": 0.0,
                    "policy": self.policy,
                    "blocked": False,
                    "argv": [],
                }
        elif not command:
            return {
                "exit_code": 2,
                "stdout": "",
                "stderr": "empty command",
                "timed_out": False,
                "duration_s": 0.0,
                "policy": self.policy,
                "blocked": False,
                "argv": [],
            }

        cmd_str = command if isinstance(command, str) else " ".join(str(p) for p in command)
        allowed, reason = self.command_allowed(cmd_str)
        if not allowed:
            return {
                "exit_code": 126,
                "stdout": "",
                "stderr": reason,
                "timed_out": False,
                "duration_s": 0.0,
                "policy": self.policy,
                "blocked": True,
                "argv": [],
            }

        binary = _resolve_docker_binary(self._docker_bin)
        if not binary:
            raise RpcError(
                PLUGIN_HOST_UNAVAILABLE,
                "Docker CLI binary not found on PATH",
                {"backend_id": self.backend_id},
            )

        eid = exec_id or _uid("exec")
        container_name = self._next_container_name(exec_id=exec_id)
        argv = self.build_docker_run_argv(
            command,
            container_name=container_name,
            cwd=cwd,
            env=env,
            docker_bin=binary,
        )

        start = time.monotonic()
        self._active_containers.add(container_name)
        proc: Any = None
        timed_out = False
        out_b = b""
        err_b = b""
        try:
            proc = await spawn_async(
                argv,
                cwd=self.workspace_root,
                env=_scrub_docker_cli_env(),
            )
            self._active_execs[eid] = (container_name, proc)
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            except TimeoutError:
                timed_out = True
                await self._force_remove_container(container_name, binary=binary)
                if proc.pid:
                    kill_process_tree(proc.pid)
                try:
                    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=5.0)
                except Exception:  # noqa: BLE001
                    out_b, err_b = b"", b""
            except asyncio.CancelledError:
                try:
                    await asyncio.shield(
                        self._force_remove_container(container_name, binary=binary)
                    )
                finally:
                    if proc is not None and proc.pid:
                        kill_process_tree(proc.pid)
                raise
        finally:
            self._active_execs.pop(eid, None)
            self._active_containers.discard(container_name)

        duration = time.monotonic() - start
        stdout = (out_b or b"").decode("utf-8", errors="replace")
        stderr = (err_b or b"").decode("utf-8", errors="replace")
        cmd_argc = 3 if isinstance(command, str) else len(command)
        res: dict[str, Any] = {
            "exit_code": proc.returncode
            if (proc is not None and proc.returncode is not None)
            else -1,
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": timed_out,
            "duration_s": duration,
            "policy": self.policy,
            "blocked": False,
            "argv": _redact_docker_argv(argv, cmd_argc=cmd_argc),
            "container_name": container_name,
        }
        if stream and on_chunk is not None:
            for stream_name in ("stdout", "stderr"):
                chunk = res.get(stream_name) or ""
                if chunk:
                    cb_out = on_chunk(
                        {
                            "exec_id": eid,
                            "stream": stream_name,
                            "chunk": chunk,
                        }
                    )
                    if inspect.isawaitable(cb_out):
                        await cb_out
        return res

    async def cancel(self, exec_id: str | None = None) -> bool:
        """Force-remove one active execution container (or all if ``exec_id`` is ``None``)."""
        if exec_id is not None:
            entry = self._active_execs.pop(exec_id, None)
            if entry is None:
                return False
            container_name, proc = entry
            self._active_containers.discard(container_name)
            await self._force_remove_container(container_name)
            if proc is not None and getattr(proc, "pid", None):
                kill_process_tree(proc.pid)
            return True

        containers = set(self._active_containers)
        procs: list[Any] = []
        for _eid, (cname, proc) in list(self._active_execs.items()):
            containers.add(cname)
            if proc is not None:
                procs.append(proc)
        self._active_execs.clear()
        self._active_containers.clear()

        for cname in sorted(containers):
            await self._force_remove_container(cname)
        for proc in procs:
            if getattr(proc, "pid", None):
                kill_process_tree(proc.pid)
        return True

    async def cleanup(self) -> None:
        """Terminate and remove all active containers owned by this session."""
        await self.cancel(None)

    # -- filesystem & git (host_shared pure Python, confined to workspace) --
    def _ensure_writable_path(self, path: str) -> None:
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")
        if self.policy == "read-only":
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "read-only sandbox policy forbids filesystem writes",
                {"policy": self.policy},
            )
        target = resolve_within(self.workspace_root, path)
        if self.policy == "workspace-write":
            git_dir = (Path(self.workspace_root) / ".git").resolve(strict=False)
            if target == git_dir or git_dir in target.parents:
                raise RpcError(
                    PLUGIN_PERMISSION_DENIED,
                    "workspace-write sandbox policy forbids modifying .git",
                    {"policy": self.policy, "path": path},
                )

    async def fs_list(
        self, path: str = ".", *, include_hidden: bool = False, max_depth: int = 4
    ) -> dict[str, Any]:
        return await self._fs_helper.fs_list(
            path, include_hidden=include_hidden, max_depth=max_depth
        )

    async def fs_stat(self, path: str) -> dict[str, Any]:
        return await self._fs_helper.fs_stat(path)

    async def fs_read(
        self,
        path: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        max_bytes: int = MAX_READ_BYTES,
        encoding: str = "text",
    ) -> dict[str, Any]:
        return await self._fs_helper.fs_read(
            path,
            start_line=start_line,
            end_line=end_line,
            max_bytes=max_bytes,
            encoding=encoding,
        )

    async def fs_write(
        self, path: str, content: str | bytes, *, encoding: str = "text"
    ) -> dict[str, Any]:
        self._ensure_writable_path(path)
        return await self._fs_helper.fs_write(path, content, encoding=encoding)

    async def fs_delete(self, path: str) -> dict[str, Any]:
        self._ensure_writable_path(path)
        return await self._fs_helper.fs_delete(path)

    async def fs_apply_patch(
        self, path: str, patch: str, *, encoding: str = "text"
    ) -> dict[str, Any]:
        self._ensure_writable_path(path)
        return await self._fs_helper.fs_apply_patch(path, patch, encoding=encoding)

    async def fs_grep(
        self,
        pattern: str,
        *,
        path: str = ".",
        include: str | None = None,
        ignore_case: bool = False,
        max_matches: int = MAX_GREP_MATCHES,
        regex: bool = True,
    ) -> dict[str, Any]:
        return await self._fs_helper.fs_grep(
            pattern,
            path=path,
            include=include,
            ignore_case=ignore_case,
            max_matches=max_matches,
            regex=regex,
        )

    async def fs_glob(
        self, pattern: str, *, path: str = ".", max_results: int = 1000
    ) -> dict[str, Any]:
        return await self._fs_helper.fs_glob(pattern, path=path, max_results=max_results)

    async def git_status(self) -> dict[str, Any]:
        return await self._fs_helper.git_status()

    async def git_diff(
        self,
        *,
        staged: bool = False,
        base_ref: str | None = None,
        target_ref: str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        return await self._fs_helper.git_diff(
            staged=staged,
            base_ref=base_ref,
            target_ref=target_ref,
            path=path,
        )

    async def checkpoint_create(self, turn_id: str) -> str:
        return await self._fs_helper.checkpoint_create(turn_id)

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        return await self._fs_helper.checkpoint_restore(checkpoint_id)

    async def port_list(self) -> list[dict[str, Any]]:
        return []

    async def port_forward(
        self,
        *,
        remote_port: int,
        local_port: int | None = None,
        protocol: str = "http",
        label: str = "",
        public_preview: bool = False,
    ) -> dict[str, Any]:
        del remote_port, local_port, protocol, label, public_preview
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support port forwarding",
            {"backend_id": self.backend_id},
        )

    async def port_unforward(self, forward_id: str) -> bool:
        del forward_id
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support port forwarding",
            {"backend_id": self.backend_id},
        )

    async def sync_status(self) -> dict[str, Any]:
        from tobi_core.types import FileSyncStatus

        return FileSyncStatus(
            session_id=self.session_id,
            thread_id=self.thread_id,
            backend_id=self.backend_id,
            engine="native",
            state="idle",
            local_path=self.workspace_root,
        ).model_dump()

    async def sync_start(self, **_: Any) -> dict[str, Any]:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} shares the host workspace directly (no file sync needed)",
            {"backend_id": self.backend_id},
        )

    async def sync_stop(self, sync_id: str | None = None) -> bool:
        del sync_id
        return False

    async def sync_now(self, *_: Any, **__: Any) -> dict[str, Any]:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} shares the host workspace directly (no file sync needed)",
            {"backend_id": self.backend_id},
        )


class DockerSandboxBackend(SandboxBackendProto):
    """Built-in ``local_container`` (Docker) sandbox backend."""

    def __init__(
        self,
        *,
        backend_id: str = "docker",
        name: str = "Docker Container Sandbox",
        description: str = (
            "Container-isolated execution via Docker with read-only rootfs, "
            "dropped capabilities, network isolation, and read-only .git overlay."
        ),
        image: str | None = None,
        docker_bin: str | None = None,
        network: str | None = None,
        allow_network: bool | None = None,
        memory_limit: str | None = None,
        cpus: str | float | None = None,
        pids_limit: int | None = None,
        check_availability_on_create: bool = True,
    ) -> None:
        self.backend_id = backend_id
        self._explicit_overrides: dict[str, Any] = {}
        if image is not None:
            self._explicit_overrides["image"] = image
        if docker_bin is not None:
            self._explicit_overrides["docker_bin"] = docker_bin
        if network is not None:
            self._explicit_overrides["network"] = network
        if allow_network is not None:
            self._explicit_overrides["allow_network"] = bool(allow_network)
        if memory_limit is not None:
            self._explicit_overrides["memory_limit"] = memory_limit
        if cpus is not None:
            self._explicit_overrides["cpus"] = cpus
        if pids_limit is not None:
            self._explicit_overrides["pids_limit"] = int(pids_limit)

        self.image = image if image is not None else DEFAULT_DOCKER_IMAGE
        self.docker_bin = docker_bin
        self.network = network
        self.allow_network = bool(allow_network) if allow_network is not None else False
        self.memory_limit = memory_limit
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.check_availability_on_create = check_availability_on_create

        caps = SandboxCapabilities(
            supported_policies=["read-only", "workspace-write", "danger-full-access"],
            supports_network_isolation=True,
            supports_ro_git=True,
            supports_native_checkpoint=False,
            supports_suspend_resume=False,
            supports_port_forward=False,
            supports_apply_patch=True,
            supports_grep=True,
            supports_glob=True,
            supports_streaming_exec=True,
        )
        self.info = SandboxBackendInfo(
            backend_id=backend_id,
            name=name,
            description=description,
            kind="local_container",
            fs_mode="host_shared",
            plugin_id=None,
            supported_policies=list(caps.supported_policies),
            supports_network_isolation=True,
            supports_ro_git=True,
            supports_native_checkpoint=False,
            supports_suspend_resume=False,
            supports_port_forward=False,
            configured=True,
            capabilities=caps,
        )

    def probe(self, *, timeout: float = 5.0) -> DockerProbeResult:
        """Probe local Docker CLI and daemon availability without raising."""
        return probe_docker(self.docker_bin, timeout=timeout)

    def is_available(self, *, timeout: float = 5.0) -> bool:
        """Return ``True`` when the configured Docker CLI and daemon respond cleanly."""
        return self.probe(timeout=timeout).available

    @staticmethod
    def _load_docker_toml_defaults(workspace_root: str) -> dict[str, Any]:
        """Load optional ``[sandbox.docker]`` overrides from effective ``config.toml``."""
        try:
            from ..providers.store import load_config

            cfg = load_config(workspace_root=workspace_root, scope="effective")
            sbx = cfg.get("sandbox")
            if isinstance(sbx, dict):
                dkr = sbx.get("docker")
                if isinstance(dkr, dict):
                    return dict(dkr)
        except Exception:  # noqa: BLE001
            pass
        return {}

    async def create_session(
        self,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy = "workspace-write",
        config: dict[str, Any] | None = None,
    ) -> DockerSandboxSession:
        # Precedence: per-session `config` > explicit backend constructor args >
        # `[sandbox.docker]` in config.toml > built-in defaults.
        merged_cfg = self._load_docker_toml_defaults(workspace_root)
        merged_cfg.update(self._explicit_overrides)
        if config:
            merged_cfg.update(config)

        eff_bin = merged_cfg.get("docker_bin")
        should_probe = self.check_availability_on_create
        if "skip_probe" in merged_cfg:
            should_probe = not bool(merged_cfg["skip_probe"])
        if "check_availability" in merged_cfg:
            should_probe = bool(merged_cfg["check_availability"])

        if should_probe:
            probe = await asyncio.to_thread(probe_docker, eff_bin)
            if not probe.available:
                raise RpcError(
                    PLUGIN_HOST_UNAVAILABLE,
                    f"Docker sandbox backend unavailable: {probe.reason}",
                    {"backend_id": self.backend_id, "reason": probe.reason},
                )
            eff_bin = probe.binary or eff_bin

        return DockerSandboxSession(
            thread_id=thread_id,
            workspace_root=workspace_root,
            policy=policy,
            backend_id=self.backend_id,
            image=str(merged_cfg.get("image") or DEFAULT_DOCKER_IMAGE),
            docker_bin=eff_bin,
            network=merged_cfg.get("network"),
            allow_network=bool(merged_cfg.get("allow_network", False)),
            memory_limit=merged_cfg.get("memory_limit"),
            cpus=merged_cfg.get("cpus"),
            pids_limit=merged_cfg.get("pids_limit"),
        )


__all__ = [
    "DEFAULT_DOCKER_IMAGE",
    "DockerProbeResult",
    "DockerSandboxBackend",
    "DockerSandboxSession",
    "probe_docker",
]
