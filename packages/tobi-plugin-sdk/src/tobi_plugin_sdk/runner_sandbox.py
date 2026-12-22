"""SandboxBackend/SandboxSession RPC proxy handlers for PluginHostWorker."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from typing import Any

from .protocol import (
    METHOD_NOT_FOUND,
    SANDBOX_BACKEND_NOT_FOUND,
    ProtocolError,
    SandboxArtifactExportParams,
    SandboxArtifactImportParams,
    SandboxBackendTargetsParams,
    SandboxCheckpointCreateParams,
    SandboxCheckpointRestoreParams,
    SandboxCreateParams,
    SandboxEnvBuildParams,
    SandboxEnvGcParams,
    SandboxExecCancelParams,
    SandboxExecStartParams,
    SandboxForkParams,
    SandboxFsParams,
    SandboxGitDiffParams,
    SandboxPackagesListParams,
    SandboxPackagesMutateParams,
    SandboxPortForwardParams,
    SandboxPortUnforwardParams,
    SandboxPtyCloseParams,
    SandboxPtyOpenParams,
    SandboxPtyResizeParams,
    SandboxPtyWriteParams,
    SandboxSessionIdParams,
    SandboxSnapshotDeleteParams,
    SandboxSnapshotListParams,
    SandboxSnapshotSaveParams,
    SandboxSyncNowParams,
    SandboxSyncStartParams,
    SandboxSyncStopParams,
)
from .sandbox import (
    ExecRequest,
    FileSyncRequest,
    PortForwardRequest,
    PtyOpenRequest,
    SandboxBackend,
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

    # -- Scale API dispatch (docs/ENVIRONMENT.md §5) -------------------------

    def _scale_backend(
        self, backend_id: str, session_id: str | None = None
    ) -> tuple[str, str, SandboxBackend, _ActiveSession | None]:
        act: _ActiveSession | None = None
        resolved = backend_id
        if session_id:
            act = self._resolve_session(session_id)
            if act.backend_id:
                resolved = act.backend_id
        entry = self._backends.get(resolved)
        if entry is None:
            raise ProtocolError(SANDBOX_BACKEND_NOT_FOUND, f"Unknown sandbox backend: {resolved!r}")
        plugin_id, backend = entry
        return plugin_id, resolved, backend, act

    @staticmethod
    def _has_backend_method(backend: SandboxBackend, method: str) -> bool:
        return getattr(type(backend), method, None) is not getattr(SandboxBackend, method, None)

    @staticmethod
    def _has_session_method(session: SandboxSession, method: str) -> bool:
        return getattr(type(session), method, None) is not getattr(SandboxSession, method, None)

    @staticmethod
    def _scale_unsupported(backend_id: str, capability: str, method: str) -> ProtocolError:
        return ProtocolError(
            METHOD_NOT_FOUND,
            f"Sandbox backend {backend_id!r} does not support {method}",
            {"backend_id": backend_id, "capability": capability, "method": method},
        )

    @staticmethod
    def _scale_dict(raw: Any) -> dict[str, Any]:
        if raw is None:
            return {}
        if hasattr(raw, "model_dump"):
            return dict(raw.model_dump())
        if isinstance(raw, dict):
            return dict(raw)
        return {}

    async def _sandbox_env_build(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxEnvBuildParams.model_validate(params)
        plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "env_build"):
            raise self._scale_unsupported(backend_id, "env_build", "env_build")

        log_lines: list[str] = []
        pending_tasks: list[asyncio.Task[Any]] = []

        async def _emit_log(line: str) -> None:
            await self.send_notification(
                "stream.chunk",
                {
                    "plugin_id": plugin_id,
                    "stream": "progress",
                    "chunk": line,
                    "backend_id": backend_id,
                    "env_hash": req.env_hash,
                    "request_id": req.request_id,
                },
            )

        def on_log(line: Any) -> asyncio.Task[Any]:
            text = str(line)
            log_lines.append(text)
            task = asyncio.get_running_loop().create_task(_emit_log(text))
            pending_tasks.append(task)
            return task

        error: str | None = None
        unsupported = False
        raw: Any = None
        try:
            raw = await backend.env_build(
                req.workspace_root,
                req.env_hash,
                dict(req.contract),
                config=dict(req.config) or None,
                force=req.force,
                on_log=on_log,
            )
        except NotImplementedError:
            unsupported = True
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)
        if unsupported:
            raise self._scale_unsupported(backend_id, "env_build", "env_build")

        data = self._scale_dict(raw)
        if error is None and data.get("error"):
            error = str(data["error"])
        ok = error is None and bool(data.get("ok", True))
        logs = data.get("logs") or "\n".join(log_lines)
        out: dict[str, Any] = {
            "workspace_root": req.workspace_root,
            "backend_id": backend_id,
            "env_hash": req.env_hash,
            "ok": ok,
            "image_ref": data.get("image_ref"),
            "logs": str(logs),
            "gc_removed": [str(x) for x in (data.get("gc_removed") or [])],
        }
        for key, value in data.items():
            out.setdefault(key, value)
        if error is not None:
            out["ok"] = False
            out["error"] = error
        return out

    async def _sandbox_env_gc(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxEnvGcParams.model_validate(params)
        _plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "env_gc"):
            raise self._scale_unsupported(backend_id, "env_build", "env_gc")
        try:
            raw = await backend.env_gc(
                req.workspace_root,
                req.env_hash,
                config=dict(req.config) or None,
                prune_orphans=req.prune_orphans,
            )
        except NotImplementedError as exc:
            raise self._scale_unsupported(backend_id, "env_build", "env_gc") from exc
        data = self._scale_dict(raw)
        return {
            "removed_images": [str(x) for x in (data.get("removed_images") or [])],
            "removed_containers": [str(x) for x in (data.get("removed_containers") or [])],
            "removed_volumes": [str(x) for x in (data.get("removed_volumes") or [])],
            "skipped": [str(x) for x in (data.get("skipped") or [])],
        }

    async def _sandbox_snapshot_list(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSnapshotListParams.model_validate(params)
        _plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "snapshot_list"):
            raise self._scale_unsupported(backend_id, "snapshots", "snapshot_list")
        try:
            raw = await backend.snapshot_list(req.workspace_root, config=dict(req.config) or None)
        except NotImplementedError as exc:
            raise self._scale_unsupported(backend_id, "snapshots", "snapshot_list") from exc
        if isinstance(raw, (list, tuple)):
            items: list[Any] = list(raw)
        else:
            data = self._scale_dict(raw)
            items = list(data.get("snapshots") or [])
        return {
            "backend_id": backend_id,
            "snapshots": [self._scale_dict(item) for item in items],
        }

    async def _sandbox_snapshot_save(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSnapshotSaveParams.model_validate(params)
        _plugin_id, backend_id, backend, act = self._scale_backend(req.backend_id, req.session_id)
        raw: Any = None
        if act is not None and self._has_session_method(act.session, "snapshot_save"):
            try:
                raw = await act.session.snapshot_save(req.name, include_tier2=req.include_tier2)
            except NotImplementedError as exc:
                raise self._scale_unsupported(backend_id, "snapshots", "snapshot_save") from exc
        else:
            if not self._has_backend_method(backend, "snapshot_save"):
                raise self._scale_unsupported(backend_id, "snapshots", "snapshot_save")
            try:
                raw = await backend.snapshot_save(
                    req.thread_id,
                    req.workspace_root,
                    req.name,
                    include_tier2=req.include_tier2,
                    config=dict(req.config) or None,
                )
            except NotImplementedError as exc:
                raise self._scale_unsupported(backend_id, "snapshots", "snapshot_save") from exc
        data = self._scale_dict(raw)
        out: dict[str, Any] = {
            "snapshot_id": str(data.get("snapshot_id") or ""),
            "name": str(data.get("name") or req.name),
            "backend_id": backend_id,
            "thread_id": req.thread_id,
            "created_at": data.get("created_at"),
            "env_hash": data.get("env_hash"),
            "includes_tier2": bool(data.get("includes_tier2", req.include_tier2)),
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def _sandbox_snapshot_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxSnapshotDeleteParams.model_validate(params)
        _plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "snapshot_delete"):
            raise self._scale_unsupported(backend_id, "snapshots", "snapshot_delete")
        try:
            raw = await backend.snapshot_delete(req.snapshot_id, config=dict(req.config) or None)
        except NotImplementedError as exc:
            raise self._scale_unsupported(backend_id, "snapshots", "snapshot_delete") from exc
        if isinstance(raw, dict):
            deleted = bool(raw.get("deleted", raw))
        else:
            deleted = bool(raw)
        return {"backend_id": backend_id, "snapshot_id": req.snapshot_id, "deleted": deleted}

    async def _sandbox_fork(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxForkParams.model_validate(params)
        _plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "fork"):
            raise self._scale_unsupported(backend_id, "fork", "fork")
        try:
            raw = await backend.fork(
                req.source_thread_id,
                req.snapshot_id,
                req.count,
                req.workspace_mode,
                req.relay_artifacts,
                workspace_root=req.workspace_root,
                config=dict(req.config) or None,
            )
        except NotImplementedError as exc:
            raise self._scale_unsupported(backend_id, "fork", "fork") from exc
        data = self._scale_dict(raw)
        raw_instances: Any = raw if isinstance(raw, (list, tuple)) else data.get("instances")
        instances = [self._scale_dict(item) for item in (raw_instances or [])]
        out: dict[str, Any] = {
            "backend_id": backend_id,
            "count": int(data.get("count") or req.count),
            "workspace_mode": str(data.get("workspace_mode") or req.workspace_mode),
            "instances": instances,
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        return out

    async def _sandbox_artifact_export(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxArtifactExportParams.model_validate(params)
        _plugin_id, backend_id, backend, act = self._scale_backend(req.backend_id, req.session_id)
        raw: Any = None
        if act is not None and self._has_session_method(act.session, "artifact_export"):
            try:
                raw = await act.session.artifact_export(req.paths, req.destination)
            except NotImplementedError as exc:
                raise self._scale_unsupported(
                    backend_id, "artifact_relay", "artifact_export"
                ) from exc
        else:
            if not self._has_backend_method(backend, "artifact_export"):
                raise self._scale_unsupported(backend_id, "artifact_relay", "artifact_export")
            try:
                raw = await backend.artifact_export(
                    req.thread_id,
                    req.workspace_root,
                    req.paths,
                    req.destination,
                    config=dict(req.config) or None,
                )
            except NotImplementedError as exc:
                raise self._scale_unsupported(
                    backend_id, "artifact_relay", "artifact_export"
                ) from exc
        data = self._scale_dict(raw)
        files = [self._scale_dict(item) for item in (data.get("files") or [])]
        total = data.get("total_bytes")
        if total is None:
            total = sum(int(item.get("size_bytes") or 0) for item in files)
        out: dict[str, Any] = {
            "thread_id": req.thread_id,
            "backend_id": backend_id,
            "destination": str(data.get("destination") or req.destination),
            "files": files,
            "total_bytes": int(total or 0),
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        return out

    async def _sandbox_artifact_import(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxArtifactImportParams.model_validate(params)
        _plugin_id, backend_id, backend, act = self._scale_backend(req.backend_id, req.session_id)
        raw: Any = None
        if act is not None and self._has_session_method(act.session, "artifact_import"):
            try:
                raw = await act.session.artifact_import(req.relay_id, req.paths)
            except NotImplementedError as exc:
                raise self._scale_unsupported(
                    backend_id, "artifact_relay", "artifact_import"
                ) from exc
        else:
            if not self._has_backend_method(backend, "artifact_import"):
                raise self._scale_unsupported(backend_id, "artifact_relay", "artifact_import")
            try:
                raw = await backend.artifact_import(
                    req.thread_id,
                    req.workspace_root,
                    req.relay_id,
                    req.paths,
                    config=dict(req.config) or None,
                )
            except NotImplementedError as exc:
                raise self._scale_unsupported(
                    backend_id, "artifact_relay", "artifact_import"
                ) from exc
        data = self._scale_dict(raw)
        paths = [str(p) for p in (data.get("paths") or [])]
        return {
            "thread_id": req.thread_id,
            "backend_id": backend_id,
            "relay_id": str(data.get("relay_id") or req.relay_id),
            "files_imported": int(data.get("files_imported") or len(paths) or 0),
            "bytes_imported": int(data.get("bytes_imported") or 0),
            "paths": paths,
        }

    async def _sandbox_packages_list(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPackagesListParams.model_validate(params)
        _plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "packages_list"):
            raise self._scale_unsupported(backend_id, "env_build", "packages_list")
        try:
            raw = await backend.packages_list(req.workspace_root, config=dict(req.config) or None)
        except NotImplementedError as exc:
            raise self._scale_unsupported(backend_id, "env_build", "packages_list") from exc
        data = self._scale_dict(raw)
        out: dict[str, Any] = {
            "workspace_root": req.workspace_root,
            "backend_id": backend_id,
            "managers": [self._scale_dict(m) for m in (data.get("managers") or [])],
        }
        for key, value in data.items():
            out.setdefault(key, value)
        return out

    async def _sandbox_packages_mutate(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SandboxPackagesMutateParams.model_validate(params)
        _plugin_id, backend_id, backend, _act = self._scale_backend(req.backend_id)
        if not self._has_backend_method(backend, "packages_mutate"):
            raise self._scale_unsupported(backend_id, "env_build", "packages_mutate")
        try:
            raw = await backend.packages_mutate(
                req.workspace_root,
                req.manager,
                req.action,
                list(req.packages),
                dev=req.dev,
                config=dict(req.config) or None,
            )
        except NotImplementedError as exc:
            raise self._scale_unsupported(backend_id, "env_build", "packages_mutate") from exc
        data = self._scale_dict(raw)
        ok = bool(data.get("ok", not data.get("error")))
        out: dict[str, Any] = {
            "workspace_root": req.workspace_root,
            "backend_id": backend_id,
            "manager": req.manager,
            "action": req.action,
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
