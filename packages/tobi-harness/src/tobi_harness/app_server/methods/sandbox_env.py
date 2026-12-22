"""Scale API RPC handlers: ``sandbox.env.*``, ``sandbox.snapshot.*``,
``sandbox.fork``, and ``sandbox.artifact.*`` (docs/ENVIRONMENT.md §5).

The env contract parser, SHA-256 hashing, and SQLite trust store live in
``tobi_harness.sandbox.env``; this module only orchestrates trust checks,
backend capability gating, event emission, and result normalization.
"""

from __future__ import annotations

import inspect
import os
from typing import Any

from ...errors import (
    RpcError,
    invalid_params,
    sandbox_capability_unsupported,
    sandbox_env_build_failed,
    sandbox_env_untrusted,
)

_CAPABILITY_KEYS = (
    "supports_env_build",
    "supports_snapshots",
    "supports_fork",
    "supports_artifact_relay",
    "persistent_root",
)


def _require_str(params: dict[str, Any], key: str) -> str:
    raw = params.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise invalid_params(f"{key} is required")
    return raw.strip()


def _optional_str(params: dict[str, Any], key: str) -> str | None:
    raw = params.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise invalid_params(f"{key} must be a string")
    val = raw.strip()
    return val or None


def _require_bool(params: dict[str, Any], key: str, default: bool) -> bool:
    raw = params.get(key, default)
    if not isinstance(raw, bool):
        raise invalid_params(f"{key} must be a boolean")
    return raw


def _optional_path_list(params: dict[str, Any], key: str = "paths") -> list[str] | None:
    raw = params.get(key)
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise invalid_params(f"{key} must be a list of relative paths")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise invalid_params(f"{key} entries must be non-empty strings")
        value = item.strip().replace("\\", "/")
        if value.startswith("/") or os.path.isabs(value) or ".." in value.split("/"):
            raise invalid_params(f"{key} entry escapes workspace: {item!r}")
        out.append(value)
    return out


def _resolve_workspace(workspace_root: str) -> str:
    return os.path.realpath(os.path.expanduser(workspace_root))


def _env_module() -> Any:
    from ...sandbox import env as env_module

    return env_module


def _capabilities_dict(info: Any) -> dict[str, Any]:
    caps = getattr(info, "capabilities", None)
    out: dict[str, Any] = {}
    for key in _CAPABILITY_KEYS:
        default: Any = "/data" if key == "persistent_root" else False
        out[key] = getattr(caps, key, getattr(info, key, default))
    return {
        "env_build": bool(out["supports_env_build"]),
        "snapshots": bool(out["supports_snapshots"]),
        "fork": bool(out["supports_fork"]),
        "artifact_relay": bool(out["supports_artifact_relay"]),
        "persistent_root": str(out["persistent_root"] or "/data"),
    }


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


