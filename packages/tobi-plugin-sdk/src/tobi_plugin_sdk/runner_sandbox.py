"""SandboxBackend/SandboxSession RPC proxy handlers for PluginHostWorker."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

from .protocol import (
    METHOD_NOT_FOUND,
    SANDBOX_BACKEND_NOT_FOUND,
    ProtocolError,
    SandboxBackendTargetsParams,
    SandboxCheckpointCreateParams,
    SandboxCheckpointRestoreParams,
    SandboxCreateParams,
    SandboxExecCancelParams,
    SandboxExecStartParams,
    SandboxFsParams,
    SandboxGitDiffParams,
    SandboxPortForwardParams,
    SandboxPortUnforwardParams,
    SandboxPtyCloseParams,
    SandboxPtyOpenParams,
    SandboxPtyResizeParams,
    SandboxPtyWriteParams,
    SandboxSessionIdParams,
    SandboxSyncNowParams,
    SandboxSyncStartParams,
    SandboxSyncStopParams,
)
from .sandbox import (
    ExecRequest,
    FileSyncRequest,
    PortForwardRequest,
    PtyOpenRequest,
    SandboxSession,
    SessionCreateRequest,
)


@dataclass
class _ActiveSession:
    session_id: str
    plugin_id: str
    backend_id: str
    session: SandboxSession


class SandboxWorkerMixin:
    """Mixin implementing ``sandbox.*`` JSON-RPC handlers for ``PluginHostWorker``."""

    # -- Sandbox dispatch ----------------------------------------------------

    async def _sandbox_backend_targets(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxBackendTargetsParams.model_validate(params)
        entry = self._backends.get(req.backend_id)
        if entry is None:
            raise ProtocolError(
                SANDBOX_BACKEND_NOT_FOUND,
                f"Unknown sandbox backend: {req.backend_id!r}",
            )
        _plugin_id, backend = entry
        caps = backend.capabilities()
        if not caps.supports_targets:
            return {
                "backend_id": req.backend_id,
                "supports_targets": False,
                "targets": [],
            }
        raw_targets = await backend.list_targets(workspace_root=req.workspace_root)
        targets: list[dict[str, Any]] = []
        for item in raw_targets or []:
            if hasattr(item, "model_dump"):
                targets.append(item.model_dump())
            elif isinstance(item, dict):
                targets.append(dict(item))
        return {
            "backend_id": req.backend_id,
            "supports_targets": True,
            "targets": targets,
        }

    async def _sandbox_session_create(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxCreateParams.model_validate(params)
        entry = self._backends.get(req.backend_id)
        if entry is None:
            raise ProtocolError(
                SANDBOX_BACKEND_NOT_FOUND,
                f"Unknown sandbox backend: {req.backend_id!r}",
            )
        plugin_id, backend = entry
        loaded = self._resolve_plugin(plugin_id)
        create_req = SessionCreateRequest(
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            policy=req.policy,  # type: ignore[arg-type]
            config=req.config,
        )
        session = await backend.create_session(create_req)
        session.backend_id = req.backend_id
        session.host = loaded.host
        if not getattr(session, "session_id", ""):
            session.session_id = f"{req.backend_id}:{req.thread_id}"
        self._sessions[session.session_id] = _ActiveSession(
            session_id=session.session_id,
            plugin_id=plugin_id,
            backend_id=req.backend_id,
            session=session,
        )
        info = await session.status()
        caps = session.detected_fs_capabilities()
        data = info.model_dump()
        data.update(caps)
        return data

    async def _sandbox_session_status(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        info = await act.session.status()
        data = info.model_dump()
        data.update(act.session.detected_fs_capabilities())
        return data

    async def _sandbox_session_suspend(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        return (await act.session.suspend()).model_dump()

    async def _sandbox_session_resume(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        return (await act.session.resume()).model_dump()

    async def _destroy_active_session(self, session: SandboxSession) -> None:
        """Best-effort close active port forwards before destroying a sandbox session."""
        if type(session).port_unforward is not SandboxSession.port_unforward:
            try:
                active_ports = await session.port_list()
            except Exception:  # noqa: BLE001
                active_ports = []
            for p in active_ports:
                try:
                    await session.port_unforward(p.forward_id)
                except Exception:  # noqa: BLE001
                    pass
        if type(session).sync_stop is not SandboxSession.sync_stop:
            try:
                await session.sync_stop()
            except Exception:  # noqa: BLE001
                pass
        await session.destroy()

    async def _sandbox_session_destroy(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._sessions.pop(req.session_id, None)
        if act is not None:
            await self._destroy_active_session(act.session)
        return {"session_id": req.session_id, "destroyed": True}

    async def _sandbox_exec_start(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxExecStartParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        exec_req = ExecRequest(
            exec_id=req.exec_id,
            command=req.command,
            argv=req.argv,
            cwd=req.cwd,
            env=req.env,
            timeout_s=req.timeout_s,
            stream=req.stream,
        )
        res = await act.session.exec(exec_req)
        return res.model_dump()

    async def _sandbox_exec_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxExecCancelParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        cancelled = await act.session.cancel(req.exec_id)
        return {"session_id": req.session_id, "exec_id": req.exec_id, "cancelled": bool(cancelled)}

    async def _sandbox_fs_list(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        entries = await act.session.fs_list(req.path)
        return {"entries": [e.model_dump() for e in entries]}

    async def _sandbox_fs_stat(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        st = await act.session.fs_stat(req.path)
        return st.model_dump()

    async def _sandbox_fs_read(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        data = await act.session.fs_read(req.path, binary=req.binary)
        if isinstance(data, (bytes, bytearray)):
            return {
                "path": req.path,
                "encoding": "base64",
                "content": base64.b64encode(bytes(data)).decode("ascii"),
            }
        return {"path": req.path, "encoding": "utf-8", "content": data}

    async def _sandbox_fs_write(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        payload: bytes | str = (
            base64.b64decode(req.content.encode("ascii")) if req.binary else req.content
        )
        await act.session.fs_write(req.path, payload)
        return {"path": req.path, "written": True}

    async def _sandbox_fs_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        deleted = await act.session.fs_delete(req.path)
        return {"path": req.path, "deleted": bool(deleted)}

    async def _sandbox_fs_apply_patch(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).fs_apply_patch is SandboxSession.fs_apply_patch:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "fs_apply_patch not implemented by sandbox",
                {"capability": "apply_patch", "fallback_supported": True},
            )
        res = await act.session.fs_apply_patch(req.patch)
        return res.model_dump()

    async def _sandbox_fs_grep(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).fs_grep is SandboxSession.fs_grep:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "fs_grep not implemented by sandbox",
                {"capability": "grep", "fallback_supported": True},
            )
        matches = await act.session.fs_grep(
            req.pattern, req.path, regex=req.regex, max_matches=req.max_matches
        )
        return {"matches": [m.model_dump() for m in matches]}

    async def _sandbox_fs_glob(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxFsParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).fs_glob is SandboxSession.fs_glob:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "fs_glob not implemented by sandbox",
                {"capability": "glob", "fallback_supported": True},
            )
        paths = await act.session.fs_glob(req.pattern, req.path)
        return {"paths": list(paths)}

    async def _sandbox_git_status(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        return (await act.session.git_status()).model_dump()

    async def _sandbox_git_diff(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxGitDiffParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        return (
            await act.session.git_diff(staged=req.staged, path=req.path, base=req.base)
        ).model_dump()

    async def _sandbox_checkpoint_create(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxCheckpointCreateParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        return (await act.session.checkpoint_create(req.turn_id)).model_dump()

    async def _sandbox_checkpoint_restore(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxCheckpointRestoreParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        restored = await act.session.checkpoint_restore(req.checkpoint_id)
        return {"checkpoint_id": req.checkpoint_id, "restored": bool(restored)}

    async def _sandbox_port_forward(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPortForwardParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).port_forward is SandboxSession.port_forward:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "port_forward not implemented by sandbox",
                {"capability": "port_forward"},
            )
        fwd_req = PortForwardRequest(
            remote_port=req.remote_port,
            local_port=req.local_port,
            protocol=req.protocol,  # type: ignore[arg-type]
            label=req.label,
            public_preview=req.public_preview,
        )
        info = await act.session.port_forward(fwd_req)
        return info.model_dump()

    async def _sandbox_port_unforward(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPortUnforwardParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).port_unforward is SandboxSession.port_unforward:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "port_unforward not implemented by sandbox",
                {"capability": "port_forward"},
            )
        ok = await act.session.port_unforward(req.forward_id)
        return {"forward_id": req.forward_id, "unforwarded": bool(ok)}

    async def _sandbox_port_list(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        ports = await act.session.port_list()
        return {"ports": [p.model_dump() for p in ports]}

    async def _sandbox_sync_start(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSyncStartParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).sync_start is SandboxSession.sync_start:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "sync_start not implemented by sandbox",
                {"capability": "file_sync", "fallback_supported": True},
            )
        sync_req = FileSyncRequest(
            local_path=req.local_path,
            remote_path=req.remote_path,
            direction=req.direction,  # type: ignore[arg-type]
            watch=req.watch,
            ignore=list(req.ignore),
            delete=req.delete,
            interval_ms=req.interval_ms,
            conflict=req.conflict,  # type: ignore[arg-type]
        )
        status = await act.session.sync_start(sync_req)
        return status.model_dump()

    async def _sandbox_sync_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSyncStopParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).sync_stop is SandboxSession.sync_stop:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "sync_stop not implemented by sandbox",
                {"capability": "file_sync", "fallback_supported": True},
            )
        stopped = await act.session.sync_stop(req.sync_id)
        return {"sync_id": req.sync_id or "", "stopped": bool(stopped)}

    async def _sandbox_sync_now(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSyncNowParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).sync_now is SandboxSession.sync_now:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "sync_now not implemented by sandbox",
                {"capability": "file_sync", "fallback_supported": True},
            )
        status = await act.session.sync_now(
            req.sync_id,
            direction=req.direction,  # type: ignore[arg-type]
        )
        return status.model_dump()

    async def _sandbox_sync_status(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSessionIdParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        status = await act.session.sync_status()
        return status.model_dump()

    async def _sandbox_pty_open(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPtyOpenParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).pty_open is SandboxSession.pty_open:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "pty_open not implemented by sandbox",
                {"capability": "pty"},
            )
        pty_req = PtyOpenRequest(
            cols=req.cols,
            rows=req.rows,
            cwd=req.cwd,
            shell=req.shell,
            env=dict(req.env),
        )
        info = await act.session.pty_open(pty_req)
        return info.model_dump()

    async def _sandbox_pty_write(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPtyWriteParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).pty_write is SandboxSession.pty_write:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "pty_write not implemented by sandbox",
                {"capability": "pty"},
            )
        await act.session.pty_write(req.pty_id, req.data)
        return {"ok": True}

    async def _sandbox_pty_resize(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPtyResizeParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).pty_resize is SandboxSession.pty_resize:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "pty_resize not implemented by sandbox",
                {"capability": "pty"},
            )
        await act.session.pty_resize(req.pty_id, req.cols, req.rows)
        return {"ok": True}

    async def _sandbox_pty_close(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPtyCloseParams.model_validate(params)
        act = self._resolve_session(req.session_id)
        if type(act.session).pty_close is SandboxSession.pty_close:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                "pty_close not implemented by sandbox",
                {"capability": "pty"},
            )
        closed = await act.session.pty_close(req.pty_id)
        return {"ok": bool(closed)}
