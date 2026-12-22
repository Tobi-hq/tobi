"""Proxied container/remote Sandbox session and backend via PluginHostSupervisor."""

from __future__ import annotations

import base64
import contextlib
import difflib
import fnmatch
import hashlib
import inspect
import re
import uuid
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

from tobi_core.seams import SandboxBackend as SandboxBackendProto
from tobi_core.seams import SandboxSession as SandboxSessionProto
from tobi_core.types import (
    PortForwardInfo,
    SandboxBackendInfo,
    SandboxFsMode,
    SandboxPolicy,
    SandboxSessionState,
    SandboxSessionStatus,
)

from .. import errors as _errors
from ..errors import CHECKPOINT_NOT_FOUND, INVALID_PARAMS, METHOD_NOT_FOUND, RpcError
from ..tools.core import (
    MAX_GREP_MATCHES,
    MAX_READ_BYTES,
    _parse_simple_patch,
)
from .local_session import _glob_match, _uid

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)
PLUGIN_HOST_UNAVAILABLE = getattr(_errors, "PLUGIN_HOST_UNAVAILABLE", -32013)
SANDBOX_BACKEND_NOT_FOUND = getattr(_errors, "SANDBOX_BACKEND_NOT_FOUND", -32014)
SANDBOX_SWITCH_FORBIDDEN = getattr(_errors, "SANDBOX_SWITCH_FORBIDDEN", -32006)
SANDBOX_CAPABILITY_UNSUPPORTED = getattr(_errors, "SANDBOX_CAPABILITY_UNSUPPORTED", -32033)


def _scale_unsupported(backend_id: str, capability: str, method: str) -> RpcError:
    return RpcError(
        SANDBOX_CAPABILITY_UNSUPPORTED,
        f"Sandbox backend {backend_id!r} does not support {method}",
        {"backend_id": backend_id, "capability": capability, "method": method},
    )


def _scale_error_is_unsupported(exc: BaseException) -> bool:
    if isinstance(exc, NotImplementedError):
        return True
    return getattr(exc, "code", None) == METHOD_NOT_FOUND


def _as_mapping(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if hasattr(raw, "model_dump"):
        return dict(raw.model_dump())
    return {}


def _is_method_unsupported(exc: Exception) -> bool:
    if isinstance(exc, RpcError) and exc.code == METHOD_NOT_FOUND:
        return True
    code = getattr(exc, "code", None)
    if code == METHOD_NOT_FOUND:
        return True
    msg = str(exc).lower()
    return "method not found" in msg or "not implemented" in msg or "unsupported" in msg


_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_PORT_PROTOCOLS: frozenset[str] = frozenset({"http", "https", "tcp"})


def _validate_port_number(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 65535):
        raise RpcError(INVALID_PARAMS, f"{field} must be an integer between 1 and 65535")
    return int(value)


def _normalize_port_forward_info(raw: dict[str, Any]) -> dict[str, Any]:
    data = dict(raw or {})
    remote_port = _validate_port_number(data.get("remote_port"), "remote_port")
    local_port_raw = data.get("local_port")
    local_port = (
        _validate_port_number(local_port_raw, "local_port") if local_port_raw is not None else None
    )

    local_host = str(data.get("local_host") or "127.0.0.1").strip() or "127.0.0.1"
    host_key = local_host.strip("[]").lower()
    if host_key not in _LOOPBACK_HOSTS:
        raise RpcError(
            PLUGIN_PERMISSION_DENIED,
            "Sandbox port forwarding must bind to a loopback host (127.0.0.1/localhost/::1)",
            {"local_host": local_host},
        )

    protocol = str(data.get("protocol") or "http").strip().lower() or "http"
    if protocol not in _PORT_PROTOCOLS:
        raise RpcError(
            INVALID_PARAMS,
            f"Unsupported port protocol {protocol!r}; expected http, https, or tcp",
        )

    preview_url_raw = data.get("preview_url")
    preview_url: str | None = None
    if preview_url_raw is not None and str(preview_url_raw).strip():
        preview_url = str(preview_url_raw).strip()
        parsed_preview = urlparse(preview_url)
        if parsed_preview.scheme.lower() not in ("http", "https") or not parsed_preview.netloc:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "Sandbox preview_url must use an http:// or https:// origin",
                {"preview_url": preview_url},
            )

    local_url_raw = data.get("local_url")
    local_url: str | None = None
    if local_url_raw is not None and str(local_url_raw).strip():
        local_url = str(local_url_raw).strip()
        parsed_local = urlparse(local_url)
        local_hostname = (parsed_local.hostname or "").lower()
        if (
            parsed_local.scheme.lower() not in _PORT_PROTOCOLS
            or not parsed_local.netloc
            or local_hostname not in _LOOPBACK_HOSTS
        ):
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "Sandbox local_url must target a loopback host (127.0.0.1/localhost/::1)",
                {"local_url": local_url},
            )
    elif local_port is not None:
        host_fmt = f"[{host_key}]" if ":" in host_key else local_host
        local_url = f"{protocol}://{host_fmt}:{local_port}"

    forward_id = str(data.get("forward_id") or "").strip() or f"fwd_{remote_port}"
    normalized = PortForwardInfo.model_validate(
        {
            "forward_id": forward_id,
            "remote_port": remote_port,
            "local_host": local_host,
            "local_port": local_port,
            "protocol": protocol,
            "local_url": local_url,
            "preview_url": preview_url,
            "label": str(data.get("label") or ""),
            "state": str(data.get("state") or "active"),
            "error": data.get("error"),
        }
    )
    return normalized.model_dump()