class SandboxEnvMethodsMixin:
    """RPC handlers for ``sandbox.env.*``, ``sandbox.snapshot.*``, ``sandbox.fork``,
    and ``sandbox.artifact.*``."""

    # -- internal helpers --------------------------------------------------
    def _env_trust_store(self) -> Any:
        env = _env_module()
        store = getattr(self, "env_trust_store", None)
        if store is None:
            db_path = getattr(getattr(self, "store", None), "db_path", None)
            store_cls = getattr(env, "EnvTrustStore", None)
            if callable(store_cls):
                store = store_cls(db_path=db_path)
                self.env_trust_store = store
        return store

    def _env_recorded_sha(self, workspace_root: str) -> str | None:
        env = _env_module()
        store = self._env_trust_store()
        recorded: Any = None
        if store is not None:
            if hasattr(store, "get_trust"):
                recorded = store.get_trust(workspace_root)
            elif hasattr(store, "get"):
                recorded = store.get(workspace_root)
        if recorded is None and hasattr(env, "get_env_trust"):
            try:
                db_path = getattr(getattr(self, "store", None), "db_path", None)
                recorded = env.get_env_trust(workspace_root, db_path=db_path)
            except Exception:  # noqa: BLE001
                recorded = None
        if isinstance(recorded, dict):
            for key in ("trusted_sha256", "sha256"):
                val = recorded.get(key)
                if isinstance(val, str) and val:
                    return val
        return None

    def _env_backend_id(
        self, params: dict[str, Any], workspace_root: str
    ) -> tuple[str, dict[str, Any] | None]:
        backend_id = _optional_str(params, "backend_id")
        config: dict[str, Any] | None = None
        try:
            from ...kernel.threads import _resolve_workspace_sandbox_defaults

            default_backend, default_config = _resolve_workspace_sandbox_defaults(workspace_root)
        except Exception:  # noqa: BLE001
            default_backend, default_config = None, {}
        if not backend_id:
            backend_id = default_backend or "local-os"
        config = default_config or None
        return backend_id, config

    def _env_backend(self, backend_id: str) -> Any:
        registry = getattr(self, "sandbox_registry", None)
        if registry is None:
            raise sandbox_capability_unsupported(backend_id, "env_build")
        return registry.get(backend_id)

    def _require_backend_capability(self, backend_id: str, capability: str) -> Any:
        backend = self._env_backend(backend_id)
        caps = _capabilities_dict(getattr(backend, "info", None))
        if not caps.get(capability):
            raise sandbox_capability_unsupported(backend_id, capability)
        return backend

    async def _call_backend(
        self,
        backend: Any,
        backend_id: str,
        capability: str,
        method_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        fn = getattr(backend, method_name, None)
        if fn is None:
            raise sandbox_capability_unsupported(backend_id, capability)
        try:
            return await _maybe_await(fn(*args, **kwargs))
        except NotImplementedError as exc:
            raise sandbox_capability_unsupported(backend_id, capability) from exc
        except RpcError as exc:
            if exc.code == -32033:
                raise
            if exc.code == -32601:
                raise sandbox_capability_unsupported(
                    backend_id, capability, data=getattr(exc, "data", None)
                ) from exc
            raise
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            if code == -32601:
                raise sandbox_capability_unsupported(
                    backend_id, capability, data=getattr(exc, "data", None)
                ) from exc
            raise

    async def _thread_backend(
        self, thread_id: str, capability: str | None = None
    ) -> tuple[Any, str, dict[str, Any] | None, Any]:
        st = self._require_thread(thread_id)
        backend_id = str(getattr(st, "sandbox_backend", "local-os") or "local-os")
        if capability:
            backend = self._require_backend_capability(backend_id, capability)
        else:
            backend = self._env_backend(backend_id)
        if getattr(st, "sandbox_session", None) is None and hasattr(
            self, "_ensure_thread_sandbox_session"
        ):
            await self._ensure_thread_sandbox_session(st, allow_error=True)
        return st, backend_id, getattr(st, "sandbox_config", None), backend

    def _env_contract(self, workspace_root: str) -> tuple[Any, str | None, str | None]:
        """Return ``(config, file_sha256, validation_error)`` for the workspace."""
        env = _env_module()
        try:
            loaded = env.load_env_config(workspace_root)
        except Exception as exc:  # noqa: BLE001 - EnvContractError
            return None, None, str(exc)
        if loaded is None:
            try:
                sha: str | None = env.sha256_hex(env.env_file_path(workspace_root).read_bytes())
            except Exception:  # noqa: BLE001
                sha = None
            return None, sha, None
        config, _raw, file_sha = loaded
        return config, file_sha, None

    def _env_status_core(self, workspace_root: str) -> dict[str, Any]:
        env = _env_module()
        config, sha256, validation_error = self._env_contract(workspace_root)
        recorded_sha = self._env_recorded_sha(workspace_root)
        present = config is not None
        trusted = bool(present and sha256 and recorded_sha and sha256 == recorded_sha)
        changed = bool(recorded_sha and sha256 and sha256 != recorded_sha)
        if not recorded_sha or not present:
            trust_state = "untrusted"
        elif trusted:
            trust_state = "trusted"
        else:
            trust_state = "stale"
        env_hash = ""
        if present:
            try:
                env_hash = str(env.compute_env_hash(config, workspace_root) or "")
            except Exception as exc:  # noqa: BLE001
                validation_error = validation_error or str(exc)
        return {
            "present": present,
            "contract": config,
            "env_file": str(env.env_file_path(workspace_root)),
            "sha256": sha256,
            "recorded_sha256": recorded_sha,
            "trusted": trusted,
            "changed": changed,
            "trust_state": trust_state,
            "env_hash": env_hash,
            "validation_error": validation_error,
        }

    @staticmethod
    def _contract_dict(contract: Any) -> dict[str, Any]:
        if contract is None:
            return {}
        if hasattr(contract, "model_dump"):
            return dict(contract.model_dump())
        if hasattr(contract, "__dict__"):
            return dict(vars(contract))
        return dict(contract)

    @staticmethod
    def _contract_field(contract: Any, key: str, default: Any = None) -> Any:
        if contract is None:
            return default
        if isinstance(contract, dict):
            return contract.get(key, default)
        return getattr(contract, key, default)

    def _merged_vars(self, contract: Any, persistent_root: str) -> dict[str, str]:
        env = _env_module()
        raw_vars = dict(self._contract_field(contract, "vars", {}) or {})
        try:
            deps_dir = env.resolve_deps_dir(contract, persistent_root=persistent_root)
        except Exception:  # noqa: BLE001
            deps_dir = None
        out: dict[str, str] = {}
        for key, value in raw_vars.items():
            try:
                expanded = env.expand_env_value(
                    str(value), persistent_root=persistent_root, deps_dir=deps_dir
                )
            except Exception:  # noqa: BLE001
                expanded = str(value)
            out[str(key)] = expanded
        return out

    def _record_build(
        self,
        workspace_root: str,
        env_hash: str,
        *,
        image_ref: str | None,
        runtime: str | None,
    ) -> None:
        env = _env_module()
        store = self._env_trust_store()
        try:
            if store is not None and hasattr(store, "record_build"):
                store.record_build(workspace_root, env_hash, image_ref=image_ref, runtime=runtime)
                return
            if hasattr(env, "record_env_build"):
                db_path = getattr(getattr(self, "store", None), "db_path", None)
                env.record_env_build(
                    workspace_root,
                    env_hash,
                    image_ref=image_ref,
                    runtime=runtime,
                    db_path=db_path,
                )
        except Exception:  # noqa: BLE001
            pass

    async def _run_env_build(
        self,
        workspace_root: str,
        backend_id: str,
        backend: Any,
        config: dict[str, Any] | None,
        *,
        force: bool,
        gc_old: bool,
        contract: Any,
        env_hash: str,
    ) -> dict[str, Any]:
        seq = 0
        lines: list[str] = []

        def on_log(line: str) -> None:
            nonlocal seq
            seq += 1
            text = str(line)
            lines.append(text)
            self._emit_global(
                "sandbox.env.build.log",
                {
                    "workspace_root": workspace_root,
                    "backend_id": backend_id,
                    "env_hash": env_hash,
                    "line": text,
                    "seq": seq,
                },
            )

        self._emit_global(
            "sandbox.env.build.started",
            {
                "workspace_root": workspace_root,
                "backend_id": backend_id,
                "env_hash": env_hash,
                "force": bool(force),
            },
        )
        raw = await self._call_backend(
            backend,
            backend_id,
            "env_build",
            "env_build",
            workspace_root,
            env_hash,
            self._contract_dict(contract),
            config=config,
            force=bool(force),
            on_log=on_log,
        )
        data = dict(raw or {})
        ok = bool(data.get("ok", not data.get("error")))
        logs = str(data.get("logs") or "\n".join(lines))
        if not ok or data.get("error"):
            err_msg = str(data.get("error") or "Sandbox env build failed")
            self._emit_global(
                "sandbox.env.build.finished",
                {
                    "workspace_root": workspace_root,
                    "backend_id": backend_id,
                    "env_hash": env_hash,
                    "ok": False,
                    "error": err_msg,
                    "gc_removed": [],
                },
            )
            raise sandbox_env_build_failed(err_msg, logs=logs, env_hash=env_hash)

        gc_removed: list[str] = []
        if gc_old:
            gc_fn = getattr(backend, "env_gc", None)
            if gc_fn is not None:
                try:
                    gc_res = await _maybe_await(
                        gc_fn(
                            workspace_root,
                            env_hash,
                            config=config,
                            prune_orphans=False,
                        )
                    )
                    gc_dict = dict(gc_res or {})
                    gc_removed = [str(x) for x in (gc_dict.get("removed_images") or [])]
                except Exception:  # noqa: BLE001
                    gc_removed = []
        image_ref = data.get("image_ref")
        runtime = data.get("runtime")
        self._record_build(
            workspace_root,
            env_hash,
            image_ref=str(image_ref) if image_ref else None,
            runtime=str(runtime) if runtime else None,
        )
        self._emit_global(
            "sandbox.env.build.finished",
            {
                "workspace_root": workspace_root,
                "backend_id": backend_id,
                "env_hash": env_hash,
                "ok": True,
                "image_ref": image_ref,
                "gc_removed": gc_removed,
            },
        )
        return {
            "workspace_root": workspace_root,
            "backend_id": backend_id,
            "env_hash": env_hash,
            "ok": True,
            "image_ref": image_ref,
            "logs": logs,
            "gc_removed": gc_removed,
        }

    # -- 1. sandbox.env.status ---------------------------------------------
    async def _rpc_sandbox_env_status(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        workspace_root = _resolve_workspace(_require_str(params, "workspace_root"))
        backend_id, _config = self._env_backend_id(params, workspace_root)
        backend = self._env_backend(backend_id)
        caps = _capabilities_dict(getattr(backend, "info", None))
        core = self._env_status_core(workspace_root)
        contract = core["contract"]
        present = bool(core["present"])
        env_hash = str(core["env_hash"] or "")

        full_vars: dict[str, str] = {}
        if present:
            full_vars = self._merged_vars(contract, caps["persistent_root"])

        runtime: dict[str, Any] = {"available": None, "engine": None, "version": None}
        for probe_name in ("detect_runtime", "env_runtime_info", "probe_runtime"):
            probe = getattr(backend, probe_name, None)
            if probe is not None:
                try:
                    probe_res = await _maybe_await(probe())
                    if isinstance(probe_res, dict):
                        runtime = {
                            "available": probe_res.get("available"),
                            "engine": probe_res.get("engine"),
                            "version": probe_res.get("version"),
                        }
                    break
                except Exception:  # noqa: BLE001
                    pass

        base_info: dict[str, Any] = {}
        base_probe = getattr(backend, "env_base_status", None)
        if base_probe is not None and present:
            try:
                base_res = await _maybe_await(base_probe(workspace_root, env_hash))
                if isinstance(base_res, dict):
                    base_info = base_res
            except Exception:  # noqa: BLE001
                base_info = {}
        up_to_date = base_info.get("up_to_date")
        if up_to_date is None:
            up_to_date = bool(base_info.get("image_ref"))

        gc_candidates: list[str] = []
        gc_probe = getattr(backend, "env_gc_candidates", None)
        if gc_probe is not None:
            try:
                gc_res = await _maybe_await(gc_probe(workspace_root))
                if isinstance(gc_res, (list, tuple)):
                    gc_candidates = [str(x) for x in gc_res]
            except Exception:  # noqa: BLE001
                gc_candidates = []

        secrets_raw = self._contract_field(contract, "secrets", None)
        secret_keys = {
            "build": [str(x) for x in (self._contract_field(secrets_raw, "build", []) or [])],
            "runtime": [str(x) for x in (self._contract_field(secrets_raw, "runtime", []) or [])],
        }
        stale = bool(present and (not core["trusted"] or core["changed"] or not up_to_date))
        return {
            "workspace_root": workspace_root,
            "backend_id": backend_id,
            "env_file": str(core["env_file"]),
            "present": present,
            "trusted": core["trusted"],
            "trust_state": core["trust_state"],
            "sha256": core["sha256"],
            "recorded_sha256": core["recorded_sha256"],
            "changed": core["changed"],
            "validation_error": core["validation_error"],
            "env_hash": env_hash,
            "base_image": self._contract_field(contract, "base", None),
            "dockerfile": self._contract_field(contract, "dockerfile", None),
            "deps_dir": self._contract_field(
                contract, "deps_dir", "${TOBI_PERSISTENT_ROOT}/tobi-deps"
            ),
            "lockfiles": list(self._contract_field(contract, "lockfiles", []) or []),
            "artifacts": list(self._contract_field(contract, "artifacts", []) or []),
            "full_vars": full_vars,
            "secret_keys": secret_keys,
            "ports": list(
                self._contract_field(self._contract_field(contract, "network", None), "ports", [])
                or []
            ),
            "keep_previous_bases": int(
                self._contract_field(
                    self._contract_field(contract, "gc", None), "keep_previous_bases", 1
                )
                or 0
            ),
            "capabilities": caps,
            "runtime": runtime,
            "base": base_info,
            "stale": stale,
            "gc_candidates": gc_candidates,
        }

    # -- 2. sandbox.env.trust ----------------------------------------------
    async def _rpc_sandbox_env_trust(self, params: dict[str, Any]) -> dict[str, Any]:
        workspace_root = _resolve_workspace(_require_str(params, "workspace_root"))
        sha256 = _require_str(params, "sha256").lower()
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise invalid_params("sha256 must be a 64-character hex digest")
        env = _env_module()
        env_file = env.env_file_path(workspace_root)
        if not env_file.exists():
            raise invalid_params(
                f"No .tobi/env.yaml found under workspace_root: {workspace_root!r}"
            )
        try:
            current = env.sha256_hex(env_file.read_bytes()).lower()
        except Exception as exc:  # noqa: BLE001
            raise invalid_params(f"Unable to read .tobi/env.yaml: {exc}") from exc
        if current != sha256:
            raise invalid_params(
                "sha256 does not match the current .tobi/env.yaml contents",
                {
                    "workspace_root": workspace_root,
                    "sha256": sha256,
                    "current_sha256": current,
                },
            )
        store = self._env_trust_store()
        trusted_at: Any = None
        try:
            record: Any = None
            if store is not None and hasattr(store, "trust_env"):
                record = store.trust_env(workspace_root, sha256)
            elif hasattr(env, "trust_env_file"):
                db_path = getattr(getattr(self, "store", None), "db_path", None)
                record = env.trust_env_file(workspace_root, sha256, db_path=db_path)
            if isinstance(record, dict):
                trusted_at = record.get("trusted_at")
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            if code == -32031:
                raise sandbox_env_untrusted(
                    workspace_root, sha256=sha256, data=getattr(exc, "data", None)
                ) from exc
            raise invalid_params(str(exc)) from exc
        self._emit_global(
            "sandbox.env.trusted",
            {"workspace_root": workspace_root, "sha256": sha256},
        )
        return {
            "workspace_root": workspace_root,
            "sha256": sha256,
            "trusted": True,
            "trusted_at": trusted_at,
        }

    # -- 3. sandbox.env.build ----------------------------------------------
    async def _rpc_sandbox_env_build(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        workspace_root = _resolve_workspace(_require_str(params, "workspace_root"))
        force = _require_bool(params, "force", False)
        gc_old = _require_bool(params, "gc_old", True)
        backend_id, config = self._env_backend_id(params, workspace_root)
        core = self._env_status_core(workspace_root)
        contract = core["contract"]
        if contract is None:
            raise invalid_params(
                f"No valid .tobi/env.yaml found under workspace_root: {workspace_root!r}",
                {"validation_error": core["validation_error"]}
                if core["validation_error"]
                else None,
            )
        if not core["trusted"]:
            raise sandbox_env_untrusted(
                workspace_root,
                sha256=core["sha256"],
                recorded=core["recorded_sha256"],
            )
        backend = self._require_backend_capability(backend_id, "env_build")
        return await self._run_env_build(
            workspace_root,
            backend_id,
            backend,
            config,
            force=force,
            gc_old=gc_old,
            contract=contract,
            env_hash=str(core["env_hash"] or ""),
        )

    # -- 4. sandbox.env.gc -------------------------------------------------
    async def _rpc_sandbox_env_gc(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        workspace_root = _optional_str(params, "workspace_root")
        ws = _resolve_workspace(workspace_root) if workspace_root else None
        prune_orphans = _require_bool(params, "prune_orphans", True)
        backend_id, config = self._env_backend_id(params, ws or self.default_workspace)
        backend = self._require_backend_capability(backend_id, "env_build")
        raw = await self._call_backend(
            backend,
            backend_id,
            "env_build",
            "env_gc",
            ws,
            None,
            config=config,
            prune_orphans=prune_orphans,
        )
        data = dict(raw or {})
        result = {
            "removed_images": [str(x) for x in (data.get("removed_images") or [])],
            "removed_containers": [str(x) for x in (data.get("removed_containers") or [])],
            "removed_volumes": [str(x) for x in (data.get("removed_volumes") or [])],
            "skipped": [str(x) for x in (data.get("skipped") or [])],
        }
        self._emit_global(
            "sandbox.env.gc.finished",
            {"workspace_root": ws, "backend_id": backend_id, "result": result},
        )
        return result

    # -- 5. sandbox.snapshot.list ------------------------------------------
    async def _rpc_sandbox_snapshot_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        backend_id = _require_str(params, "backend_id")
        workspace_root = _optional_str(params, "workspace_root")
        ws = _resolve_workspace(workspace_root) if workspace_root else None
        backend = self._require_backend_capability(backend_id, "snapshots")
        raw = await self._call_backend(
            backend,
            backend_id,
            "snapshots",
            "snapshot_list",
            ws,
            config=None,
        )
        data = dict(raw or {})
        snapshots = [dict(s) for s in (data.get("snapshots") or [])]
        return {"backend_id": backend_id, "snapshots": snapshots}

    # -- 6. sandbox.snapshot.save ------------------------------------------
    async def _rpc_sandbox_snapshot_save(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        thread_id = _require_str(params, "thread_id")
        name = _require_str(params, "name")
        include_tier2 = _require_bool(params, "include_tier2", True)
        st, backend_id, config, backend = await self._thread_backend(thread_id, "snapshots")
        session = getattr(st, "sandbox_session", None)
        raw: Any = None
        if session is not None and getattr(session, "snapshot_save", None) is not None:
            try:
                raw = await self._call_backend(
                    session,
                    backend_id,
                    "snapshots",
                    "snapshot_save",
                    name,
                    include_tier2=include_tier2,
                )
            except RpcError as exc:
                if exc.code != -32033:
                    raise
                raw = None
        if raw is None:
            raw = await self._call_backend(
                backend,
                backend_id,
                "snapshots",
                "snapshot_save",
                thread_id,
                st.workspace_root,
                name,
                include_tier2=include_tier2,
                config=config,
            )
        data = dict(raw or {})
        out = {
            "snapshot_id": str(data.get("snapshot_id") or ""),
            "name": str(data.get("name") or name),
            "backend_id": backend_id,
            "thread_id": thread_id,
            "created_at": data.get("created_at"),
            "env_hash": data.get("env_hash"),
            "includes_tier2": bool(data.get("includes_tier2", include_tier2)),
        }
        self._emit_global(
            "sandbox.snapshot.updated",
            {
                "backend_id": backend_id,
                "action": "created",
                "snapshot_id": out["snapshot_id"],
                "name": out["name"],
            },
        )
        return out

    # -- 7. sandbox.snapshot.delete ----------------------------------------
    async def _rpc_sandbox_snapshot_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        backend_id = _require_str(params, "backend_id")
        snapshot_id = _require_str(params, "snapshot_id")
        backend = self._require_backend_capability(backend_id, "snapshots")
        res = await self._call_backend(
            backend,
            backend_id,
            "snapshots",
            "snapshot_delete",
            snapshot_id,
            config=None,
        )
        deleted = bool(res.get("deleted", res)) if isinstance(res, dict) else bool(res)
        if deleted:
            self._emit_global(
                "sandbox.snapshot.updated",
                {"backend_id": backend_id, "action": "deleted", "snapshot_id": snapshot_id},
            )
        return {"backend_id": backend_id, "snapshot_id": snapshot_id, "deleted": deleted}

    # -- 8. sandbox.fork ---------------------------------------------------
    async def _rpc_sandbox_fork(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        source_thread_id = _optional_str(params, "source_thread_id")
        snapshot_id = _optional_str(params, "snapshot_id")
        if bool(source_thread_id) == bool(snapshot_id):
            raise invalid_params("provide exactly one of source_thread_id or snapshot_id")
        raw_count = params.get("count", 1)
        if (
            isinstance(raw_count, bool)
            or not isinstance(raw_count, int)
            or not (1 <= raw_count <= 64)
        ):
            raise invalid_params("count must be an integer between 1 and 64")
        count = int(raw_count)
        workspace_mode = str(params.get("workspace_mode") or "worktree")
        if workspace_mode not in ("worktree", "readonly", "git_clone"):
            raise invalid_params("workspace_mode must be worktree, readonly, or git_clone")
        relay_artifacts = _require_bool(params, "relay_artifacts", False)

        config: dict[str, Any] | None = None
        workspace_root = ""
        if source_thread_id:
            st, backend_id, config, backend = await self._thread_backend(source_thread_id, "fork")
            workspace_root = st.workspace_root
        else:
            backend_id, config = self._env_backend_id(params, self.default_workspace)
            backend = self._require_backend_capability(backend_id, "fork")

        raw = await self._call_backend(
            backend,
            backend_id,
            "fork",
            "fork",
            source_thread_id=source_thread_id,
            snapshot_id=snapshot_id,
            count=count,
            workspace_mode=workspace_mode,
            relay_artifacts=relay_artifacts,
            workspace_root=workspace_root,
            config=config,
        )
        data = dict(raw or {})
        instances = [dict(i) for i in (data.get("instances") or [])]
        out: dict[str, Any] = {
            "backend_id": backend_id,
            "count": count,
            "workspace_mode": workspace_mode,
            "instances": instances,
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        self._emit_global(
            "sandbox.fork.updated",
            {"backend_id": backend_id, "instances": instances},
        )
        return out

    # -- 9. sandbox.artifact.export ----------------------------------------
    async def _rpc_sandbox_artifact_export(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        thread_id = _require_str(params, "thread_id")
        paths = _optional_path_list(params)
        destination = str(params.get("destination") or "host")
        if destination not in ("host", "relay"):
            raise invalid_params("destination must be host or relay")
        st, backend_id, config, backend = await self._thread_backend(thread_id, "artifact_relay")
        session = getattr(st, "sandbox_session", None)
        raw: Any = None
        if session is not None and getattr(session, "artifact_export", None) is not None:
            try:
                raw = await self._call_backend(
                    session,
                    backend_id,
                    "artifact_relay",
                    "artifact_export",
                    paths=paths,
                    destination=destination,
                )
            except RpcError as exc:
                if exc.code != -32033:
                    raise
                raw = None
        if raw is None:
            raw = await self._call_backend(
                backend,
                backend_id,
                "artifact_relay",
                "artifact_export",
                thread_id,
                st.workspace_root,
                paths=paths,
                destination=destination,
                config=config,
            )
        data = dict(raw or {})
        files = [dict(f) for f in (data.get("files") or [])]
        total = data.get("total_bytes")
        if total is None:
            total = sum(int(f.get("size_bytes") or 0) for f in files)
        out: dict[str, Any] = {
            "thread_id": thread_id,
            "backend_id": backend_id,
            "destination": str(data.get("destination") or destination),
            "files": files,
            "total_bytes": int(total or 0),
        }
        if data.get("relay_id"):
            out["relay_id"] = data["relay_id"]
        return out

    # -- 10. sandbox.artifact.import ---------------------------------------
    async def _rpc_sandbox_artifact_import(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        thread_id = _require_str(params, "thread_id")
        relay_id = _require_str(params, "relay_id")
        paths = _optional_path_list(params)
        st, backend_id, config, backend = await self._thread_backend(thread_id, "artifact_relay")
        session = getattr(st, "sandbox_session", None)
        raw: Any = None
        if session is not None and getattr(session, "artifact_import", None) is not None:
            try:
                raw = await self._call_backend(
                    session,
                    backend_id,
                    "artifact_relay",
                    "artifact_import",
                    relay_id,
                    paths=paths,
                )
            except RpcError as exc:
                if exc.code != -32033:
                    raise
                raw = None
        if raw is None:
            raw = await self._call_backend(
                backend,
                backend_id,
                "artifact_relay",
                "artifact_import",
                thread_id,
                st.workspace_root,
                relay_id,
                paths=paths,
                config=config,
            )
        data = dict(raw or {})
        imported = data.get("paths") or []
        return {
            "thread_id": thread_id,
            "backend_id": backend_id,
            "relay_id": str(data.get("relay_id") or relay_id),
            "files_imported": int(data.get("files_imported") or len(imported) or 0),
            "bytes_imported": int(data.get("bytes_imported") or 0),
            "paths": [str(p) for p in imported],
        }

    # -- 11. sandbox.env.packages.list -------------------------------------
    async def _rpc_sandbox_env_packages_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        workspace_root = _resolve_workspace(_require_str(params, "workspace_root"))
        backend_id, config = self._env_backend_id(params, workspace_root)
        backend = self._require_backend_capability(backend_id, "env_build")
        raw = await self._call_backend(
            backend,
            backend_id,
            "env_build",
            "packages_list",
            workspace_root,
            config=config,
        )
        data = dict(raw or {})
        managers = [dict(m) for m in (data.get("managers") or [])]
        return {
            "workspace_root": workspace_root,
            "backend_id": backend_id,
            "managers": managers,
        }

    # -- 12. sandbox.env.packages.mutate -----------------------------------
    async def _rpc_sandbox_env_packages_mutate(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        workspace_root = _resolve_workspace(_require_str(params, "workspace_root"))
        manager = _require_str(params, "manager")
        action = _require_str(params, "action")
        if action not in ("add", "remove", "upgrade"):
            raise invalid_params("action must be add, remove, or upgrade")
        raw_packages = params.get("packages")
        if not isinstance(raw_packages, list) or not raw_packages:
            raise invalid_params("packages must be a non-empty list of strings")
        packages: list[str] = []
        for item in raw_packages:
            if not isinstance(item, str) or not item.strip():
                raise invalid_params("packages entries must be non-empty strings")
            packages.append(item.strip())
        dev = _require_bool(params, "dev", False)
        rebuild_base = _require_bool(params, "rebuild_base", True)
        backend_id, config = self._env_backend_id(params, workspace_root)
        backend = self._require_backend_capability(backend_id, "env_build")
        raw = await self._call_backend(
            backend,
            backend_id,
            "env_build",
            "packages_mutate",
            workspace_root,
            manager,
            action,
            packages,
            dev=dev,
            config=config,
        )
        data = dict(raw or {})
        ok = bool(data.get("ok", not data.get("error")))
        out: dict[str, Any] = {
            "workspace_root": workspace_root,
            "manager": manager,
            "action": action,
            "ok": ok,
            "changed": [str(x) for x in (data.get("changed") or [])],
            "lockfiles": [str(x) for x in (data.get("lockfiles") or [])],
            "logs": str(data.get("logs") or ""),
        }
        if data.get("error"):
            out["error"] = str(data["error"])
        self._emit_global(
            "sandbox.packages.updated",
            {
                "workspace_root": workspace_root,
                "manager": manager,
                "action": action,
                "ok": ok,
            },
        )
        if ok and rebuild_base:
            core = self._env_status_core(workspace_root)
            contract = core["contract"]
            if contract is None:
                raise invalid_params(
                    f"No .tobi/env.yaml found under workspace_root: {workspace_root!r}"
                )
            if not core["trusted"]:
                raise sandbox_env_untrusted(
                    workspace_root,
                    sha256=core["sha256"],
                    recorded=core["recorded_sha256"],
                )
            build_res = await self._run_env_build(
                workspace_root,
                backend_id,
                backend,
                config,
                force=False,
                gc_old=True,
                contract=contract,
                env_hash=str(core["env_hash"] or ""),
            )
            out["build"] = {
                "env_hash": build_res.get("env_hash"),
                "image_ref": build_res.get("image_ref"),
                "gc_removed": build_res.get("gc_removed", []),
            }
        return out

    async def _rpc_sandbox_global_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """Return a cross-project overview of active sandboxes, forks, and OCI runtime."""
        await self._ensure_stable_plugins_loaded()
        include_snapshots = _require_bool(params, "include_snapshots", True)

        # 1. Active / live thread sandbox sessions
        sessions: list[dict[str, Any]] = []
        seen_workspaces: set[str] = set()
        for tid, st in list(getattr(self, "threads", {}).items()):
            ws = str(getattr(st, "workspace_root", "") or "").strip()
            if ws:
                seen_workspaces.add(_resolve_workspace(ws))
            sess = getattr(st, "sandbox_session", None)
            backend_id = str(getattr(st, "sandbox_backend", "") or "local-os")
            state = "ready"
            if sess is not None:
                state = str(getattr(sess, "state", "ready") or "ready")
            elif backend_id == "local-os":
                state = "ready"
            else:
                state = "idle"
            sessions.append(
                {
                    "thread_id": tid,
                    "title": str(getattr(st, "title", "") or tid),
                    "workspace_root": ws,
                    "backend_id": backend_id,
                    "policy": str(getattr(st, "sandbox_policy", "workspace-write") or ""),
                    "state": state,
                    "active_turn": getattr(st, "active_turn_id", None) is not None,
                    "is_subagent": bool(getattr(st, "subagent_run_id", None)),
                }
            )

        # Also include persisted workspaces from store/projects if available
        store = getattr(self, "store", None)
        if store is not None and hasattr(store, "list_threads"):
            try:
                for row in store.list_threads(limit=50):
                    ws = str(row.get("workspace_root") or "").strip()
                    if ws and os.path.isdir(ws):
                        seen_workspaces.add(_resolve_workspace(ws))
            except Exception:  # noqa: BLE001
                pass

        # 2. Backends & capabilities
        backends: list[dict[str, Any]] = []
        oci_backend: Any = None
        for info in self.sandbox_registry.list_backends():
            d = info.model_dump() if hasattr(info, "model_dump") else dict(info)
            backends.append(d)
            if str(d.get("backend_id") or "") == "sandbox-oci":
                oci_backend = self.sandbox_registry.get("sandbox-oci")

        # 3. Active fork instances & runtime info from sandbox-oci
        forks: list[dict[str, Any]] = []
        runtime_info: dict[str, Any] | None = None
        if oci_backend is not None:
            raw_forks = getattr(oci_backend, "_fork_instances", None)
            if isinstance(raw_forks, dict):
                for iid, rec in list(raw_forks.items()):
                    if isinstance(rec, dict):
                        forks.append(
                            {
                                "instance_id": str(iid),
                                "backend_id": "sandbox-oci",
                                "mode": str(rec.get("mode") or ""),
                                "source_root": str(rec.get("source_root") or ""),
                                "workspace_root": str(rec.get("workspace_root") or ""),
                                "session_id": str(rec.get("session_id") or ""),
                                "snapshot_id": rec.get("snapshot_id"),
                                "image_ref": rec.get("image_ref"),
                            }
                        )
            try:
                from ...sandbox import oci_runtime

                rt = oci_runtime.detect_runtime()
                runtime_info = {
                    "available": bool(rt.available),
                    "engine": rt.engine,
                    "version": rt.version,
                    "mode": rt.mode,
                    "reason": rt.reason,
                }
            except Exception:  # noqa: BLE001
                runtime_info = None

        # 4. Per-workspace .tobi/env.yaml status & snapshots
        environments: list[dict[str, Any]] = []
        snapshots: list[dict[str, Any]] = []
        for ws in sorted(seen_workspaces):
            try:
                core = self._env_status_core(ws)
                if core.get("contract") is not None or core.get("exists") or core.get("sha256"):
                    environments.append(
                        {
                            "workspace_root": ws,
                            "trust_state": core.get("trust_state"),
                            "trusted": bool(core.get("trusted")),
                            "env_hash": core.get("env_hash"),
                            "env_id": getattr(core.get("contract"), "id", None),
                            "base": getattr(core.get("contract"), "base", None),
                        }
                    )
            except Exception:  # noqa: BLE001
                pass
            if (
                include_snapshots
                and oci_backend is not None
                and hasattr(oci_backend, "snapshot_list")
            ):
                try:
                    snap_res = await oci_backend.snapshot_list(ws)
                    for s in (snap_res or {}).get("snapshots") or []:
                        if isinstance(s, dict):
                            snapshots.append(
                                {**s, "workspace_root": ws, "backend_id": "sandbox-oci"}
                            )
                except Exception:  # noqa: BLE001
                    pass

        return {
            "sessions": sessions,
            "forks": forks,
            "environments": environments,
            "snapshots": snapshots,
            "backends": backends,
            "runtime": runtime_info,
        }

    async def _rpc_sandbox_fork_destroy(self, params: dict[str, Any]) -> dict[str, Any]:
        """Destroy a spawned fork instance by ``instance_id``."""
        await self._ensure_stable_plugins_loaded()
        instance_id = _require_str(params, "instance_id")
        backend_id = _optional_str(params, "backend_id") or "sandbox-oci"
        backend = self.sandbox_registry.get(backend_id)
        if backend is None:
            raise invalid_params(f"Unknown sandbox backend: {backend_id!r}")
        if hasattr(backend, "destroy_fork"):
            removed = await backend.destroy_fork(instance_id)
            return {
                "instance_id": instance_id,
                "backend_id": backend_id,
                "destroyed": bool(removed),
            }
        raw_forks = getattr(backend, "_fork_instances", None)
        if not isinstance(raw_forks, dict) or instance_id not in raw_forks:
            return {"instance_id": instance_id, "backend_id": backend_id, "destroyed": False}
        rec = raw_forks.pop(instance_id, None) or {}
        sess_id = str(rec.get("session_id") or "")
        sessions_map = getattr(backend, "_sessions", None)
        if sess_id and isinstance(sessions_map, dict):
            sess = sessions_map.pop(sess_id, None)
            if sess is not None and hasattr(sess, "cleanup"):
                try:
                    await sess.cleanup()
                except Exception:  # noqa: BLE001
                    pass
        if hasattr(backend, "_cleanup_fork_resources"):
            try:
                await backend._cleanup_fork_resources(rec)
            except Exception:  # noqa: BLE001
                pass
        return {"instance_id": instance_id, "backend_id": backend_id, "destroyed": True}


__all__ = [
    "SandboxEnvMethodsMixin",
]
