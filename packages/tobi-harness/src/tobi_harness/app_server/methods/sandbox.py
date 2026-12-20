"""Sandbox backend, session, port-forwarding, file-sync, remote, and doctor RPC handlers."""

from __future__ import annotations

from typing import Any

from ...errors import (
    SANDBOX_BACKEND_NOT_FOUND,
    TURN_ALREADY_RUNNING,
    RpcError,
    invalid_params,
)


def _parse_sync_concurrency(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1 or raw > 32:
        raise invalid_params("concurrency must be an integer between 1 and 32")
    return int(raw)


class SandboxMethodsMixin:
    """RPC handlers for ``sandbox.*``, ``remote.info``, and ``doctor.check``."""

    async def _rpc_sandbox_backend_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        out: dict[str, Any] = {
            "backends": [b.model_dump() for b in self.sandbox_registry.list_backends()]
        }
        ws_root = str(params.get("workspace_root") or "").strip()
        if ws_root:
            from ...kernel.threads import _resolve_workspace_sandbox_defaults

            default_backend, default_config = _resolve_workspace_sandbox_defaults(ws_root)
            if default_backend:
                out["default_backend"] = default_backend
            if default_config:
                out["default_config"] = default_config
        return out

    async def _rpc_sandbox_backend_targets(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        backend_id = str(params.get("backend_id") or "").strip()
        if not backend_id:
            raise RpcError(-32602, "backend_id is required")
        ws_root = str(params.get("workspace_root") or "").strip() or None
        backends = {b.backend_id: b for b in self.sandbox_registry.list_backends()}
        info = backends.get(backend_id)
        if info is None:
            raise RpcError(SANDBOX_BACKEND_NOT_FOUND, f"Unknown sandbox backend: {backend_id!r}")
        if not info.plugin_id or not info.supports_targets:
            return {
                "backend_id": backend_id,
                "supports_targets": False,
                "targets": [],
            }
        host = getattr(self, "plugin_host", None)
        if host is None or not host.is_running:
            return {
                "backend_id": backend_id,
                "supports_targets": True,
                "targets": [],
            }
        res = await host.sandbox_backend_targets(backend_id, workspace_root=ws_root)
        return {
            "backend_id": backend_id,
            "supports_targets": bool(res.get("supports_targets", True)),
            "targets": list(res.get("targets") or []),
        }

    async def _rpc_sandbox_session_status(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        status = await st.sandbox_session.status()
        out = status.model_dump() if hasattr(status, "model_dump") else dict(status)
        if "supports_port_forward" not in out:
            supports_pf = getattr(st.sandbox_session, "_supports_port_forward", None)
            if supports_pf is None:
                info = getattr(st.sandbox_session, "info", None)
                supports_pf = bool(getattr(info, "supports_port_forward", False))
            out["supports_port_forward"] = bool(supports_pf)
        if "supports_file_sync" not in out:
            supports_fs = getattr(st.sandbox_session, "_supports_file_sync", None)
            if supports_fs is None:
                supports_fs = bool(
                    getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
                )
            out["supports_file_sync"] = bool(supports_fs)
        return out

    async def _rpc_sandbox_port_list(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        supports_pf = bool(getattr(st.sandbox_session, "_supports_port_forward", False))
        if hasattr(st.sandbox_session, "port_list"):
            ports = await st.sandbox_session.port_list()
        else:
            ports = []
        return {
            "thread_id": st.thread_id,
            "backend_id": st.sandbox_backend,
            "supports_port_forward": supports_pf,
            "ports": list(ports),
        }

    async def _rpc_sandbox_port_forward(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "port_forward"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support port forwarding"
            )
        raw_remote = params.get("remote_port")
        if isinstance(raw_remote, bool) or not isinstance(raw_remote, int):
            raise invalid_params("remote_port must be an integer between 1 and 65535")
        if not (1 <= raw_remote <= 65535):
            raise invalid_params("remote_port must be between 1 and 65535")
        raw_local = params.get("local_port")
        local_port: int | None = None
        if raw_local is not None:
            if isinstance(raw_local, bool) or not isinstance(raw_local, int):
                raise invalid_params("local_port must be an integer between 1 and 65535")
            if not (1 <= raw_local <= 65535):
                raise invalid_params("local_port must be between 1 and 65535")
            local_port = int(raw_local)
        protocol = str(params.get("protocol") or "http").strip().lower() or "http"
        if protocol not in ("http", "https", "tcp"):
            raise invalid_params(f"Unsupported port protocol: {protocol!r}")
        info = await st.sandbox_session.port_forward(
            remote_port=int(raw_remote),
            local_port=local_port,
            protocol=protocol,
            label=str(params.get("label") or ""),
            public_preview=bool(params.get("public_preview", False)),
        )
        return {
            "thread_id": st.thread_id,
            "port": info,
            **dict(info),
        }

    async def _rpc_sandbox_port_unforward(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "port_unforward"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support port forwarding"
            )
        fid = str(params.get("forward_id") or "").strip()
        if not fid and params.get("remote_port") is not None:
            raw_rp = params.get("remote_port")
            if isinstance(raw_rp, bool) or not isinstance(raw_rp, int):
                raise invalid_params("remote_port must be an integer")
            if hasattr(st.sandbox_session, "port_list"):
                for entry in await st.sandbox_session.port_list():
                    if int(entry.get("remote_port") or 0) == int(raw_rp):
                        fid = str(entry.get("forward_id") or "").strip()
                        if fid:
                            break
        if not fid:
            raise invalid_params("forward_id or matching remote_port is required")
        ok = await st.sandbox_session.port_unforward(fid)
        return {
            "thread_id": st.thread_id,
            "forward_id": fid,
            "unforwarded": bool(ok),
        }

    async def _rpc_sandbox_sync_status(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if hasattr(st.sandbox_session, "sync_status"):
            status = await st.sandbox_session.sync_status()
        else:
            status = {
                "session_id": getattr(st.sandbox_session, "session_id", ""),
                "thread_id": st.thread_id,
                "backend_id": st.sandbox_backend,
                "state": "idle",
            }
        data = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        data.setdefault("thread_id", st.thread_id)
        data.setdefault("backend_id", st.sandbox_backend)
        return data

    async def _rpc_sandbox_sync_start(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "sync_start"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support workspace file sync"
            )
        if hasattr(st.sandbox_session, "set_sync_update_callback"):
            st.sandbox_session.set_sync_update_callback(
                lambda st_dict, tid=st.thread_id: self._on_sandbox_sync_updated(
                    {
                        "thread_id": tid,
                        "session_id": st_dict.get("session_id", ""),
                        "status": st_dict,
                    }
                )
            )
        raw_interval = params.get("interval_ms", 1000)
        if (
            isinstance(raw_interval, bool)
            or not isinstance(raw_interval, int)
            or raw_interval < 100
        ):
            raise invalid_params("interval_ms must be an integer >= 100")
        concurrency = _parse_sync_concurrency(params.get("concurrency"))
        raw_ignore = params.get("ignore")
        ignore_list = [str(x) for x in raw_ignore] if isinstance(raw_ignore, list) else None
        status = await st.sandbox_session.sync_start(
            local_path=str(params["local_path"]) if params.get("local_path") else None,
            remote_path=str(params.get("remote_path") or "."),
            direction=str(params.get("direction") or "bidirectional"),
            watch=bool(params.get("watch", True)),
            ignore=ignore_list,
            delete=bool(params.get("delete", False)),
            interval_ms=int(raw_interval),
            conflict=str(params.get("conflict") or "newer"),
            concurrency=concurrency,
        )
        data = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        data.setdefault("thread_id", st.thread_id)
        data.setdefault("backend_id", st.sandbox_backend)
        return data

    async def _rpc_sandbox_sync_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "sync_stop"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support workspace file sync"
            )
        sync_id = str(params["sync_id"]) if params.get("sync_id") else None
        stopped = await st.sandbox_session.sync_stop(sync_id=sync_id)
        return {
            "thread_id": st.thread_id,
            "sync_id": sync_id or "",
            "stopped": bool(stopped),
        }

    async def _rpc_sandbox_sync_now(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "sync_now"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support workspace file sync"
            )
        sync_id = str(params["sync_id"]) if params.get("sync_id") else None
        direction = str(params["direction"]) if params.get("direction") else None
        concurrency = _parse_sync_concurrency(params.get("concurrency"))
        status = await st.sandbox_session.sync_now(
            sync_id=sync_id, direction=direction, concurrency=concurrency
        )
        data = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        data.setdefault("thread_id", st.thread_id)
        data.setdefault("backend_id", st.sandbox_backend)
        return data

    async def _rpc_sandbox_session_suspend(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.active_turn_id is not None:
            raise RpcError(
                TURN_ALREADY_RUNNING,
                "Cannot suspend sandbox session while a Turn is actively running",
            )
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        status = await st.sandbox_session.suspend()
        return status.model_dump() if hasattr(status, "model_dump") else dict(status)

    async def _rpc_sandbox_session_resume(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        status = await st.sandbox_session.resume()
        return status.model_dump() if hasattr(status, "model_dump") else dict(status)

    async def _rpc_remote_info(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...transport.http_ws import read_server_info

        info = read_server_info() or {}
        token = info.get("token")
        masked = (token[:4] + "…" + token[-4:]) if token else None
        url = info.get("url") or ""
        active = bool(url and token)
        return {
            "active": active,
            "url": url,
            "pairing_token_masked": masked,
            "has_token": bool(token),
            "attach_command": f"tobi attach {params.get('thread_id', '<thread_id>')}",
            "qr_payload": url,
        }

    async def _rpc_doctor_check(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...doctor import run_doctor

        return run_doctor()