class ProxiedSandboxSession(SandboxSessionProto):
    """Bridges a ``proxied`` Sandbox Plugin inside ``PluginHostSupervisor``."""

    def __init__(
        self,
        *,
        supervisor: Any,
        info: SandboxBackendInfo,
        session_id: str,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy,
        workspace_handle: str | None = None,
        state: SandboxSessionState = "ready",
        supports_apply_patch: bool | None = None,
        supports_grep: bool | None = None,
        supports_glob: bool | None = None,
        supports_port_forward: bool | None = None,
        supports_file_sync: bool | None = None,
        supports_pty: bool | None = None,
    ) -> None:
        self._supervisor = supervisor
        self.info = info
        self.session_id = session_id
        self.backend_id = info.backend_id
        self.plugin_id = info.plugin_id or ""
        self.thread_id = thread_id
        self.workspace_root = workspace_root
        self.workspace_handle = workspace_handle
        self._policy: SandboxPolicy = policy
        self.fs_mode: SandboxFsMode = info.fs_mode
        self.kind = info.kind
        self._state: SandboxSessionState = state

        caps = info.capabilities
        self._supports_apply_patch = (
            caps.supports_apply_patch if supports_apply_patch is None else supports_apply_patch
        )
        self._supports_grep = caps.supports_grep if supports_grep is None else supports_grep
        self._supports_glob = caps.supports_glob if supports_glob is None else supports_glob
        self._supports_port_forward = (
            bool(caps.supports_port_forward or info.supports_port_forward)
            if supports_port_forward is None
            else bool(supports_port_forward)
        )
        self._supports_native_file_sync = (
            bool(caps.supports_file_sync or info.supports_file_sync)
            if supports_file_sync is None
            else bool(supports_file_sync)
        )
        self._supports_file_sync = bool(
            self._supports_native_file_sync or self.fs_mode == "proxied"
        )
        self._supports_pty = bool(
            (caps.supports_pty or info.supports_pty) if supports_pty is None else supports_pty
        )
        self._supports_native_checkpoint = info.supports_native_checkpoint
        self._sync_engine: Any = None
        self._sync_update_cb: Any = None
        self._invalidated_reason: str | None = None
        if hasattr(self._supervisor, "register_sandbox_session"):
            with contextlib.suppress(Exception):
                self._supervisor.register_sandbox_session(self)

    def _ensure_alive(self) -> None:
        if self._invalidated_reason is not None or self._state == "destroyed":
            reason = self._invalidated_reason or "session destroyed"
            raise RpcError(
                SANDBOX_BACKEND_NOT_FOUND,
                f"Sandbox session {self.session_id!r} is no longer active ({reason})",
                {"session_id": self.session_id, "backend_id": self.backend_id},
            )

    async def invalidate(self, reason: str = "plugin host restarted") -> None:
        """Mark this session dead after a plugin host crash/restart and stop file sync."""
        self._invalidated_reason = reason
        if self._state != "destroyed":
            self._state = "error"
        if self._sync_engine is not None:
            self._sync_engine.last_error = reason
            with contextlib.suppress(Exception):
                await self._sync_engine.stop()

    async def _call(self, method: str, params: dict[str, Any]) -> Any:
        self._ensure_alive()
        payload = {"session_id": self.session_id, "backend_id": self.backend_id, **params}
        if hasattr(self._supervisor, "call") and callable(self._supervisor.call):
            res = self._supervisor.call(method, payload)
        elif hasattr(self._supervisor, "request") and callable(self._supervisor.request):
            res = self._supervisor.request(method, payload, plugin_id=self.plugin_id)
        else:
            raise RpcError(
                PLUGIN_HOST_UNAVAILABLE,
                "PluginHostSupervisor does not expose call/request",
            )
        if inspect.isawaitable(res):
            return await res
        return res

    @property
    def policy(self) -> SandboxPolicy:
        """Active sandbox policy for this proxied session."""
        return self._policy

    @policy.setter
    def policy(self, value: SandboxPolicy) -> None:
        self.set_policy(value)

    def set_policy(self, policy: SandboxPolicy) -> None:
        """Reject post-creation policy switches on remote proxied sessions."""
        if policy == self._policy:
            return
        raise RpcError(
            SANDBOX_SWITCH_FORBIDDEN,
            (
                f"Proxied sandbox session {self.backend_id!r} cannot change sandbox_policy "
                f"from {self._policy!r} to {policy!r} after creation; start a new thread instead"
            ),
            {
                "session_id": self.session_id,
                "backend_id": self.backend_id,
                "current_policy": self._policy,
                "requested_policy": policy,
            },
        )

    def command_allowed(self, command: str) -> tuple[bool, str]:
        """Enforce ``[permissions].deny`` rules before dispatching to the proxied backend."""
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

    async def run(
        self,
        argv: list[str] | str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        command: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        cmd: str | list[str] = command if command is not None else argv
        return await self.exec(cmd, cwd=cwd, env=env, timeout_s=timeout)

    # -- lifecycle --------------------------------------------------------
    async def status(self) -> SandboxSessionStatus:
        if self._invalidated_reason is not None:
            return SandboxSessionStatus(
                session_id=self.session_id,
                backend_id=self.backend_id,
                thread_id=self.thread_id,
                state=self._state,
                kind=self.kind,
                fs_mode=self.fs_mode,
                workspace_root=self.workspace_root,
                workspace_handle=self.workspace_handle,
                policy=self.policy,
                supports_port_forward=self._supports_port_forward,
                supports_file_sync=self._supports_file_sync,
                health={"error": self._invalidated_reason},
            )
        if hasattr(self._supervisor, "sandbox_session_status"):
            raw = await self._supervisor.sandbox_session_status(self.session_id)
        else:
            raw = await self._call("sandbox.session.status", {})
        if isinstance(raw, SandboxSessionStatus):
            self._state = raw.state
            return raw
        data = dict(raw or {})
        data.setdefault("session_id", self.session_id)
        data.setdefault("backend_id", self.backend_id)
        data.setdefault("thread_id", self.thread_id)
        data.setdefault("kind", self.kind)
        data.setdefault("fs_mode", self.fs_mode)
        data.setdefault("workspace_root", self.workspace_root)
        data.setdefault("workspace_handle", self.workspace_handle)
        data.setdefault("policy", self.policy)
        if "supports_port_forward" in data:
            self._supports_port_forward = bool(data["supports_port_forward"])
        else:
            data["supports_port_forward"] = self._supports_port_forward
        if "supports_file_sync" in data:
            self._supports_native_file_sync = bool(data["supports_file_sync"])
        self._supports_file_sync = bool(
            self._supports_native_file_sync or self.fs_mode == "proxied"
        )
        data["supports_file_sync"] = self._supports_file_sync
        if "supports_pty" in data:
            self._supports_pty = bool(data["supports_pty"])
        data["supports_pty"] = self._supports_pty
        st = SandboxSessionStatus.model_validate(data)
        self._state = st.state
        return st

    async def suspend(self) -> SandboxSessionStatus:
        self._ensure_alive()
        if not self.info.supports_suspend_resume:
            raise RpcError(
                INVALID_PARAMS,
                f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
                {"backend_id": self.backend_id},
            )
        if self._sync_engine is not None:
            try:
                await self._sync_engine.stop()
            except Exception:  # noqa: BLE001
                pass
        if hasattr(self._supervisor, "sandbox_session_suspend"):
            raw = await self._supervisor.sandbox_session_suspend(self.session_id)
        else:
            raw = await self._call("sandbox.session.suspend", {})
        data = dict(raw or {})
        data.setdefault("session_id", self.session_id)
        data.setdefault("backend_id", self.backend_id)
        data.setdefault("thread_id", self.thread_id)
        data.setdefault("state", "suspended")
        data.setdefault("kind", self.kind)
        data.setdefault("fs_mode", self.fs_mode)
        data.setdefault("policy", self.policy)
        st = SandboxSessionStatus.model_validate(data)
        self._state = st.state
        return st

    async def resume(self) -> SandboxSessionStatus:
        self._ensure_alive()
        if not self.info.supports_suspend_resume:
            raise RpcError(
                INVALID_PARAMS,
                f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
                {"backend_id": self.backend_id},
            )
        if hasattr(self._supervisor, "sandbox_session_resume"):
            raw = await self._supervisor.sandbox_session_resume(self.session_id)
        else:
            raw = await self._call("sandbox.session.resume", {})
        data = dict(raw or {})
        data.setdefault("session_id", self.session_id)
        data.setdefault("backend_id", self.backend_id)
        data.setdefault("thread_id", self.thread_id)
        data.setdefault("state", "ready")
        data.setdefault("kind", self.kind)
        data.setdefault("fs_mode", self.fs_mode)
        data.setdefault("policy", self.policy)
        st = SandboxSessionStatus.model_validate(data)
        self._state = st.state
        return st

    async def destroy(self) -> None:
        if self._sync_engine is not None:
            try:
                await self._sync_engine.stop()
            except Exception:  # noqa: BLE001
                pass
        try:
            if self._invalidated_reason is None:
                if hasattr(self._supervisor, "sandbox_session_destroy"):
                    await self._supervisor.sandbox_session_destroy(self.session_id)
                else:
                    await self._call("sandbox.session.destroy", {})
        finally:
            self._state = "destroyed"
            if hasattr(self._supervisor, "unregister_sandbox_session"):
                with contextlib.suppress(Exception):
                    self._supervisor.unregister_sandbox_session(self)

    async def health(self) -> dict[str, Any]:
        st = await self.status()
        return {"ok": st.state == "ready", "state": st.state, **st.health}

    # -- execution --------------------------------------------------------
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
        self._ensure_alive()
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
        eid = exec_id or _uid("exec")
        params: dict[str, Any] = {
            "exec_id": eid,
            "cwd": cwd,
            "env": env or {},
            "timeout_s": timeout_s,
            "stream": stream,
        }
        if isinstance(command, str):
            params["command"] = command
        else:
            params["argv"] = list(command)
        if hasattr(self._supervisor, "sandbox_exec_start"):
            res = dict(await self._supervisor.sandbox_exec_start(self.session_id, params) or {})
        else:
            res = dict(await self._call("sandbox.exec.start", params) or {})
        if stream and on_chunk is not None:
            for stream_name in ("stdout", "stderr"):
                chunk = res.get(stream_name) or ""
                if chunk:
                    out = on_chunk({"exec_id": eid, "stream": stream_name, "chunk": chunk})
                    if inspect.isawaitable(out):
                        await out
        return res

    async def cancel(self, exec_id: str | None = None) -> bool:
        if hasattr(self._supervisor, "sandbox_exec_cancel"):
            res = await self._supervisor.sandbox_exec_cancel(self.session_id, exec_id or "")
        else:
            res = await self._call("sandbox.exec.cancel", {"exec_id": exec_id or ""})
        if isinstance(res, dict):
            return bool(res.get("cancelled", True))
        return bool(res)

    async def cleanup(self) -> None:
        await self.cancel(None)

    # -- filesystem proxy -------------------------------------------------
    def _ensure_writable(self) -> None:
        if self.policy == "read-only":
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "read-only sandbox policy forbids filesystem writes",
                {"policy": self.policy},
            )

    async def fs_list(
        self, path: str = ".", *, include_hidden: bool = False, max_depth: int = 4
    ) -> dict[str, Any]:
        self._ensure_alive()
        if hasattr(self._supervisor, "sandbox_fs_list"):
            raw_entries = await self._supervisor.sandbox_fs_list(self.session_id, path)
        else:
            res = await self._call(
                "sandbox.fs.list",
                {"path": path, "include_hidden": include_hidden, "max_depth": max_depth},
            )
            raw_entries = (res or {}).get("entries") or []
        base_parts = [p for p in PurePosixPath(path.strip("./")).parts if p not in ("", ".")]
        normalized: list[dict[str, Any]] = []
        for entry in raw_entries:
            rel_path = str(
                entry.get("rel_path") or entry.get("path") or entry.get("name") or ""
            ).lstrip("./")
            parts = [p for p in PurePosixPath(rel_path).parts if p not in ("", ".")]
            if not include_hidden and any(p.startswith(".") for p in parts):
                continue
            rel_depth = max(0, len(parts) - len(base_parts) - 1)
            if max_depth >= 0 and rel_depth > max_depth:
                continue
            kind = entry.get("kind") or ("dir" if entry.get("is_dir") else "file")
            size_bytes = entry.get("size_bytes") if "size_bytes" in entry else entry.get("size", 0)
            normalized.append(
                {
                    "name": entry.get("name") or (PurePosixPath(rel_path).name if rel_path else ""),
                    "rel_path": rel_path,
                    "kind": kind,
                    "size_bytes": int(size_bytes or 0),
                    "mtime": float(entry.get("mtime") or 0.0),
                }
            )
        return {"path": path, "entries": normalized}

    async def fs_stat(self, path: str) -> dict[str, Any]:
        self._ensure_alive()
        if hasattr(self._supervisor, "sandbox_fs_stat"):
            res = dict(await self._supervisor.sandbox_fs_stat(self.session_id, path) or {})
        else:
            res = dict(await self._call("sandbox.fs.stat", {"path": path}) or {})
        exists = bool(res.get("exists", False))
        kind = res.get("kind")
        if kind is None and exists:
            kind = "dir" if res.get("is_dir") else "file"
        size_bytes = res.get("size_bytes") if "size_bytes" in res else res.get("size", 0)
        return {
            "path": res.get("path") or path,
            "exists": exists,
            "kind": kind if exists else None,
            "size_bytes": int(size_bytes or 0),
            "mtime": float(res.get("mtime") or 0.0),
        }

    async def fs_read(
        self,
        path: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        max_bytes: int = MAX_READ_BYTES,
        encoding: str = "text",
    ) -> dict[str, Any]:
        self._ensure_alive()
        if hasattr(self._supervisor, "sandbox_fs_read"):
            raw = await self._supervisor.sandbox_fs_read(
                self.session_id, path, binary=(encoding == "binary")
            )
            if isinstance(raw, (bytes, bytearray)):
                res: dict[str, Any] = {
                    "path": path,
                    "encoding": "base64",
                    "content": base64.b64encode(bytes(raw)).decode("ascii"),
                }
            elif isinstance(raw, dict):
                res = dict(raw)
            else:
                res = {"path": path, "encoding": "utf-8", "content": str(raw)}
        else:
            res = dict(
                await self._call(
                    "sandbox.fs.read",
                    {
                        "path": path,
                        "binary": encoding == "binary",
                        "start_line": start_line,
                        "end_line": end_line,
                        "max_bytes": max_bytes,
                        "encoding": encoding,
                    },
                )
                or {}
            )
        if res.get("ok") is False:
            return res
        raw_content = res.get("content", "")
        wire_enc = str(res.get("encoding") or "utf-8").lower()
        if wire_enc == "base64":
            raw_bytes = base64.b64decode(str(raw_content).encode("ascii"))
        else:
            raw_bytes = str(raw_content).encode("utf-8", errors="replace")
        truncated = bool(res.get("truncated")) or len(raw_bytes) > max_bytes
        raw_bytes = raw_bytes[:max_bytes]
        if encoding == "binary":
            content = base64.b64encode(raw_bytes).decode("ascii")
            total_lines = 0
        else:
            text = raw_bytes.decode("utf-8", errors="replace")
            lines = text.splitlines(keepends=True)
            total_lines = int(res.get("total_lines") or len(lines))
            if (start_line is not None or end_line is not None) and "total_lines" not in res:
                s = max(1, int(start_line or 1))
                e = int(end_line) if end_line is not None else total_lines
                text = "".join(lines[s - 1 : e])
            content = text
        return {
            "ok": True,
            "path": res.get("path") or path,
            "content": content,
            "total_lines": total_lines,
            "truncated": truncated,
            "sha256": res.get("sha256") or hashlib.sha256(raw_bytes).hexdigest(),
        }

    async def fs_write(
        self, path: str, content: str | bytes, *, encoding: str = "text"
    ) -> dict[str, Any]:
        self._ensure_alive()
        self._ensure_writable()
        if isinstance(content, (bytes, bytearray)):
            raw_bytes = bytes(content)
            encoded = base64.b64encode(raw_bytes).decode("ascii")
            is_binary = True
        elif encoding == "binary":
            encoded = content
            raw_bytes = base64.b64decode(content.encode("ascii"))
            is_binary = True
        else:
            encoded = content
            raw_bytes = content.encode("utf-8")
            is_binary = False
        if hasattr(self._supervisor, "sandbox_fs_write"):
            res = dict(
                await self._supervisor.sandbox_fs_write(
                    self.session_id,
                    path,
                    raw_bytes if is_binary else content,
                    binary=is_binary,
                )
                or {}
            )
        else:
            res = dict(
                await self._call(
                    "sandbox.fs.write",
                    {"path": path, "content": encoded, "binary": is_binary},
                )
                or {}
            )
        return {
            "ok": res.get("ok", res.get("written", True)),
            "path": res.get("path") or path,
            "bytes_written": int(res.get("bytes_written", len(raw_bytes))),
        }

    async def fs_delete(self, path: str) -> dict[str, Any]:
        self._ensure_alive()
        self._ensure_writable()
        if hasattr(self._supervisor, "sandbox_fs_delete"):
            deleted = await self._supervisor.sandbox_fs_delete(self.session_id, path)
            return {"ok": bool(deleted), "path": path, "deleted": bool(deleted)}
        res = await self._call("sandbox.fs.delete", {"path": path})
        return dict(res or {"ok": True, "path": path, "deleted": True})

    async def fs_apply_patch(
        self, path: str, patch: str, *, encoding: str = "text"
    ) -> dict[str, Any]:
        self._ensure_writable()
        if self._supports_apply_patch:
            try:
                if hasattr(self._supervisor, "sandbox_fs_apply_patch"):
                    res = dict(
                        await self._supervisor.sandbox_fs_apply_patch(self.session_id, patch) or {}
                    )
                else:
                    res = dict(
                        await self._call(
                            "sandbox.fs.apply_patch",
                            {"path": path, "patch": patch, "encoding": encoding},
                        )
                        or {}
                    )
                file_paths = res.get("file_paths") or res.get("applied_files") or [path]
                return {
                    "ok": bool(res.get("ok", True)),
                    "output": str(res.get("output") or ""),
                    "error": res.get("error"),
                    "tool_name": "apply_patch",
                    "is_edit": True,
                    "file_paths": list(file_paths),
                }
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_apply_patch = False
        return await self._fallback_apply_patch(path, patch)

    async def _fallback_apply_patch(self, path: str, patch: str) -> dict[str, Any]:
        stat = await self.fs_stat(path)
        existed = bool(stat.get("exists"))
        original = ""
        if existed:
            rd = await self.fs_read(path)
            if rd.get("ok") is False:
                return {
                    "ok": False,
                    "error": rd.get("error") or f"unable to read {path}",
                    "exit_code": 1,
                    "tool_name": "apply_patch",
                    "is_edit": True,
                    "file_paths": [path],
                }
            original = str(rd.get("content") or "").replace("\r\n", "\n")

        _fp, hunks, no_trailing_nl = _parse_simple_patch(patch, original=original)
        new_text = original
        applied = 0
        for h in hunks:
            if h.old and h.old in new_text:
                new_text = new_text.replace(h.old, h.new, 1)
                applied += 1
            elif h.old == "" and new_text == "":
                new_text = h.new + (
                    "\n" if h.new and not h.new.endswith("\n") and not no_trailing_nl else ""
                )
                applied += 1

        if hunks and applied == 0:
            return {
                "ok": False,
                "error": "no patch hunks matched current file content",
                "exit_code": 1,
                "tool_name": "apply_patch",
                "is_edit": True,
                "file_paths": [path],
            }
        if not hunks:
            if not existed:
                new_text = patch
            else:
                return {
                    "ok": False,
                    "error": (
                        "unrecognized patch format: provide SEARCH/REPLACE blocks "
                        "or unified diff hunks (@@ ... @@)"
                    ),
                    "exit_code": 1,
                    "tool_name": "apply_patch",
                    "is_edit": True,
                    "file_paths": [path],
                }

        wr = await self.fs_write(path, new_text, encoding="text")
        if wr.get("ok") is False:
            return {
                "ok": False,
                "error": wr.get("error") or f"failed to write {path}",
                "exit_code": 1,
                "tool_name": "apply_patch",
                "is_edit": True,
                "file_paths": [path],
            }
        diff = "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{path}",
                tofile=f"b/{path}",
            )
        )
        return {
            "ok": True,
            "output": diff or f"patched {path} ({applied} hunk(s))",
            "tool_name": "apply_patch",
            "is_edit": True,
            "file_paths": [path],
        }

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
        if self._supports_grep:
            try:
                if hasattr(self._supervisor, "sandbox_fs_grep"):
                    raw_matches = await self._supervisor.sandbox_fs_grep(
                        self.session_id,
                        pattern,
                        path=path,
                        regex=regex,
                        max_matches=max_matches,
                    )
                    res: dict[str, Any] = {"matches": raw_matches}
                else:
                    res = dict(
                        await self._call(
                            "sandbox.fs.grep",
                            {
                                "pattern": pattern,
                                "path": path,
                                "include": include,
                                "ignore_case": ignore_case,
                                "max_matches": max_matches,
                                "regex": regex,
                            },
                        )
                        or {}
                    )
                if "matches" in res and "output" not in res:
                    raw_matches = res.get("matches") or []
                    filtered = []
                    for m in raw_matches:
                        fp = str(m.get("path") or m.get("file") or "")
                        if include and not fnmatch.fnmatch(PurePosixPath(fp).name, include):
                            continue
                        filtered.append((fp, int(m.get("line") or 0), str(m.get("text") or "")))
                        if len(filtered) >= max_matches:
                            break
                    rendered = "\n".join(f"{fp}:{ln}: {txt}" for fp, ln, txt in filtered)
                    return {
                        "ok": True,
                        "output": rendered,
                        "tool_name": "grep",
                        "file_paths": sorted({fp for fp, _, _ in filtered}),
                        "raw_stdout": str(len(filtered)),
                    }
                return res
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_grep = False
        return await self._fallback_grep(
            pattern,
            path=path,
            include=include,
            ignore_case=ignore_case,
            max_matches=max_matches,
            regex=regex,
        )

    async def _fallback_grep(
        self,
        pattern: str,
        *,
        path: str = ".",
        include: str | None = None,
        ignore_case: bool = False,
        max_matches: int = MAX_GREP_MATCHES,
        regex: bool = True,
    ) -> dict[str, Any]:
        flags = re.IGNORECASE if ignore_case else 0
        try:
            rx = re.compile(pattern if regex else re.escape(pattern), flags)
        except re.error as exc:
            return {"ok": False, "error": f"bad regex: {exc}", "exit_code": 2, "tool_name": "grep"}

        listing = await self.fs_list(path, include_hidden=False, max_depth=16)
        entries = listing.get("entries") or []
        matches: list[dict[str, Any]] = []
        for entry in entries:
            if entry.get("kind") != "file":
                continue
            rel_path = str(entry.get("rel_path") or entry.get("name") or "")
            parts = PurePosixPath(rel_path).parts
            if any(p in {".git", "node_modules", ".venv"} for p in parts):
                continue
            name = PurePosixPath(rel_path).name
            if include and not fnmatch.fnmatch(name, include):
                continue
            rd = await self.fs_read(rel_path, encoding="text")
            if rd.get("ok") is False:
                continue
            content = str(rd.get("content") or "")
            for lineno, line in enumerate(content.splitlines(), 1):
                if rx.search(line):
                    matches.append({"file": rel_path, "line": lineno, "text": line[:400]})
                    if len(matches) >= max_matches:
                        break
            if len(matches) >= max_matches:
                break

        rendered = "\n".join(f"{m['file']}:{m['line']}: {m['text']}" for m in matches)
        return {
            "ok": True,
            "output": rendered,
            "tool_name": "grep",
            "file_paths": sorted({m["file"] for m in matches}),
            "raw_stdout": str(len(matches)),
        }

    async def fs_glob(
        self, pattern: str, *, path: str = ".", max_results: int = 1000
    ) -> dict[str, Any]:
        if self._supports_glob:
            try:
                if hasattr(self._supervisor, "sandbox_fs_glob"):
                    raw_paths = await self._supervisor.sandbox_fs_glob(
                        self.session_id, pattern, path=path
                    )
                    res: dict[str, Any] = {"paths": raw_paths}
                else:
                    res = dict(
                        await self._call(
                            "sandbox.fs.glob",
                            {"pattern": pattern, "path": path, "max_results": max_results},
                        )
                        or {}
                    )
                if "paths" in res and "output" not in res:
                    paths = sorted(str(p) for p in (res.get("paths") or []))[:max_results]
                    return {
                        "ok": True,
                        "output": "\n".join(paths),
                        "tool_name": "glob",
                        "file_paths": paths,
                        "raw_stdout": str(len(paths)),
                    }
                return res
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_glob = False
        return await self._fallback_glob(pattern, path=path, max_results=max_results)

    async def _fallback_glob(
        self, pattern: str, *, path: str = ".", max_results: int = 1000
    ) -> dict[str, Any]:
        listing = await self.fs_list(path, include_hidden=True, max_depth=16)
        entries = listing.get("entries") or []
        base_prefix = path.strip("./")
        out: list[str] = []
        for entry in entries:
            rel_path = str(entry.get("rel_path") or entry.get("name") or "")
            rel_to_base = rel_path
            if base_prefix and rel_path.startswith(base_prefix + "/"):
                rel_to_base = rel_path[len(base_prefix) + 1 :]
            if _glob_match(rel_to_base, pattern):
                out.append(rel_path)
                if len(out) >= max_results:
                    break
        out.sort()
        return {
            "ok": True,
            "output": "\n".join(out),
            "tool_name": "glob",
            "file_paths": out,
            "raw_stdout": str(len(out)),
        }

    # -- git & checkpoints ------------------------------------------------
    async def git_status(self) -> dict[str, Any]:
        if hasattr(self._supervisor, "sandbox_git_status"):
            res = dict(await self._supervisor.sandbox_git_status(self.session_id) or {})
        else:
            res = dict(await self._call("sandbox.git.status", {}) or {})
        if not res:
            return {"git": False}
        if "git" not in res:
            res["git"] = True
        if "unstaged" not in res and "modified" in res:
            res["unstaged"] = list(res.get("modified") or [])
        res.setdefault("staged", [])
        res.setdefault("unstaged", [])
        res.setdefault("untracked", [])
        res.setdefault("checkpoints", [])
        return res

    async def git_diff(
        self,
        *,
        staged: bool = False,
        base_ref: str | None = None,
        target_ref: str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        if hasattr(self._supervisor, "sandbox_git_diff"):
            res = dict(
                await self._supervisor.sandbox_git_diff(
                    self.session_id, staged=staged, path=path, base=base_ref
                )
                or {}
            )
        else:
            res = dict(
                await self._call(
                    "sandbox.git.diff",
                    {
                        "staged": staged,
                        "base": base_ref,
                        "base_ref": base_ref,
                        "target_ref": target_ref,
                        "path": path,
                    },
                )
                or {}
            )
        diff = str(res.get("diff") or "")
        truncated = bool(res.get("truncated")) or len(diff) > 500_000
        if len(diff) > 500_000:
            diff = diff[:500_000]
        return {
            "diff": diff,
            "files": list(res.get("files") or []),
            "stats": res.get("stats") or {"files": list(res.get("files") or [])},
            "truncated": truncated,
            "git": res.get("git", True),
        }

    async def checkpoint_create(self, turn_id: str) -> str:
        if self._supports_native_checkpoint:
            try:
                if hasattr(self._supervisor, "sandbox_checkpoint_create"):
                    res = await self._supervisor.sandbox_checkpoint_create(self.session_id, turn_id)
                else:
                    res = await self._call("sandbox.checkpoint.create", {"turn_id": turn_id})
                if isinstance(res, dict):
                    return str(res.get("checkpoint_id") or res.get("ref") or "")
                return str(res or "")
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_native_checkpoint = False
        # Fallback: git write-tree checkpoint inside sandbox
        gst = await self.git_status()
        if not gst.get("git"):
            return ""
        idx = f".git/tobi-ckpt-{turn_id}.index"
        env = {"GIT_INDEX_FILE": idx}
        add = await self.exec(["git", "add", "-A"], env=env, timeout_s=30.0)
        if add.get("exit_code", 1) != 0:
            return ""
        wt = await self.exec(["git", "write-tree"], env=env, timeout_s=10.0)
        await self.exec(["git", "rm", "-rf", "--ignore-unmatch", idx])
        if wt.get("exit_code", 1) != 0:
            return ""
        tree = str(wt.get("stdout") or "").strip()
        if not tree:
            return ""
        ref = f"refs/tobi/checkpoints/{self.thread_id}/{turn_id}"
        upd = await self.exec(["git", "update-ref", ref, tree], timeout_s=10.0)
        if upd.get("exit_code", 1) != 0:
            return ""
        return ref

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        if self._supports_native_checkpoint:
            try:
                if hasattr(self._supervisor, "sandbox_checkpoint_restore"):
                    res = await self._supervisor.sandbox_checkpoint_restore(
                        self.session_id, checkpoint_id
                    )
                else:
                    res = await self._call(
                        "sandbox.checkpoint.restore", {"checkpoint_id": checkpoint_id}
                    )
                if isinstance(res, dict):
                    return bool(res.get("restored", True))
                return bool(res)
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_native_checkpoint = False
        rev = await self.exec(
            ["git", "rev-parse", "--verify", f"{checkpoint_id}^{{tree}}"], timeout_s=10.0
        )
        if rev.get("exit_code", 1) != 0:
            raise RpcError(CHECKPOINT_NOT_FOUND, f"checkpoint ref not found: {checkpoint_id}")
        tree = str(rev.get("stdout") or "").strip()
        rc = await self.exec(["git", "read-tree", "--reset", "-u", tree], timeout_s=20.0)
        if rc.get("exit_code", 1) != 0:
            raise RpcError(
                CHECKPOINT_NOT_FOUND, f"git read-tree failed: {rc.get('stderr', '')[:200]}"
            )
        return True

    # -- port forwarding --------------------------------------------------
    async def port_forward(
        self,
        *,
        remote_port: int,
        local_port: int | None = None,
        protocol: str = "http",
        label: str = "",
        public_preview: bool = False,
    ) -> dict[str, Any]:
        self._ensure_alive()
        r_port = _validate_port_number(remote_port, "remote_port")
        l_port = _validate_port_number(local_port, "local_port") if local_port is not None else None
        proto = str(protocol or "http").strip().lower() or "http"
        if proto not in _PORT_PROTOCOLS:
            raise RpcError(
                INVALID_PARAMS,
                f"Unsupported port protocol {proto!r}; expected http, https, or tcp",
            )
        try:
            if hasattr(self._supervisor, "sandbox_port_forward"):
                raw = await self._supervisor.sandbox_port_forward(
                    self.session_id,
                    remote_port=r_port,
                    local_port=l_port,
                    protocol=proto,
                    label=str(label or ""),
                    public_preview=bool(public_preview),
                )
            else:
                raw = await self._call(
                    "sandbox.port.forward",
                    {
                        "remote_port": r_port,
                        "local_port": l_port,
                        "protocol": proto,
                        "label": str(label or ""),
                        "public_preview": bool(public_preview),
                    },
                )
        except Exception as exc:
            if _is_method_unsupported(exc):
                self._supports_port_forward = False
                raise RpcError(
                    INVALID_PARAMS,
                    f"Sandbox backend {self.backend_id!r} does not support port forwarding",
                    {"backend_id": self.backend_id},
                ) from None
            raise
        self._supports_port_forward = True
        raw_dict = dict(raw or {})
        try:
            return _normalize_port_forward_info(raw_dict)
        except Exception:
            fid = str(raw_dict.get("forward_id") or "").strip()
            if fid:
                with contextlib.suppress(Exception):
                    await self.port_unforward(fid)
            raise

    async def port_unforward(self, forward_id: str) -> bool:
        fid = str(forward_id or "").strip()
        if not fid:
            raise RpcError(INVALID_PARAMS, "forward_id is required")
        try:
            if hasattr(self._supervisor, "sandbox_port_unforward"):
                res = await self._supervisor.sandbox_port_unforward(self.session_id, fid)
                return bool(res)
            res = await self._call("sandbox.port.unforward", {"forward_id": fid})
            if isinstance(res, dict):
                return bool(res.get("unforwarded", False))
            return bool(res)
        except Exception as exc:
            if _is_method_unsupported(exc):
                raise RpcError(
                    INVALID_PARAMS,
                    f"Sandbox backend {self.backend_id!r} does not support port forwarding",
                    {"backend_id": self.backend_id},
                ) from None
            raise

    async def port_list(self) -> list[dict[str, Any]]:
        try:
            if hasattr(self._supervisor, "sandbox_port_list"):
                raw_ports = await self._supervisor.sandbox_port_list(self.session_id)
            else:
                res = await self._call("sandbox.port.list", {})
                raw_ports = (res or {}).get("ports") or []
        except Exception as exc:
            if _is_method_unsupported(exc):
                return []
            raise
        return [_normalize_port_forward_info(dict(p or {})) for p in (raw_ports or [])]

    # -- Real-time workspace file sync ------------------------------------
    def set_sync_update_callback(self, cb: Any) -> None:
        self._sync_update_cb = cb
        if self._sync_engine is not None:
            self._sync_engine.set_on_update(cb)

    def _get_or_create_sync_engine(self) -> Any:
        if self._sync_engine is None:
            from .file_sync import WorkspaceFileSyncEngine

            self._sync_engine = WorkspaceFileSyncEngine(self, on_update=self._sync_update_cb)
        return self._sync_engine

    def _normalize_sync_status(self, raw: dict[str, Any], *, engine: str) -> dict[str, Any]:
        from tobi_core.types import FileSyncStatus

        data = dict(raw or {})
        data.setdefault("session_id", self.session_id)
        data.setdefault("thread_id", self.thread_id)
        data.setdefault("backend_id", self.backend_id)
        data.setdefault("engine", engine)
        data.setdefault("local_path", self.workspace_root)
        return FileSyncStatus.model_validate(data).model_dump()

    async def sync_start(
        self,
        *,
        local_path: str | None = None,
        remote_path: str = ".",
        direction: str = "bidirectional",
        watch: bool = True,
        ignore: list[str] | None = None,
        delete: bool = False,
        interval_ms: int = 1000,
        conflict: str = "newer",
        concurrency: int | None = None,
    ) -> dict[str, Any]:
        self._ensure_alive()
        if self._supports_native_file_sync:
            payload: dict[str, Any] = {
                "local_path": local_path or self.workspace_root,
                "remote_path": remote_path,
                "direction": direction,
                "watch": bool(watch),
                "ignore": list(ignore) if ignore is not None else [],
                "delete": bool(delete),
                "interval_ms": int(interval_ms),
                "conflict": conflict,
            }
            try:
                if hasattr(self._supervisor, "sandbox_sync_start"):
                    raw = await self._supervisor.sandbox_sync_start(self.session_id, **payload)
                else:
                    raw = await self._call("sandbox.sync.start", payload)
                return self._normalize_sync_status(dict(raw or {}), engine="native")
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_native_file_sync = False

        if self.fs_mode != "proxied":
            raise RpcError(
                INVALID_PARAMS,
                f"Sandbox backend {self.backend_id!r} does not support file sync",
                {"backend_id": self.backend_id},
            )
        engine = self._get_or_create_sync_engine()
        return await engine.start(
            local_path=local_path,
            remote_path=remote_path,
            direction=direction,
            watch=watch,
            ignore=ignore,
            delete=delete,
            interval_ms=interval_ms,
            conflict=conflict,
            concurrency=concurrency,
        )

    async def sync_stop(self, sync_id: str | None = None) -> bool:
        stopped_core = False
        if self._sync_engine is not None:
            stopped_core = await self._sync_engine.stop()
        if self._supports_native_file_sync:
            try:
                if hasattr(self._supervisor, "sandbox_sync_stop"):
                    res = await self._supervisor.sandbox_sync_stop(self.session_id, sync_id=sync_id)
                    return bool(res) or stopped_core
                res = await self._call("sandbox.sync.stop", {"sync_id": sync_id})
                if isinstance(res, dict):
                    return bool(res.get("stopped", False)) or stopped_core
                return bool(res) or stopped_core
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_native_file_sync = False
        return stopped_core

    async def sync_now(
        self,
        sync_id: str | None = None,
        *,
        direction: str | None = None,
        concurrency: int | None = None,
    ) -> dict[str, Any]:
        self._ensure_alive()
        if self._supports_native_file_sync and self._sync_engine is None:
            try:
                if hasattr(self._supervisor, "sandbox_sync_now"):
                    raw = await self._supervisor.sandbox_sync_now(
                        self.session_id, sync_id=sync_id, direction=direction
                    )
                else:
                    raw = await self._call(
                        "sandbox.sync.now", {"sync_id": sync_id, "direction": direction}
                    )
                return self._normalize_sync_status(dict(raw or {}), engine="native")
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_native_file_sync = False

        if self.fs_mode != "proxied":
            raise RpcError(
                INVALID_PARAMS,
                f"Sandbox backend {self.backend_id!r} does not support file sync",
                {"backend_id": self.backend_id},
            )
        engine = self._get_or_create_sync_engine()
        return await engine.sync_now(direction=direction, concurrency=concurrency)

    async def sync_status(self) -> dict[str, Any]:
        if self._sync_engine is not None:
            return self._sync_engine.status_dict()
        if self._supports_native_file_sync:
            try:
                if hasattr(self._supervisor, "sandbox_sync_status"):
                    raw = await self._supervisor.sandbox_sync_status(self.session_id)
                else:
                    raw = await self._call("sandbox.sync.status", {})
                return self._normalize_sync_status(dict(raw or {}), engine="native")
            except Exception as exc:
                if not _is_method_unsupported(exc):
                    raise
                self._supports_native_file_sync = False
        engine_name = "native" if self._supports_native_file_sync else "core_fallback"
        return self._normalize_sync_status({"state": "idle"}, engine=engine_name)

    # -- Optional Scale API forwarding (docs/ENVIRONMENT.md §5) --------------
    def _scale_capability_enabled(self, capability: str) -> bool:
        caps = getattr(self.info, "capabilities", None)
        return bool(getattr(caps, capability, getattr(self.info, capability, False)))

    async def _scale_session_call(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        capability: str,
        worker_method: str,
    ) -> dict[str, Any]:
        if not self._scale_capability_enabled(capability):
            raise _scale_unsupported(self.backend_id, capability, worker_method)
        try:
            raw = await self._call(method, payload)
        except Exception as exc:
            if _scale_error_is_unsupported(exc):
                raise _scale_unsupported(self.backend_id, capability, worker_method) from exc
            raise
        return _as_mapping(raw)

    async def snapshot_save(self, name: str, *, include_tier2: bool = True) -> dict[str, Any]:
        data = await self._scale_session_call(
            "sandbox.snapshot.save",
            {
                "thread_id": self.thread_id,
                "workspace_root": self.workspace_root,
                "name": name,
                "include_tier2": bool(include_tier2),
            },
            capability="supports_snapshots",
            worker_method="snapshot_save",
        )
        out: dict[str, Any] = {
            "snapshot_id": str(data.get("snapshot_id") or ""),
            "name": str(data.get("name") or name),
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "thread_id": str(data.get("thread_id") or self.thread_id),
            "created_at": data.get("created_at"),
            "env_hash": data.get("env_hash"),
            "includes_tier2": bool(data.get("includes_tier2", include_tier2)),
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def artifact_export(
        self,
        *,
        paths: list[str] | None = None,
        destination: str = "host",
    ) -> dict[str, Any]:
        data = await self._scale_session_call(
            "sandbox.artifact.export",
            {
                "thread_id": self.thread_id,
                "workspace_root": self.workspace_root,
                "paths": list(paths) if paths is not None else None,
                "destination": destination,
            },
            capability="supports_artifact_relay",
            worker_method="artifact_export",
        )
        files = [dict(f) for f in (data.get("files") or []) if isinstance(f, dict)]
        total = data.get("total_bytes")
        if total is None:
            total = sum(int(f.get("size_bytes") or 0) for f in files)
        out: dict[str, Any] = {
            "thread_id": str(data.get("thread_id") or self.thread_id),
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "destination": str(data.get("destination") or destination),
            "files": files,
            "total_bytes": int(total or 0),
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def artifact_import(
        self,
        relay_id: str,
        *,
        paths: list[str] | None = None,
    ) -> dict[str, Any]:
        data = await self._scale_session_call(
            "sandbox.artifact.import",
            {
                "thread_id": self.thread_id,
                "workspace_root": self.workspace_root,
                "relay_id": relay_id,
                "paths": list(paths) if paths is not None else None,
            },
            capability="supports_artifact_relay",
            worker_method="artifact_import",
        )
        imported = data.get("paths") or []
        out: dict[str, Any] = {
            "thread_id": str(data.get("thread_id") or self.thread_id),
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "relay_id": str(data.get("relay_id") or relay_id),
            "files_imported": int(data.get("files_imported") or len(imported) or 0),
            "bytes_imported": int(data.get("bytes_imported") or 0),
            "paths": [str(p) for p in imported],
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    # -- Optional interactive PTY forwarding ---------------------------------
    @property
    def supports_pty(self) -> bool:
        return bool(self._supports_pty)

    async def pty_open(
        self,
        *,
        cols: int = 80,
        rows: int = 24,
        cwd: str | None = None,
        shell: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self._ensure_alive()
        payload: dict[str, Any] = {"cols": int(cols), "rows": int(rows)}
        if cwd:
            payload["cwd"] = cwd
        if shell:
            payload["shell"] = shell
        if env:
            payload["env"] = dict(env)
        res = await self._call("sandbox.pty.open", payload)
        return dict(res or {})

    async def pty_write(self, pty_id: str, data: str) -> None:
        self._ensure_alive()
        await self._call("sandbox.pty.write", {"pty_id": pty_id, "data": data})

    async def pty_resize(self, pty_id: str, cols: int, rows: int) -> None:
        self._ensure_alive()
        await self._call(
            "sandbox.pty.resize", {"pty_id": pty_id, "cols": int(cols), "rows": int(rows)}
        )

    async def pty_close(self, pty_id: str) -> bool:
        if self._invalidated_reason is not None:
            return False
        res = await self._call("sandbox.pty.close", {"pty_id": pty_id})
        return bool((res or {}).get("ok", True))


class ProxiedSandboxBackend(SandboxBackendProto):
    """``SandboxBackend`` bridging a Stable Tier sandbox plugin in ``PluginHostSupervisor``."""

    def __init__(self, *, supervisor: Any, info: SandboxBackendInfo) -> None:
        self._supervisor = supervisor
        self.backend_id = info.backend_id
        self.info = info

    # -- Scale API forwarding (docs/ENVIRONMENT.md §5) ----------------------
    def _scale_capability_enabled(self, capability: str) -> bool:
        caps = getattr(self.info, "capabilities", None)
        return bool(getattr(caps, capability, getattr(self.info, capability, False)))

    async def _scale_proxy_call(
        self,
        *,
        proxy_name: str,
        method: str,
        payload: dict[str, Any],
        capability: str,
        worker_method: str,
    ) -> Any:
        if not self._scale_capability_enabled(capability):
            raise _scale_unsupported(self.backend_id, capability, worker_method)
        fn = getattr(self._supervisor, proxy_name, None)
        try:
            if callable(fn):
                raw = fn(self.backend_id, **payload)
            elif hasattr(self._supervisor, "call") and callable(self._supervisor.call):
                raw = self._supervisor.call(method, {"backend_id": self.backend_id, **payload})
            elif hasattr(self._supervisor, "request") and callable(self._supervisor.request):
                raw = self._supervisor.request(
                    method,
                    {"backend_id": self.backend_id, **payload},
                    plugin_id=self.info.plugin_id or "",
                )
            else:
                raise RpcError(
                    PLUGIN_HOST_UNAVAILABLE,
                    "PluginHostSupervisor does not expose scale proxy methods or call/request",
                )
            if inspect.isawaitable(raw):
                raw = await raw
        except Exception as exc:
            if _scale_error_is_unsupported(exc):
                raise _scale_unsupported(self.backend_id, capability, worker_method) from exc
            raise
        return raw

    async def env_build(
        self,
        workspace_root: str,
        env_hash: str,
        contract: dict[str, Any] | None = None,
        *,
        config: dict[str, Any] | None = None,
        force: bool = False,
        on_log: Any = None,
    ) -> dict[str, Any]:
        self._require_scale_capability("supports_env_build", "env_build")
        request_id = uuid.uuid4().hex
        streamed = False

        def _forward(line: str) -> None:
            nonlocal streamed
            streamed = True
            on_log(line)

        unregister = None
        if callable(on_log):
            register = getattr(self._supervisor, "add_progress_listener", None)
            if callable(register):
                with contextlib.suppress(Exception):
                    unregister = register(
                        request_id=request_id,
                        plugin_id=self.info.plugin_id or "",
                        callback=_forward,
                    )
        try:
            raw = await self._scale_proxy_call(
                proxy_name="sandbox_env_build",
                method="sandbox.env.build",
                payload={
                    "workspace_root": workspace_root,
                    "env_hash": str(env_hash),
                    "contract": dict(contract or {}),
                    "config": dict(config or {}),
                    "force": bool(force),
                    "request_id": request_id,
                },
                capability="supports_env_build",
                worker_method="env_build",
            )
        finally:
            if callable(unregister):
                with contextlib.suppress(Exception):
                    unregister()
        data = _as_mapping(raw)
        out: dict[str, Any] = {
            "workspace_root": workspace_root,
            "backend_id": self.backend_id,
            "env_hash": str(data.get("env_hash") or env_hash),
            "ok": bool(data.get("ok", not data.get("error"))),
            "image_ref": data.get("image_ref"),
            "logs": str(data.get("logs") or ""),
            "gc_removed": [str(x) for x in (data.get("gc_removed") or [])],
        }
        for key, value in data.items():
            out.setdefault(key, value)
        if not streamed and callable(on_log) and out["logs"]:
            for line in out["logs"].splitlines():
                on_log(line)
        return out

    def _require_scale_capability(self, capability: str, method: str) -> None:
        if not self._scale_capability_enabled(capability):
            raise _scale_unsupported(self.backend_id, capability, method)

    async def env_gc(
        self,
        workspace_root: str | None = None,
        env_hash: str | None = None,
        *,
        config: dict[str, Any] | None = None,
        prune_orphans: bool = True,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_env_gc",
            method="sandbox.env.gc",
            payload={
                "workspace_root": workspace_root,
                "env_hash": env_hash,
                "config": dict(config or {}),
                "prune_orphans": bool(prune_orphans),
            },
            capability="supports_env_build",
            worker_method="env_gc",
        )
        data = _as_mapping(raw)
        return {
            "removed_images": [str(x) for x in (data.get("removed_images") or [])],
            "removed_containers": [str(x) for x in (data.get("removed_containers") or [])],
            "removed_volumes": [str(x) for x in (data.get("removed_volumes") or [])],
            "skipped": [str(x) for x in (data.get("skipped") or [])],
        }

    async def snapshot_list(
        self,
        workspace_root: str | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_snapshot_list",
            method="sandbox.snapshot.list",
            payload={"workspace_root": workspace_root, "config": dict(config or {})},
            capability="supports_snapshots",
            worker_method="snapshot_list",
        )
        if isinstance(raw, (list, tuple)):
            snapshots = [dict(item) for item in raw if isinstance(item, dict)]
        else:
            data = _as_mapping(raw)
            snapshots = [
                dict(item) for item in (data.get("snapshots") or []) if isinstance(item, dict)
            ]
        return {"backend_id": self.backend_id, "snapshots": snapshots}

    async def snapshot_save(
        self,
        thread_id: str,
        workspace_root: str,
        name: str,
        *,
        include_tier2: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_snapshot_save",
            method="sandbox.snapshot.save",
            payload={
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "name": name,
                "include_tier2": bool(include_tier2),
                "config": dict(config or {}),
            },
            capability="supports_snapshots",
            worker_method="snapshot_save",
        )
        data = _as_mapping(raw)
        out: dict[str, Any] = {
            "snapshot_id": str(data.get("snapshot_id") or ""),
            "name": str(data.get("name") or name),
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "thread_id": str(data.get("thread_id") or thread_id),
            "created_at": data.get("created_at"),
            "env_hash": data.get("env_hash"),
            "includes_tier2": bool(data.get("includes_tier2", include_tier2)),
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def snapshot_delete(
        self,
        snapshot_id: str,
        *,
        config: dict[str, Any] | None = None,
    ) -> bool:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_snapshot_delete",
            method="sandbox.snapshot.delete",
            payload={"snapshot_id": snapshot_id, "config": dict(config or {})},
            capability="supports_snapshots",
            worker_method="snapshot_delete",
        )
        if isinstance(raw, dict):
            return bool(raw.get("deleted", raw))
        return bool(raw)

    async def fork(
        self,
        source_thread_id: str | None = None,
        snapshot_id: str | None = None,
        count: int = 1,
        workspace_mode: str = "worktree",
        relay_artifacts: bool = False,
        *,
        workspace_root: str = "",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_fork",
            method="sandbox.fork",
            payload={
                "source_thread_id": source_thread_id,
                "snapshot_id": snapshot_id,
                "count": int(count),
                "workspace_mode": workspace_mode,
                "relay_artifacts": bool(relay_artifacts),
                "workspace_root": workspace_root,
                "config": dict(config or {}),
            },
            capability="supports_fork",
            worker_method="fork",
        )
        data = _as_mapping(raw)
        instances = [dict(i) for i in (data.get("instances") or []) if isinstance(i, dict)]
        out: dict[str, Any] = {
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "count": int(data.get("count") or count),
            "workspace_mode": str(data.get("workspace_mode") or workspace_mode),
            "instances": instances,
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def artifact_export(
        self,
        thread_id: str,
        workspace_root: str,
        *,
        paths: list[str] | None = None,
        destination: str = "host",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_artifact_export",
            method="sandbox.artifact.export",
            payload={
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "paths": list(paths) if paths is not None else None,
                "destination": destination,
                "config": dict(config or {}),
            },
            capability="supports_artifact_relay",
            worker_method="artifact_export",
        )
        data = _as_mapping(raw)
        files = [dict(f) for f in (data.get("files") or []) if isinstance(f, dict)]
        total = data.get("total_bytes")
        if total is None:
            total = sum(int(f.get("size_bytes") or 0) for f in files)
        out: dict[str, Any] = {
            "thread_id": str(data.get("thread_id") or thread_id),
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "destination": str(data.get("destination") or destination),
            "files": files,
            "total_bytes": int(total or 0),
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def artifact_import(
        self,
        thread_id: str,
        workspace_root: str,
        relay_id: str = "",
        *,
        paths: list[str] | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_artifact_import",
            method="sandbox.artifact.import",
            payload={
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "relay_id": relay_id,
                "paths": list(paths) if paths is not None else None,
                "config": dict(config or {}),
            },
            capability="supports_artifact_relay",
            worker_method="artifact_import",
        )
        data = _as_mapping(raw)
        imported = data.get("paths") or []
        out: dict[str, Any] = {
            "thread_id": str(data.get("thread_id") or thread_id),
            "backend_id": str(data.get("backend_id") or self.backend_id),
            "relay_id": str(data.get("relay_id") or relay_id),
            "files_imported": int(data.get("files_imported") or len(imported) or 0),
            "bytes_imported": int(data.get("bytes_imported") or 0),
            "paths": [str(p) for p in imported],
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def packages_list(
        self,
        workspace_root: str,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_packages_list",
            method="sandbox.packages.list",
            payload={"workspace_root": workspace_root, "config": dict(config or {})},
            capability="supports_env_build",
            worker_method="packages_list",
        )
        data = _as_mapping(raw)
        out: dict[str, Any] = {
            "workspace_root": workspace_root,
            "backend_id": self.backend_id,
            "managers": [dict(m) for m in (data.get("managers") or []) if isinstance(m, dict)],
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def packages_mutate(
        self,
        workspace_root: str,
        manager: str,
        action: str,
        packages: list[str],
        *,
        dev: bool = False,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = await self._scale_proxy_call(
            proxy_name="sandbox_packages_mutate",
            method="sandbox.packages.mutate",
            payload={
                "workspace_root": workspace_root,
                "manager": manager,
                "action": action,
                "packages": list(packages or []),
                "dev": bool(dev),
                "config": dict(config or {}),
            },
            capability="supports_env_build",
            worker_method="packages_mutate",
        )
        data = _as_mapping(raw)
        ok = bool(data.get("ok", not data.get("error")))
        out: dict[str, Any] = {
            "workspace_root": workspace_root,
            "backend_id": self.backend_id,
            "manager": manager,
            "action": action,
            "ok": ok,
            "changed": [str(x) for x in (data.get("changed") or [])],
            "lockfiles": [str(x) for x in (data.get("lockfiles") or [])],
            "logs": str(data.get("logs") or ""),
        }
        if data.get("error"):
            out["error"] = str(data["error"])
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def create_session(
        self,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy,
        config: dict[str, Any] | None = None,
    ) -> ProxiedSandboxSession:
        if hasattr(self._supervisor, "sandbox_session_create"):
            raw = await self._supervisor.sandbox_session_create(
                self.backend_id,
                thread_id=thread_id,
                workspace_root=workspace_root,
                policy=policy,
                config=config or {},
            )
        else:
            payload = {
                "backend_id": self.backend_id,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "policy": policy,
                "config": config or {},
            }
            plugin_id = self.info.plugin_id or ""
            if hasattr(self._supervisor, "call") and callable(self._supervisor.call):
                raw = self._supervisor.call("sandbox.session.create", payload)
            elif hasattr(self._supervisor, "request") and callable(self._supervisor.request):
                raw = self._supervisor.request(
                    "sandbox.session.create", payload, plugin_id=plugin_id
                )
            else:
                raise RpcError(
                    PLUGIN_HOST_UNAVAILABLE,
                    "PluginHostSupervisor does not expose sandbox_session_create/call/request",
                )
            if inspect.isawaitable(raw):
                raw = await raw
        data = dict(raw or {})
        session_id = str(data.get("session_id") or _uid("sbx"))
        state = data.get("state") or "ready"
        workspace_handle = data.get("workspace_handle")
        return ProxiedSandboxSession(
            supervisor=self._supervisor,
            info=self.info,
            session_id=session_id,
            thread_id=thread_id,
            workspace_root=workspace_root,
            policy=policy,
            workspace_handle=workspace_handle,
            state=state,
            supports_apply_patch=data.get("supports_apply_patch"),
            supports_grep=data.get("supports_grep"),
            supports_glob=data.get("supports_glob"),
            supports_port_forward=data.get("supports_port_forward"),
            supports_file_sync=data.get("supports_file_sync"),
            supports_pty=data.get("supports_pty"),
        )
