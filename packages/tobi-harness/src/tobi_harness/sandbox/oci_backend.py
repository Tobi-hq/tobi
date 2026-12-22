"""Built-in ``sandbox-oci`` backend and session (docs/ENVIRONMENT.md §2–§5).

Provides a cross-platform OCI-backed ``SandboxBackend`` / ``SandboxSession``
with:

* three-tier storage — tier-1 host source bind mount, tier-2 native named
  volumes for build artifacts, tier-3 dependency images built outside the
  source tree (``${TOBI_PERSISTENT_ROOT}/tobi-deps``);
* SHA-256-verified tier-3 builds and conservative, label-scoped GC;
* snapshots, fork (readonly / Git worktree / git clone), artifact relay, and
  native package-manager mutations.

All OCI CLI calls go through :mod:`tobi_harness.sandbox.oci_runtime` and
:mod:`tobi_harness.sandbox.oci_build` (argv/env hardening + ``subproc``).
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import shlex
import shutil
import threading
import time
from collections.abc import Mapping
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

from ..errors import (
    INVALID_PARAMS,
    RpcError,
    invalid_params,
    sandbox_env_untrusted,
    sandbox_runtime_unavailable,
)
from ..tools.core import MAX_GREP_MATCHES, MAX_READ_BYTES, resolve_within
from . import env as env_mod
from . import oci_build, oci_lifecycle, oci_runtime, oci_scale
from .local_session import (
    PLUGIN_HOST_UNAVAILABLE,
    PLUGIN_PERMISSION_DENIED,
    LocalOsSandboxSession,
    _uid,
)
from .process_tree import kill_process_tree
from .subproc import spawn_async

DEFAULT_OCI_IMAGE = "ubuntu:24.04"
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return value
    return value


def _set_optional_field(obj: Any, key: str, value: Any) -> None:
    fields = getattr(type(obj), "model_fields", None)
    if isinstance(fields, dict) and key in fields:
        setattr(obj, key, value)
        return
    try:
        object.__setattr__(obj, key, value)
    except Exception:  # noqa: BLE001
        pass


def _runtime_dict(rt: oci_runtime.OciRuntime) -> dict[str, Any]:
    if hasattr(rt, "to_dict"):
        return dict(rt.to_dict())
    return {
        "available": bool(getattr(rt, "available", False)),
        "engine": getattr(rt, "engine", None),
        "version": getattr(rt, "version", None),
        "reason": getattr(rt, "reason", ""),
    }


def _norm_pin_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class OciSandboxBackend(SandboxBackendProto):
    """Built-in ``sandbox-oci`` backend (tier-1/2/3 + Scale API)."""

    def __init__(
        self,
        *,
        backend_id: str = "sandbox-oci",
        name: str = "OCI Sandbox",
        description: str = (
            "Cross-platform OCI sandbox (Apple container / Docker / Podman / WSL2) "
            "with three-tier storage, trusted tier-3 builds, snapshots, and fork."
        ),
        config: Mapping[str, Any] | None = None,
        runtime: oci_runtime.OciRuntime | None = None,
        executor: Any | None = None,
        runtime_detector: Any | None = None,
        state_dir: str | os.PathLike[str] | None = None,
        env_trust_store: Any | None = None,
        persistent_root: str = "/data",
        check_availability_on_create: bool = True,
        build_timeout: float = oci_build.DEFAULT_BUILD_TIMEOUT_S,
        gc_timeout: float = oci_build.DEFAULT_GC_TIMEOUT_S,
    ) -> None:
        self.backend_id = backend_id
        self._config: dict[str, Any] = dict(config or {})
        self._runtime = runtime
        self._executor = executor
        self._runtime_detector = runtime_detector
        self._state_dir = Path(state_dir) if state_dir else None
        self._env_trust_store = env_trust_store
        self._snapshot_store: oci_scale.SnapshotStore | None = None
        self.persistent_root = self._normalize_persistent_root(persistent_root)
        self.check_availability_on_create = bool(check_availability_on_create)
        self._build_timeout = float(build_timeout)
        self._gc_timeout = float(gc_timeout)
        self._lock = threading.RLock()
        self._sessions: dict[str, OciSandboxSession] = {}
        self._thread_sessions: dict[str, str] = {}
        self._fork_instances: dict[str, dict[str, Any]] = {}
        self._relays: set[str] = set()
        self._relay_leases: dict[str, dict[str, Any]] = {}
        self._pending_snapshot_deletes: dict[str, dict[str, Any]] = {}
        self._session_pin_store: oci_lifecycle.SessionPinStore | None = None

        caps = SandboxCapabilities(
            supported_policies=["read-only", "workspace-write", "danger-full-access"],
            supports_network_isolation=True,
            supports_ro_git=True,
            supports_native_checkpoint=False,
            supports_suspend_resume=False,
            supports_port_forward=False,
            supports_file_sync=False,
            supports_pty=False,
            supports_targets=False,
            supports_apply_patch=True,
            supports_grep=True,
            supports_glob=True,
            supports_streaming_exec=True,
        )
        _set_optional_field(caps, "supports_env_build", True)
        _set_optional_field(caps, "supports_snapshots", True)
        _set_optional_field(caps, "supports_fork", True)
        _set_optional_field(caps, "supports_artifact_relay", True)
        _set_optional_field(caps, "persistent_root", self.persistent_root)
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
            supports_file_sync=False,
            supports_pty=False,
            configured=True,
            capabilities=caps,
        )
        for key in (
            "supports_env_build",
            "supports_snapshots",
            "supports_fork",
            "supports_artifact_relay",
        ):
            _set_optional_field(self.info, key, True)
        _set_optional_field(self.info, "persistent_root", self.persistent_root)

    # -- configuration helpers --------------------------------------------
    @staticmethod
    def _normalize_persistent_root(raw: Any) -> str:
        value = str(raw or "/data").strip()
        if not value.startswith("/") or value == "/" or ".." in value.split("/"):
            return "/data"
        return value.rstrip("/") or "/data"

    def _persistent_root_for(self, config: Mapping[str, Any] | None = None) -> str:
        merged = dict(self._config)
        if config:
            merged.update(config)
        return self._normalize_persistent_root(merged.get("persistent_root", self.persistent_root))

    def _detect_config(self) -> dict[str, Any]:
        keys = ("engine", "docker_host", "wsl_distro", "runtime", "oci_runtime")
        return {k: v for k, v in self._config.items() if k in keys and v is not None}

    def _db_path(self) -> Any:
        return getattr(self._env_trust_store, "db_path", None)

    def _snapshots(self) -> oci_scale.SnapshotStore:
        with self._lock:
            if self._snapshot_store is None:
                self._snapshot_store = oci_scale.SnapshotStore(self._state_dir)
            return self._snapshot_store

    def _session_pins(self) -> oci_lifecycle.SessionPinStore:
        with self._lock:
            if self._session_pin_store is None:
                self._session_pin_store = oci_lifecycle.SessionPinStore(self._state_root())
            return self._session_pin_store

    def _state_root(self) -> Path:
        root = self._state_dir or oci_scale.default_state_dir()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _detect_runtime_raw(self) -> oci_runtime.OciRuntime:
        if self._runtime_detector is not None:
            res = self._runtime_detector(self._detect_config())
            if isinstance(res, oci_runtime.OciRuntime):
                return res
            if isinstance(res, Mapping):
                ssh_raw = res.get("ssh_target")
                ssh_target = ssh_raw if isinstance(ssh_raw, oci_runtime.SshTarget) else None
                if ssh_target is None and isinstance(ssh_raw, str) and ssh_raw.strip():
                    try:
                        ssh_target = oci_runtime.parse_ssh_target(ssh_raw)
                    except oci_runtime.OciConfigError:
                        ssh_target = None
                docker_host_raw = res.get("docker_host")
                return oci_runtime.OciRuntime(
                    available=bool(res.get("available")),
                    engine=res.get("engine"),
                    version=str(res.get("version") or ""),
                    binary=res.get("binary"),
                    mode=str(res.get("mode") or "local"),
                    ssh_target=ssh_target,
                    docker_host=str(docker_host_raw) if docker_host_raw is not None else None,
                    reason=str(res.get("reason") or ""),
                    platform=str(res.get("platform") or ""),
                )
            if res is not None:
                return res
        if self._runtime is not None:
            return self._runtime
        if self._executor is not None and getattr(self._executor, "runtime", None) is not None:
            return self._executor.runtime
        return oci_runtime.detect_oci_runtime(self._detect_config())

    def detect_runtime(self) -> dict[str, Any]:
        """Probe the runtime now and return its serialized descriptor."""
        try:
            rt = self._detect_runtime_raw()
            return _runtime_dict(rt)
        except oci_runtime.OciConfigError as exc:
            return {"available": False, "engine": None, "version": None, "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "engine": None, "version": None, "reason": str(exc)}

    def env_runtime_info(self) -> dict[str, Any]:
        return self.detect_runtime()

    def probe_runtime(self) -> dict[str, Any]:
        return self.detect_runtime()

    def _require_runtime(self) -> oci_runtime.OciRuntime:
        try:
            rt = self._detect_runtime_raw()
        except oci_runtime.OciConfigError as exc:
            raise invalid_params(str(exc), {"backend_id": self.backend_id}) from exc
        if not getattr(rt, "available", False):
            reason = getattr(rt, "reason", "") or "No usable OCI runtime available"
            raise sandbox_runtime_unavailable(
                f"OCI runtime unavailable: {reason}",
                _runtime_dict(rt),
            )
        return rt

    def _require_host_bind_runtime(self, runtime: Any, action: str) -> None:
        if oci_lifecycle.runtime_is_ssh(runtime):
            raise sandbox_runtime_unavailable(
                f"OCI {action} requires host bind mounts, which are not supported "
                "for remote SSH OCI runtimes without workspace synchronization",
                oci_lifecycle.runtime_error_data(runtime),
            )

    def _workspace_env_sha(self, workspace_root: str) -> str | None:
        try:
            loaded = env_mod.load_env_config(workspace_root)
        except env_mod.EnvContractError:
            return None
        if loaded is None:
            return None
        return str(loaded[2]) if len(loaded) > 2 else None

    def _verify_session_pin(
        self,
        pin: Mapping[str, Any],
        *,
        thread_id: str,
        workspace_root: str,
        image: str,
        contract: Any,
        env_hash: str | None,
    ) -> None:
        recorded_backend = pin.get("backend_id")
        if recorded_backend and str(recorded_backend) != self.backend_id:
            raise invalid_params(
                "Sandbox session backend changed since creation",
                {
                    "thread_id": thread_id,
                    "expected_backend_id": str(recorded_backend),
                    "backend_id": self.backend_id,
                },
            )
        expected_ws = str(pin.get("workspace_root") or "")
        if expected_ws and expected_ws != workspace_root:
            raise invalid_params(
                "Sandbox session workspace changed since creation",
                {
                    "thread_id": thread_id,
                    "expected_workspace_root": expected_ws,
                    "workspace_root": workspace_root,
                },
            )
        current_digest = oci_lifecycle.contract_digest(contract)
        expected_env = pin.get("env_hash")
        expected_digest = pin.get("contract_digest")
        if _norm_pin_value(expected_env) != _norm_pin_value(env_hash) or _norm_pin_value(
            expected_digest
        ) != _norm_pin_value(current_digest):
            current_sha = self._workspace_env_sha(workspace_root)
            raise sandbox_env_untrusted(
                workspace_root,
                sha256=current_sha,
                recorded=pin.get("env_file_sha"),
                data={
                    "thread_id": thread_id,
                    "expected_env_hash": expected_env,
                    "resolved_env_hash": env_hash,
                    "expected_contract_digest": expected_digest,
                    "resolved_contract_digest": current_digest,
                    "expected_image": pin.get("image"),
                    "resolved_image": image,
                },
            )
        if _norm_pin_value(pin.get("image")) != _norm_pin_value(image):
            raise invalid_params(
                f"Sandbox session image changed since creation: expected "
                f"{pin.get('image')!r}, resolved {image!r}",
                {
                    "thread_id": thread_id,
                    "expected_image": pin.get("image"),
                    "resolved_image": image,
                },
            )

    def _session_pin_record(
        self,
        *,
        thread_id: str,
        workspace_root: str,
        image: str,
        contract: Any,
        env_hash: str | None,
    ) -> dict[str, Any]:
        return {
            "version": 1,
            "thread_id": str(thread_id),
            "backend_id": self.backend_id,
            "workspace_root": workspace_root,
            "image": image,
            "env_hash": env_hash,
            "contract_digest": oci_lifecycle.contract_digest(contract),
            "artifacts": oci_lifecycle.artifact_roots(contract),
            "created_at": time.time(),
        }

    def _require_executor(self) -> Any:
        if self._executor is not None:
            return self._executor
        rt = self._require_runtime()
        return oci_build.OciCliExecutor(rt)

    def _optional_executor(self) -> Any | None:
        try:
            return self._require_executor()
        except RpcError:
            return None

    def _load_trusted_contract(self, workspace_root: str) -> tuple[env_mod.EnvConfig, str] | None:
        return oci_build.load_optional_contract(
            workspace_root,
            trust_store=self._env_trust_store,
            db_path=self._db_path(),
        )

    def _load_raw_contract(self, workspace_root: str) -> env_mod.EnvConfig | None:
        try:
            loaded = env_mod.load_env_config(workspace_root)
        except env_mod.EnvContractError:
            return None
        return loaded[0] if loaded is not None else None

    async def _resolve_image_for_workspace(
        self,
        workspace_root: str,
        *,
        config: Mapping[str, Any] | None = None,
        contract: env_mod.EnvConfig | None = None,
        env_hash: str | None = None,
    ) -> tuple[str, env_mod.EnvConfig | None, str | None]:
        """Resolve image: built tier-3 base when present, else base image."""
        executor = self._optional_executor()
        trusted = self._load_trusted_contract(workspace_root)
        if contract is None and trusted is not None:
            contract = trusted[0]
        if env_hash is None and trusted is not None:
            env_hash = trusted[1]
        explicit = str((config or {}).get("image") or "").strip()
        if explicit:
            return explicit, contract, env_hash
        if contract is not None and env_hash and executor is not None:
            built = await asyncio.to_thread(
                oci_build.env_base_status, executor, workspace_root, env_hash
            )
            ref = built.get("image_ref")
            if built.get("up_to_date") and ref:
                return str(ref), contract, env_hash
        base = str((contract.base if contract is not None else "") or DEFAULT_OCI_IMAGE)
        return base, contract, env_hash

    # -- registry helpers --------------------------------------------------
    def _register_session(self, session: OciSandboxSession) -> None:
        with self._lock:
            self._sessions[session.session_id] = session
            if session.thread_id:
                self._thread_sessions[session.thread_id] = session.session_id

    def _session_for_thread(self, thread_id: str) -> OciSandboxSession | None:
        with self._lock:
            sid = self._thread_sessions.get(thread_id)
            if sid:
                return self._sessions.get(sid)
            for session in self._sessions.values():
                if session.thread_id == thread_id:
                    return session
        return None

    def _active_env_hashes(self, workspace_root: str | None = None) -> set[str]:
        ws = str(Path(workspace_root).expanduser().resolve()) if workspace_root else None
        out: set[str] = set()
        with self._lock:
            for session in self._sessions.values():
                if not session.env_hash:
                    continue
                if ws is None or session.workspace_root == ws:
                    out.add(str(session.env_hash))
        return out

    def _active_containers(self) -> set[str]:
        out: set[str] = set()
        with self._lock:
            for session in self._sessions.values():
                out.update(getattr(session, "_active_containers", set()))
        return out

    def _active_volumes(self) -> set[str]:
        out: set[str] = set()
        with self._lock:
            for session in self._sessions.values():
                out.update(session.tier2_volumes())
                if session.relay_id:
                    out.add(oci_build.relay_volume_name(session.relay_id))
            for relay_id in self._relays:
                out.add(oci_build.relay_volume_name(relay_id))
            for relay_id in self._relay_leases:
                out.add(oci_build.relay_volume_name(relay_id))
        return out

    def _protected_relay_ids(self) -> set[str]:
        with self._lock:
            return set(self._relays) | set(self._relay_leases)

    # -- relay leases / temporary resource cleanup -------------------------
    def _acquire_relay_lease(
        self,
        relay_id: str,
        *,
        workspace_root: str,
        owner: str,
        kind: str = "fork",
        created: bool = True,
    ) -> None:
        ws = str(Path(workspace_root).expanduser().resolve())
        with self._lock:
            lease = self._relay_leases.get(relay_id)
            if lease is None:
                lease = {
                    "relay_id": relay_id,
                    "workspace_root": ws,
                    "allowed_workspaces": {ws},
                    "owners": set(),
                    "kind": kind,
                    "created": bool(created),
                }
                self._relay_leases[relay_id] = lease
            else:
                lease.setdefault("allowed_workspaces", {ws}).add(ws)
                lease.setdefault("owners", set())
            owners = lease.get("owners")
            if isinstance(owners, set):
                owners.add(str(owner))
            self._relays.add(relay_id)

    def _attach_relay_workspace_and_owner(
        self, relay_id: str, workspace_root: str, owner: str
    ) -> None:
        ws = str(Path(workspace_root).expanduser().resolve())
        with self._lock:
            lease = self._relay_leases.get(relay_id)
            if lease is None:
                return
            allowed = lease.setdefault("allowed_workspaces", set())
            if isinstance(allowed, set):
                allowed.add(ws)
            owners = lease.get("owners")
            if isinstance(owners, set):
                owners.add(str(owner))

    def _detach_relay_owner_token(self, relay_id: str, owner: str) -> None:
        with self._lock:
            lease = self._relay_leases.get(relay_id)
            if lease is None:
                return
            owners = lease.get("owners")
            if isinstance(owners, set):
                owners.discard(str(owner))

    def _detach_relay_owner(self, relay_id: str | None, owner: str) -> dict[str, Any] | None:
        if not relay_id:
            return None
        with self._lock:
            lease = self._relay_leases.get(relay_id)
            if lease is None:
                self._relays.discard(relay_id)
                return None
            owners = lease.get("owners")
            if isinstance(owners, set):
                owners.discard(str(owner))
                if owners:
                    return None
            self._relay_leases.pop(relay_id, None)
            self._relays.discard(relay_id)
            return dict(lease)

    async def _cleanup_relay_lease_record(
        self, relay_id: str | None, lease: Mapping[str, Any] | None
    ) -> None:
        if not relay_id or not lease or not lease.get("created", True):
            return
        ws = str(lease.get("workspace_root") or "")
        if not ws:
            return
        executor = self._optional_executor()
        if executor is None:
            return
        try:
            await asyncio.to_thread(
                oci_lifecycle.remove_volume_confirmed,
                executor,
                oci_build.relay_volume_name(relay_id),
                role="relay",
                workspace_slug=oci_build.workspace_slug(ws),
                required_labels={oci_build.RELAY_LABEL: relay_id},
            )
        except Exception:  # noqa: BLE001
            pass

    async def _release_relay_lease(
        self, relay_id: str | None, *, remove_volume: bool = False
    ) -> None:
        if not relay_id:
            return
        with self._lock:
            lease = self._relay_leases.pop(relay_id, None)
            self._relays.discard(relay_id)
        if remove_volume and lease is not None:
            await self._cleanup_relay_lease_record(relay_id, lease)

    def _scope_rels_for(
        self, contract: Any, archives: Mapping[str, str] | None = None
    ) -> list[str]:
        rels: list[str] = []
        for rel in oci_lifecycle.artifact_roots(contract):
            text = str(rel)
            if text not in rels:
                rels.append(text)
        for rel in (archives or {}).keys():
            text = str(rel)
            if text not in rels:
                rels.append(text)
        return rels

    def _remove_scope_volumes_sync(
        self,
        executor: Any,
        *,
        workspace_root: str,
        scope_id: str,
        rels: list[str],
    ) -> None:
        if executor is None or not workspace_root or not scope_id or not rels:
            return
        slug = oci_build.workspace_slug(workspace_root)
        for rel in rels:
            try:
                vol = oci_build.tier2_volume_name(workspace_root, rel, scope_id=scope_id)
                oci_lifecycle.remove_volume_confirmed(
                    executor,
                    vol,
                    role="tier2",
                    workspace_slug=slug,
                    required_labels={oci_build.TIER2_LABEL: rel},
                )
            except Exception:  # noqa: BLE001
                continue

    def _cleanup_fork_path_sync(self, mode: str, source_root: str, created_path: Any) -> bool:
        if not created_path:
            return False
        return oci_lifecycle.safe_cleanup_fork_path(
            mode, source_root, str(created_path), self._state_root() / "forks"
        )

    async def _cleanup_fork_resources(
        self,
        record: Mapping[str, Any],
        *,
        executor: Any | None = None,
    ) -> None:
        run_executor = executor if executor is not None else self._optional_executor()
        workspace_root = str(record.get("workspace_root") or "")
        scope_id = str(record.get("scope_id") or record.get("instance_id") or "")
        rels = [str(rel) for rel in (record.get("scope_rels") or [])]
        if run_executor is not None and workspace_root and scope_id and rels:
            try:
                await asyncio.to_thread(
                    self._remove_scope_volumes_sync,
                    run_executor,
                    workspace_root=workspace_root,
                    scope_id=scope_id,
                    rels=rels,
                )
            except Exception:  # noqa: BLE001
                pass
        mode = str(record.get("mode") or "")
        source_root = str(record.get("source_root") or "")
        created_path = record.get("created_path")
        if created_path:
            try:
                await asyncio.to_thread(
                    self._cleanup_fork_path_sync, mode, source_root, created_path
                )
            except Exception:  # noqa: BLE001
                pass

    async def _cleanup_fork_instance(self, instance_id: str) -> bool:
        with self._lock:
            record = self._fork_instances.pop(instance_id, None)
        if record is None:
            return False
        await self._cleanup_fork_resources(record)
        return True

    async def destroy_fork_instance(self, instance_id: str) -> bool:
        """Destroy one successful fork instance and its temporary resources."""
        with self._lock:
            record = self._fork_instances.get(instance_id)
        if record is None:
            return False
        sid = record.get("session_id")
        with self._lock:
            session = self._sessions.get(str(sid)) if sid else None
        if session is not None:
            await session.destroy()
        else:
            await self._cleanup_fork_instance(instance_id)
        return True

    # -- snapshot in-use protection ----------------------------------------
    def _snapshot_in_use(self, snapshot_id: str, image_ref: str | None = None) -> bool:
        with self._lock:
            sessions = list(self._sessions.values())
            fork_records = list(self._fork_instances.values())
        for session in sessions:
            if getattr(session, "snapshot_id", None) == snapshot_id:
                return True
            if image_ref and getattr(session, "image", None) == image_ref:
                return True
        for record in fork_records:
            if record.get("snapshot_id") == snapshot_id:
                return True
            if image_ref and record.get("image_ref") == image_ref:
                return True
        return False

    async def _maybe_finalize_pending_snapshots(self, *, force: bool = False) -> None:
        with self._lock:
            pending = list(self._pending_snapshot_deletes.items())
        for snapshot_id, record in pending:
            if not force and self._snapshot_in_use(snapshot_id, record.get("image_ref")):
                continue
            with self._lock:
                self._pending_snapshot_deletes.pop(snapshot_id, None)
            image_ref = record.get("image_ref")
            executor = self._optional_executor()
            if image_ref and executor is not None:
                try:
                    await asyncio.to_thread(
                        executor.run,
                        ["image", "rm", str(image_ref)],
                        timeout=self._gc_timeout,
                    )
                except Exception:  # noqa: BLE001
                    pass
            archive_dir = record.get("archive_dir")
            if archive_dir:
                try:
                    await asyncio.to_thread(shutil.rmtree, str(archive_dir), True)
                except Exception:  # noqa: BLE001
                    pass

    # -- session unregister / release --------------------------------------
    def _unregister_session(self, session: OciSandboxSession) -> None:
        with self._lock:
            sid = getattr(session, "session_id", "")
            if sid and self._sessions.get(sid) is session:
                self._sessions.pop(sid, None)
            tid = getattr(session, "thread_id", "")
            if tid and self._thread_sessions.get(tid) == sid:
                self._thread_sessions.pop(tid, None)

    async def _release_session_resources(self, session: OciSandboxSession) -> None:
        self._unregister_session(session)
        fork_iid = getattr(session, "fork_instance_id", None)
        if fork_iid:
            await self._cleanup_fork_instance(str(fork_iid))
        released_lease = self._detach_relay_owner(
            getattr(session, "relay_id", None),
            getattr(session, "session_id", ""),
        )
        if released_lease is not None:
            await self._cleanup_relay_lease_record(
                getattr(session, "relay_id", None), released_lease
            )
        await self._maybe_finalize_pending_snapshots()

    # -- session factory ---------------------------------------------------
    async def create_session(
        self,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy = "workspace-write",
        config: dict[str, Any] | None = None,
    ) -> OciSandboxSession:
        merged = dict(self._config)
        if config:
            merged.update(config)
        if self.check_availability_on_create:
            runtime = self._require_runtime()
        elif self._executor is None:
            runtime = self._require_runtime()
        else:
            runtime = self._detect_runtime_raw()
        self._require_host_bind_runtime(runtime, f"session creation for {thread_id!r}")
        executor = self._require_executor()
        image, contract, env_hash = await self._resolve_image_for_workspace(
            workspace_root, config=merged
        )
        ws_resolved = str(Path(workspace_root).expanduser().resolve())
        thread_key = str(thread_id)
        pins = self._session_pins()
        pin = pins.get(thread_key)
        if pin is not None:
            self._verify_session_pin(
                pin,
                thread_id=thread_key,
                workspace_root=ws_resolved,
                image=image,
                contract=contract,
                env_hash=env_hash,
            )
        session = OciSandboxSession(
            thread_id=thread_id,
            workspace_root=workspace_root,
            policy=policy,
            backend_id=self.backend_id,
            runtime=runtime,
            executor=executor,
            image=image,
            contract=contract,
            env_hash=env_hash,
            persistent_root=self._persistent_root_for(merged),
            backend=self,
            network=merged.get("network"),
            allow_network=bool(merged.get("allow_network", False)),
            memory_limit=merged.get("memory_limit"),
            cpus=merged.get("cpus"),
            pids_limit=merged.get("pids_limit"),
        )
        if pin is None:
            pins.put(
                thread_key,
                self._session_pin_record(
                    thread_id=thread_key,
                    workspace_root=ws_resolved,
                    image=image,
                    contract=contract,
                    env_hash=env_hash,
                ),
            )
        self._register_session(session)
        return session

    # -- Scale API: tier-3 build / GC --------------------------------------
    def _build_secrets(self, config: Mapping[str, Any] | None) -> dict[str, str]:
        merged = dict(self._config)
        if config:
            merged.update(config)
        raw = merged.get("build_secrets")
        if not isinstance(raw, Mapping):
            return {}
        return {str(k): str(v) for k, v in raw.items()}

    async def env_build(
        self,
        workspace_root: str,
        env_hash: str,
        contract: Any = None,
        *,
        config: dict[str, Any] | None = None,
        force: bool = False,
        on_log: Any = None,
    ) -> dict[str, Any]:
        """Build the tier-3 base only after re-verifying SHA-256 trust."""
        ws = str(Path(workspace_root).expanduser().resolve())
        runtime = self._detect_runtime_raw()
        self._require_host_bind_runtime(runtime, "environment build")
        file_sha: str | None = None
        try:
            cfg, _raw, file_sha, computed = await asyncio.to_thread(
                oci_build.resolve_trusted_contract,
                ws,
                env_hash=env_hash or None,
                trust_store=self._env_trust_store,
                db_path=self._db_path(),
            )
        except env_mod.EnvUntrustedError as exc:
            data = dict(getattr(exc, "data", {}) or {})
            raise sandbox_env_untrusted(
                ws,
                sha256=data.get("sha256") or file_sha,
                recorded=data.get("recorded_sha256"),
                data=data,
            ) from exc
        except env_mod.EnvContractError as exc:
            raise invalid_params(str(exc), getattr(exc, "data", None)) from exc
        executor = self._require_executor()
        persistent_root = self._persistent_root_for(config)
        res = await asyncio.to_thread(
            oci_build.build_env_base,
            executor,
            ws,
            cfg,
            computed,
            force=bool(force),
            persistent_root=persistent_root,
            build_secrets=self._build_secrets(config),
            timeout=self._build_timeout,
            on_log=None,
        )
        logs = str(res.get("logs") or "")
        if on_log is not None and logs:
            for line in logs.splitlines():
                try:
                    cb_res = on_log(line)
                    if inspect.isawaitable(cb_res):
                        await cb_res
                except Exception:  # noqa: BLE001
                    break
        out = dict(res)
        out.setdefault("logs", logs)
        out.setdefault("env_hash", computed)
        out.setdefault("gc_removed", [])
        return out

    async def env_gc(
        self,
        workspace_root: str | None = None,
        env_hash: str | None = None,
        *,
        config: dict[str, Any] | None = None,
        prune_orphans: bool = True,
    ) -> dict[str, Any]:
        """Safely GC old managed tier-3 images and orphaned managed resources."""
        executor = self._require_executor()
        ws = str(Path(workspace_root).expanduser().resolve()) if workspace_root else None
        keep_previous = 1
        current_hash = env_hash or None
        if ws:
            trusted = self._load_trusted_contract(ws)
            if trusted is not None:
                keep_previous = trusted[0].gc.keep_previous_bases
                if not current_hash:
                    current_hash = trusted[1]
            elif isinstance(config, Mapping) and "keep_previous_bases" in config:
                try:
                    keep_previous = max(0, int(config["keep_previous_bases"]))
                except (TypeError, ValueError):
                    keep_previous = 1
        protected_hashes = self._active_env_hashes(ws)
        if env_hash:
            protected_hashes.add(env_hash)
        protected_volumes = self._active_volumes()
        protected_containers = set(self._active_containers()) | {
            f"relay:{rid}" for rid in self._protected_relay_ids()
        }
        try:
            return await asyncio.to_thread(
                oci_build.env_gc,
                executor,
                ws,
                current_hash=current_hash,
                keep_previous=keep_previous,
                prune_orphans=bool(prune_orphans),
                protected_hashes=protected_hashes,
                protected_containers=protected_containers,
                protected_volumes=protected_volumes,
                timeout=self._gc_timeout,
            )
        except oci_build.OciBuildError as exc:
            raise invalid_params(str(exc)) from exc

    async def env_base_status(self, workspace_root: str, env_hash: str | None) -> dict[str, Any]:
        executor = self._optional_executor()
        if executor is None:
            return {"image_ref": None, "up_to_date": False, "present": False}
        try:
            return await asyncio.to_thread(
                oci_build.env_base_status, executor, workspace_root, env_hash
            )
        except Exception:  # noqa: BLE001
            return {"image_ref": None, "up_to_date": False, "present": False}

    async def env_gc_candidates(self, workspace_root: str) -> list[str]:
        executor = self._optional_executor()
        if executor is None or not workspace_root:
            return []
        keep_previous = 1
        trusted = self._load_trusted_contract(workspace_root)
        if trusted is not None:
            keep_previous = trusted[0].gc.keep_previous_bases
        try:
            return await asyncio.to_thread(
                oci_build.env_gc_candidates,
                executor,
                workspace_root,
                keep_previous=keep_previous,
                protected_hashes=self._active_env_hashes(workspace_root),
            )
        except Exception:  # noqa: BLE001
            return []

    # -- Scale API: packages ------------------------------------------------
    async def packages_list(
        self, workspace_root: str, *, config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ws = str(Path(workspace_root).expanduser().resolve())
        contract = self._load_raw_contract(ws)
        res = await asyncio.to_thread(oci_build.list_packages, ws, contract)
        return {"managers": list(res.get("managers") or [])}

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
        ws = str(Path(workspace_root).expanduser().resolve())
        runtime = self._detect_runtime_raw()
        self._require_host_bind_runtime(runtime, "package mutation")
        mgr = str(manager or "").strip().lower()
        executor = None if mgr == "pip" else self._require_executor()
        image = None
        if executor is not None:
            try:
                image, _contract, _hash = await self._resolve_image_for_workspace(ws, config=config)
            except Exception:  # noqa: BLE001
                image = None
        try:
            return await asyncio.to_thread(
                oci_build.mutate_packages,
                executor,
                ws,
                manager,
                action,
                packages,
                dev=bool(dev),
                image=image,
            )
        except oci_build.OciBuildError as exc:
            raise invalid_params(str(exc)) from exc

    # -- Scale API: snapshots ----------------------------------------------
    async def snapshot_list(
        self, workspace_root: str | None = None, *, config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        executor = self._optional_executor()
        try:
            snaps = await asyncio.to_thread(
                oci_scale.list_snapshots,
                executor,
                self._snapshots(),
                backend_id=self.backend_id,
                workspace_root=workspace_root,
            )
        except oci_scale.OciScaleError as exc:
            raise invalid_params(str(exc)) from exc
        return {"snapshots": snaps}

    def _verify_snapshot_metadata(
        self,
        entry: Mapping[str, Any],
        *,
        expected_head: str | None,
        expected_digest: str | None,
        expected_artifacts: list[str],
    ) -> None:
        if not isinstance(entry, Mapping):
            raise invalid_params("Snapshot metadata is invalid")
        recorded_head = oci_lifecycle.normalize_optional(entry.get("git_head"))
        if recorded_head is not None:
            recorded_head = recorded_head.lower()
        exp_head = (
            oci_lifecycle.normalize_optional(expected_head).lower()
            if oci_lifecycle.normalize_optional(expected_head)
            else None
        )
        if recorded_head != exp_head:
            raise invalid_params(
                f"Snapshot git HEAD metadata mismatch: recorded "
                f"{entry.get('git_head')!r}, expected {expected_head!r}",
                {
                    "recorded_git_head": entry.get("git_head"),
                    "expected_git_head": expected_head,
                },
            )
        recorded_digest = oci_lifecycle.normalize_optional(entry.get("contract_digest"))
        exp_digest = oci_lifecycle.normalize_optional(expected_digest)
        if recorded_digest != exp_digest:
            raise invalid_params(
                f"Snapshot contract metadata mismatch: recorded "
                f"{entry.get('contract_digest')!r}, expected {expected_digest!r}",
                {
                    "recorded_contract_digest": entry.get("contract_digest"),
                    "expected_contract_digest": expected_digest,
                },
            )
        raw_artifacts = entry.get("artifacts")
        if isinstance(raw_artifacts, (list, tuple, set)):
            recorded_artifacts = [str(x) for x in raw_artifacts]
        else:
            recorded_artifacts = None
        expected_list = [str(x) for x in expected_artifacts]
        if recorded_artifacts is None or sorted(recorded_artifacts) != sorted(expected_list):
            raise invalid_params(
                "Snapshot artifacts metadata mismatch",
                {
                    "recorded_artifacts": raw_artifacts,
                    "expected_artifacts": expected_list,
                },
            )

    async def snapshot_save(
        self,
        thread_id: str,
        workspace_root: str,
        name: str,
        *,
        include_tier2: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self._session_for_thread(thread_id)
        runtime = getattr(session, "runtime", None) if session is not None else None
        if runtime is None:
            runtime = self._detect_runtime_raw()
        self._require_host_bind_runtime(runtime, "snapshot save")
        executor = self._require_executor()
        ws = (
            session.workspace_root
            if session is not None
            else str(Path(workspace_root).expanduser().resolve())
        )
        if session is not None:
            image = session.image
            env_hash = session.env_hash
            contract = session.contract
            scope_id = session.scope_id
        else:
            image, contract, env_hash = await self._resolve_image_for_workspace(ws)
            scope_id = None
        expected_head = await asyncio.to_thread(oci_lifecycle.resolve_git_head, ws)
        expected_digest = oci_lifecycle.contract_digest(contract)
        expected_artifacts = oci_lifecycle.artifact_roots(contract)
        try:
            entry = await asyncio.to_thread(
                oci_scale.save_snapshot,
                executor,
                self._snapshots(),
                backend_id=self.backend_id,
                thread_id=thread_id,
                workspace_root=ws,
                name=name,
                include_tier2=bool(include_tier2),
                image=image,
                env_hash=env_hash,
                contract=contract,
                scope_id=scope_id,
            )
        except oci_scale.OciScaleError as exc:
            raise invalid_params(str(exc)) from exc
        self._verify_snapshot_metadata(
            entry,
            expected_head=expected_head,
            expected_digest=expected_digest,
            expected_artifacts=expected_artifacts,
        )
        return oci_scale.public_snapshot(entry)

    async def snapshot_delete(
        self, snapshot_id: str, *, config: dict[str, Any] | None = None
    ) -> bool:
        entry = self._snapshots().get(snapshot_id)
        if (
            entry is not None
            and str(entry.get("backend_id") or "") == self.backend_id
            and self._snapshot_in_use(snapshot_id, entry.get("image_ref"))
        ):
            removed = self._snapshots().remove(snapshot_id)
            if removed is None:
                return False
            with self._lock:
                self._pending_snapshot_deletes[snapshot_id] = {
                    "image_ref": removed.get("image_ref"),
                    "archive_dir": str(self._snapshots().archives_dir(snapshot_id)),
                }
            return True
        executor = self._require_executor()
        try:
            return await asyncio.to_thread(
                oci_scale.delete_snapshot,
                executor,
                self._snapshots(),
                backend_id=self.backend_id,
                snapshot_id=snapshot_id,
            )
        except oci_scale.OciScaleError as exc:
            raise invalid_params(str(exc)) from exc

    # -- Scale API: artifacts ----------------------------------------------
    async def artifact_export(
        self,
        thread_id: str,
        workspace_root: str,
        paths: list[str] | None = None,
        destination: str = "host",
        *,
        config: dict[str, Any] | None = None,
        readonly: bool = False,
    ) -> dict[str, Any]:
        session = self._session_for_thread(thread_id)
        effective_readonly = bool(readonly)
        runtime = getattr(session, "runtime", None) if session is not None else None
        if session is not None:
            effective_readonly = effective_readonly or session._effective_readonly()
        if runtime is None:
            runtime = self._detect_runtime_raw()
        if destination == "host" and effective_readonly:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "read-only sandbox policy forbids exporting artifacts to the host workspace",
                {
                    "policy": getattr(session, "policy", "read-only")
                    if session is not None
                    else "read-only",
                    "destination": destination,
                },
            )
        if destination == "host":
            self._require_host_bind_runtime(runtime, "artifact export to host")
        executor = self._require_executor()
        ws = (
            session.workspace_root
            if session is not None
            else str(Path(workspace_root).expanduser().resolve())
        )
        if session is not None:
            image = session.image
            contract = session.contract
            scope_id = session.scope_id
        else:
            image, contract, _env_hash = await self._resolve_image_for_workspace(ws)
            scope_id = None
        try:
            result = await asyncio.to_thread(
                oci_scale.export_artifacts,
                executor,
                thread_id=thread_id,
                workspace_root=ws,
                contract=contract,
                paths=paths,
                destination=destination,
                image=image,
                scope_id=scope_id,
            )
        except oci_scale.OciScaleError as exc:
            raise invalid_params(str(exc)) from exc
        if destination == "relay" and isinstance(result, Mapping):
            relay_id = str(result.get("relay_id") or "")
            if relay_id:
                self._acquire_relay_lease(
                    relay_id,
                    workspace_root=ws,
                    owner=f"export:{thread_id}",
                    kind="export",
                    created=True,
                )
        return result

    async def artifact_import(
        self,
        thread_id: str,
        workspace_root: str,
        relay_id: str,
        paths: list[str] | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self._session_for_thread(thread_id)
        ws = (
            session.workspace_root
            if session is not None
            else str(Path(workspace_root).expanduser().resolve())
        )
        with self._lock:
            lease_raw = self._relay_leases.get(str(relay_id))
            lease = dict(lease_raw) if lease_raw is not None else None
        if lease is not None:
            allowed = lease.get("allowed_workspaces") or {lease.get("workspace_root")}
            allowed_norm = {str(Path(str(item)).expanduser().resolve()) for item in allowed if item}
            if ws not in allowed_norm:
                raise RpcError(
                    PLUGIN_PERMISSION_DENIED,
                    "Relay belongs to a different workspace",
                    {
                        "relay_id": relay_id,
                        "workspace_root": ws,
                        "relay_workspace_root": lease.get("workspace_root"),
                    },
                )
        executor = self._require_executor()
        if session is not None:
            image = session.image
            contract = session.contract
            scope_id = session.scope_id
        else:
            image, contract, _env_hash = await self._resolve_image_for_workspace(ws)
            scope_id = None
        kwargs: dict[str, Any] = {
            "thread_id": thread_id,
            "workspace_root": ws,
            "contract": contract,
            "relay_id": relay_id,
            "paths": paths,
            "image": image,
            "scope_id": scope_id,
        }
        if lease is not None and lease.get("workspace_root"):
            try:
                sig = inspect.signature(oci_scale.import_artifacts)
                if "relay_workspace_root" in sig.parameters:
                    kwargs["relay_workspace_root"] = lease.get("workspace_root")
            except (TypeError, ValueError):
                pass
        try:
            result = await asyncio.to_thread(
                oci_scale.import_artifacts,
                executor,
                **kwargs,
            )
        except oci_scale.OciScaleError as exc:
            raise invalid_params(str(exc)) from exc
        if lease is not None and lease.get("kind") == "export":
            await self._release_relay_lease(str(relay_id), remove_volume=False)
        return result

    # -- tier-2 volume copy helpers (fork) ----------------------------------
    def _copy_tier2_scope_sync(
        self,
        executor: Any,
        *,
        src_ws: str,
        src_scope: str | None,
        dst_ws: str,
        dst_scope: str,
        contract: env_mod.EnvConfig,
        image: str,
        thread_id: str,
    ) -> None:
        for idx, rel in enumerate(oci_scale.artifact_roots(contract)):
            src_vol = oci_build.tier2_volume_name(src_ws, rel, scope_id=src_scope)
            if oci_build.inspect_volume(executor, src_vol) is None:
                continue
            dst_vol = oci_build.tier2_volume_name(dst_ws, rel, scope_id=dst_scope)
            oci_build.ensure_volume(
                executor,
                dst_vol,
                oci_build.helper_labels(
                    role="tier2",
                    workspace=oci_build.workspace_slug(dst_ws),
                    extra={"tobi.tier2": rel},
                ),
            )
            labels = oci_build.helper_labels(
                role="helper",
                workspace=oci_build.workspace_slug(dst_ws),
                session_id=thread_id,
                extra={"tobi.ephemeral": "true"},
            )
            args = oci_build.build_run_argv(
                name=oci_build.sanitize_name(
                    f"tobi-fork-copy-{idx}-{oci_build.new_instance_id()}",
                    prefix="tobi-helper",
                ),
                image=image,
                inner_args=["/bin/sh", "-c", "cp -a /src/. /dst/"],
                labels=labels,
                mounts=[(src_vol, "/src", True), (dst_vol, "/dst", False)],
                tmpfs=("/tmp:rw",),
                cap_drop_all=True,
                no_new_privileges=True,
            )
            proc = executor.run(args, timeout=self._gc_timeout * 5)
            if int(getattr(proc, "returncode", 1)) != 0:
                detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
                raise oci_scale.OciScaleError(
                    f"Unable to copy tier-2 volume {rel!r}: {detail[:200]}"
                )

    def _seed_relay_from_scope_sync(
        self,
        executor: Any,
        *,
        ws: str,
        scope_id: str | None,
        contract: env_mod.EnvConfig,
        relay_vol: str,
        image: str,
        thread_id: str,
    ) -> None:
        for idx, rel in enumerate(oci_scale.artifact_roots(contract)):
            src_vol = oci_build.tier2_volume_name(ws, rel, scope_id=scope_id)
            if oci_build.inspect_volume(executor, src_vol) is None:
                continue
            dest = shlex.quote(f"/dst/{rel}")
            labels = oci_build.helper_labels(
                role="helper",
                workspace=oci_build.workspace_slug(ws),
                session_id=thread_id,
                extra={"tobi.ephemeral": "true"},
            )
            args = oci_build.build_run_argv(
                name=oci_build.sanitize_name(
                    f"tobi-relay-seed-{idx}-{oci_build.new_instance_id()}",
                    prefix="tobi-helper",
                ),
                image=image,
                inner_args=[
                    "/bin/sh",
                    "-c",
                    f"mkdir -p {dest} && cp -a /src/. {dest}/",
                ],
                labels=labels,
                mounts=[(src_vol, "/src", True), (relay_vol, "/dst", False)],
                tmpfs=("/tmp:rw",),
                cap_drop_all=True,
                no_new_privileges=True,
            )
            proc = executor.run(args, timeout=self._gc_timeout * 5)
            if int(getattr(proc, "returncode", 1)) != 0:
                detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
                raise oci_scale.OciScaleError(f"Unable to seed relay from {rel!r}: {detail[:200]}")

    # -- Scale API: fork ----------------------------------------------------
    def _prepare_fork_kwargs(self, *, snapshot_commit: str | None, runtime: Any) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        try:
            sig = inspect.signature(oci_scale.prepare_fork_workspace)
            if "base_ref" in sig.parameters and snapshot_commit:
                kwargs["base_ref"] = snapshot_commit
            if "runtime" in sig.parameters:
                kwargs["runtime"] = runtime
        except (TypeError, ValueError):
            kwargs = {}
        return kwargs

    async def fork(
        self,
        *,
        source_thread_id: str | None = None,
        snapshot_id: str | None = None,
        count: int = 1,
        workspace_mode: str = "worktree",
        relay_artifacts: bool = False,
        workspace_root: str = "",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if bool(source_thread_id) == bool(snapshot_id):
            raise invalid_params("provide exactly one of source_thread_id or snapshot_id")
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 64:
            raise invalid_params("count must be an integer between 1 and 64")
        if workspace_mode not in {"worktree", "readonly", "git_clone"}:
            raise invalid_params("workspace_mode must be worktree, readonly, or git_clone")
        executor = self._require_executor()
        runtime = self._detect_runtime_raw()
        if not getattr(runtime, "available", False):
            raise sandbox_runtime_unavailable(
                "OCI runtime unavailable for fork", _runtime_dict(runtime)
            )
        self._require_host_bind_runtime(runtime, "fork")
        archive_dir: Path | None = None
        archives: dict[str, str] = {}
        src_session: OciSandboxSession | None = None
        source_readonly = False
        snapshot_commit: str | None = None
        relay_id: str | None = None
        relay_vol: str | None = None
        relay_owner = f"fork-run:{oci_build.new_instance_id()}"
        relay_lease_acquired = False
        created_instances: list[dict[str, Any]] = []
        created_paths: list[tuple[str, str, str | None]] = []
        created_scope_records: list[dict[str, Any]] = []
        sessions_created: list[OciSandboxSession] = []
        initial_instances = set(self._fork_instances)
        fork_root = self._state_root() / "forks"
        try:
            if snapshot_id:
                entry = self._snapshots().get(snapshot_id)
                if entry is None or str(entry.get("backend_id") or "") != self.backend_id:
                    raise invalid_params(f"Snapshot not found: {snapshot_id!r}")
                src_ws = str(entry.get("workspace_root") or "")
                src_image = str(entry.get("image_ref") or entry.get("source_image") or "")
                src_scope = None
                archive_dir = self._snapshots().archives_dir(snapshot_id)
                trusted = self._load_trusted_contract(src_ws) if src_ws else None
                current_contract = trusted[0] if trusted is not None else None
                current_env_hash = trusted[1] if trusted is not None else None
                restore_meta = await asyncio.to_thread(
                    oci_scale.validate_snapshot_restore,
                    entry,
                    contract=current_contract,
                    env_hash=current_env_hash,
                    archive_dir=archive_dir,
                )
                snapshot_commit = restore_meta.get("git_head")
                src_contract = current_contract
                src_env_hash = restore_meta.get("env_hash", entry.get("env_hash"))
                archives = dict(restore_meta.get("archives") or {})
                if archives and src_contract is None:
                    raise invalid_params(
                        f"Snapshot {snapshot_id!r} has tier-2 archives but no current "
                        "trusted env contract to mount them"
                    )
                if not src_image:
                    raise invalid_params(f"Snapshot has no image: {snapshot_id!r}")
                if workspace_mode == "readonly" and snapshot_commit:
                    current_head = await asyncio.to_thread(oci_lifecycle.resolve_git_head, src_ws)
                    if (oci_lifecycle.normalize_optional(current_head) or "").lower() != str(
                        snapshot_commit
                    ).lower():
                        raise invalid_params(
                            f"Snapshot git HEAD {snapshot_commit!r} does not match current "
                            f"workspace HEAD {current_head!r}; cannot fork a live readonly workspace",
                            {
                                "snapshot_id": snapshot_id,
                                "recorded_git_head": snapshot_commit,
                                "current_git_head": current_head,
                            },
                        )
            else:
                src_session = self._session_for_thread(str(source_thread_id))
                if src_session is not None:
                    src_ws = src_session.workspace_root
                    src_image = src_session.image
                    src_env_hash = src_session.env_hash
                    src_contract = src_session.contract
                    src_scope = src_session.scope_id
                    source_readonly = bool(
                        getattr(src_session, "readonly", False)
                        or src_session.policy == "read-only"
                        or src_session._effective_readonly()
                    )
                else:
                    if not workspace_root:
                        raise invalid_params(
                            "workspace_root is required when source thread has no active session"
                        )
                    src_ws = str(Path(workspace_root).expanduser().resolve())
                    src_image, src_contract, src_env_hash = await self._resolve_image_for_workspace(
                        src_ws, config=config
                    )
                    src_scope = None
            if not src_ws or not src_image:
                raise invalid_params("Unable to resolve fork source workspace/image")
            if relay_artifacts:
                relay_id = oci_build.new_relay_id()
                relay_vol = await asyncio.to_thread(
                    oci_scale.ensure_relay_volume,
                    executor,
                    relay_id=relay_id,
                    workspace_root=src_ws,
                )
                self._acquire_relay_lease(
                    relay_id,
                    workspace_root=src_ws,
                    owner=relay_owner,
                    kind="fork",
                    created=True,
                )
                relay_lease_acquired = True
                if archives and archive_dir is not None:
                    await asyncio.to_thread(
                        oci_scale.copy_snapshot_archives_to_relay,
                        executor,
                        archive_dir=archive_dir,
                        archives=archives,
                        workspace_root=src_ws,
                        relay_volume=relay_vol,
                        image=src_image,
                    )
                elif src_session is not None and src_contract is not None and not snapshot_id:
                    await asyncio.to_thread(
                        self._seed_relay_from_scope_sync,
                        executor,
                        ws=src_ws,
                        scope_id=src_scope,
                        contract=src_contract,
                        relay_vol=relay_vol,
                        image=src_image,
                        thread_id=str(source_thread_id or "fork"),
                    )
            scope_rels = self._scope_rels_for(src_contract, archives if snapshot_id else None)
            for _ in range(count):
                iid = oci_build.new_instance_id()
                prep_kwargs = self._prepare_fork_kwargs(
                    snapshot_commit=snapshot_commit, runtime=runtime
                )
                inst_ws, readonly, created_path = await asyncio.to_thread(
                    oci_scale.prepare_fork_workspace,
                    workspace_mode,
                    src_ws,
                    fork_root,
                    instance_id=iid,
                    **prep_kwargs,
                )
                created_paths.append((workspace_mode, src_ws, created_path))
                child_readonly = bool(readonly or source_readonly)
                scope_record: dict[str, Any] = {
                    "instance_id": iid,
                    "workspace_root": inst_ws,
                    "scope_id": iid,
                    "scope_rels": list(scope_rels),
                    "mode": workspace_mode,
                    "source_root": src_ws,
                    "created_path": created_path,
                }
                created_scope_records.append(scope_record)
                if src_contract is not None:
                    if snapshot_id and archives and archive_dir is not None:
                        await asyncio.to_thread(
                            oci_scale.restore_snapshot_archives,
                            executor,
                            archive_dir=archive_dir,
                            archives=archives,
                            workspace_root=inst_ws,
                            scope_id=iid,
                            image=src_image,
                            name_prefix="fork-restore",
                        )
                    elif src_session is not None and not snapshot_id:
                        await asyncio.to_thread(
                            self._copy_tier2_scope_sync,
                            executor,
                            src_ws=src_ws,
                            src_scope=src_scope,
                            dst_ws=inst_ws,
                            dst_scope=iid,
                            contract=src_contract,
                            image=src_image,
                            thread_id=iid,
                        )
                policy: SandboxPolicy = "read-only" if child_readonly else "workspace-write"
                session = OciSandboxSession(
                    thread_id=iid,
                    workspace_root=inst_ws,
                    policy=policy,
                    backend_id=self.backend_id,
                    runtime=runtime,
                    executor=executor,
                    image=src_image,
                    contract=src_contract,
                    env_hash=src_env_hash,
                    persistent_root=self._persistent_root_for(config),
                    backend=self,
                    scope_id=iid,
                    relay_id=relay_id,
                    readonly=child_readonly,
                    snapshot_id=snapshot_id,
                    fork_instance_id=iid,
                )
                self._register_session(session)
                sessions_created.append(session)
                if relay_id:
                    self._attach_relay_workspace_and_owner(relay_id, inst_ws, session.session_id)
                self._fork_instances[iid] = {
                    "mode": workspace_mode,
                    "source_root": src_ws,
                    "created_path": created_path,
                    "session_id": session.session_id,
                    "scope_id": iid,
                    "scope_rels": list(scope_rels),
                    "workspace_root": inst_ws,
                    "snapshot_id": snapshot_id,
                    "image_ref": src_image,
                }
                item: dict[str, Any] = {
                    "instance_id": iid,
                    "backend_id": self.backend_id,
                    "workspace_root": inst_ws,
                    "session_id": session.session_id,
                    "snapshot_id": snapshot_id,
                    "status": "ready",
                }
                if relay_id:
                    item["relay_id"] = relay_id
                created_instances.append(item)
            if relay_id:
                self._detach_relay_owner_token(relay_id, relay_owner)
        except Exception as exc:
            for session in sessions_created:
                try:
                    await session.cleanup()
                except Exception:  # noqa: BLE001
                    pass
                self._unregister_session(session)
                if session.relay_id:
                    self._detach_relay_owner(session.relay_id, session.session_id)
            with self._lock:
                for iid in list(self._fork_instances):
                    if iid not in initial_instances:
                        self._fork_instances.pop(iid, None)
            for scope_record in created_scope_records:
                try:
                    await self._cleanup_fork_resources(scope_record, executor=executor)
                except Exception:  # noqa: BLE001
                    pass
            for mode, src_root, path in created_paths:
                try:
                    await asyncio.to_thread(self._cleanup_fork_path_sync, mode, src_root, path)
                except Exception:  # noqa: BLE001
                    pass
            if relay_id and relay_lease_acquired:
                try:
                    await self._release_relay_lease(relay_id, remove_volume=True)
                except Exception:  # noqa: BLE001
                    pass
            if isinstance(exc, RpcError):
                raise
            if isinstance(exc, (oci_scale.OciScaleError, oci_build.OciBuildError)):
                raise invalid_params(str(exc)) from exc
            raise
        out: dict[str, Any] = {"instances": created_instances}
        if relay_id:
            out["relay_id"] = relay_id
        return out

    async def cleanup(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            try:
                await session.destroy()
            except Exception:  # noqa: BLE001
                self._unregister_session(session)
        with self._lock:
            remaining_instances = list(self._fork_instances.keys())
        for instance_id in remaining_instances:
            try:
                await self._cleanup_fork_instance(instance_id)
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            relay_leases = list(self._relay_leases.items())
            self._relay_leases.clear()
            self._relays.clear()
        for relay_id, lease in relay_leases:
            try:
                await self._cleanup_relay_lease_record(relay_id, lease)
            except Exception:  # noqa: BLE001
                pass
        await self._maybe_finalize_pending_snapshots(force=True)
        with self._lock:
            self._sessions.clear()
            self._thread_sessions.clear()
            self._fork_instances.clear()


def create_oci_backend(config: Mapping[str, Any] | None = None, **kwargs: Any) -> OciSandboxBackend:
    """Convenience factory for registry wiring."""
    return OciSandboxBackend(config=config, **kwargs)


class OciSandboxSession(SandboxSessionProto):
    """Thread-bound OCI container session with three-tier mounts."""

    def __init__(
        self,
        *,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy = "workspace-write",
        backend_id: str = "sandbox-oci",
        session_id: str | None = None,
        runtime: Any = None,
        executor: Any = None,
        image: str = DEFAULT_OCI_IMAGE,
        contract: env_mod.EnvConfig | None = None,
        env_hash: str | None = None,
        persistent_root: str = "/data",
        backend: OciSandboxBackend | None = None,
        scope_id: str | None = None,
        relay_id: str | None = None,
        readonly: bool = False,
        snapshot_id: str | None = None,
        fork_instance_id: str | None = None,
        network: str | None = None,
        allow_network: bool = False,
        memory_limit: str | None = None,
        cpus: str | float | None = None,
        pids_limit: int | None = None,
    ) -> None:
        self.session_id = session_id or _uid("oci")
        self.backend_id = backend_id
        self.thread_id = thread_id
        self.workspace_root = str(Path(workspace_root).expanduser().resolve())
        self.readonly = bool(readonly)
        effective_policy: SandboxPolicy = (
            "read-only" if (self.readonly or policy == "read-only") else policy
        )
        self._policy: SandboxPolicy = effective_policy
        self.fs_mode: SandboxFsMode = "host_shared"
        self.kind: SandboxKind = "local_container"
        self.runtime = runtime
        self.executor = executor
        self.image = str(image or DEFAULT_OCI_IMAGE).strip() or DEFAULT_OCI_IMAGE
        self.contract = contract
        self.env_hash = env_hash
        self.persistent_root = str(persistent_root or "/data").rstrip("/") or "/data"
        self.scope_id = scope_id
        self.relay_id = relay_id
        self.snapshot_id = snapshot_id
        self.fork_instance_id = fork_instance_id
        self._backend = backend
        self._network = network
        self._allow_network = bool(allow_network)
        self._memory_limit = memory_limit
        self._cpus = str(cpus) if cpus is not None else None
        self._pids_limit = int(pids_limit) if pids_limit is not None else None
        self._state: SandboxSessionState = "ready"
        self._exec_seq = 0
        self._active_containers: set[str] = set()
        self._active_execs: dict[str, tuple[str, Any]] = {}
        self._volumes_ready = False
        self._fs_helper = LocalOsSandboxSession(
            thread_id=thread_id,
            workspace_root=self.workspace_root,
            policy=effective_policy,
            backend_id=backend_id,
            session_id=self.session_id,
        )

    # -- policy -------------------------------------------------------------
    @property
    def policy(self) -> SandboxPolicy:
        return self._policy

    @policy.setter
    def policy(self, value: SandboxPolicy) -> None:
        self.set_policy(value)

    def set_policy(self, policy: SandboxPolicy) -> None:
        effective_policy: SandboxPolicy = "read-only" if self.readonly else policy
        self._policy = effective_policy
        helper = getattr(self, "_fs_helper", None)
        if helper is not None:
            applied: SandboxPolicy = "read-only" if self._effective_readonly() else effective_policy
            helper.policy = applied
            launcher = getattr(helper, "_launcher", None)
            if launcher is not None:
                launcher.policy = applied

    def command_allowed(self, command: str) -> tuple[bool, str]:
        from ..kernel.approval_rules import classify_command_risk

        assessment = classify_command_risk(
            command,
            policy=self.policy,
            workspace_root=self.workspace_root,
            os_enforced=True,
        )
        if assessment.blocked_in_sandbox or assessment.permission_override == "deny":
            return False, assessment.reason or "blocked by sandbox policy"
        return True, ""

    # -- env / mounts -------------------------------------------------------
    def _deps_dir(self) -> str:
        if self.contract is None:
            return f"{self.persistent_root}/tobi-deps"
        try:
            return env_mod.resolve_deps_dir(self.contract, persistent_root=self.persistent_root)
        except env_mod.EnvContractError:
            return f"{self.persistent_root}/tobi-deps"

    def tier2_volumes(self) -> list[str]:
        if self.contract is None:
            return []
        out: list[str] = []
        for rel in oci_scale.artifact_roots(self.contract):
            out.append(
                oci_build.tier2_volume_name(self.workspace_root, rel, scope_id=self.scope_id)
            )
        return out

    def _session_env(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        deps = self._deps_dir()
        defaults: dict[str, str] = {
            "TOBI_PERSISTENT_ROOT": self.persistent_root,
            "TOBI_DEPS_DIR": deps,
            "VIRTUAL_ENV": f"{deps}/.venv",
            "UV_PROJECT_ENVIRONMENT": f"{deps}/.venv",
            "NODE_PATH": f"{deps}/node_modules",
            "CARGO_HOME": f"{deps}/cargo",
            "PATH": (
                f"{deps}/.venv/bin:{deps}/node_modules/.bin:"
                "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            ),
        }
        out: dict[str, str] = {}
        if self.contract is not None:
            for key, value in (self.contract.vars or {}).items():
                try:
                    out[str(key)] = env_mod.expand_env_value(
                        str(value),
                        persistent_root=self.persistent_root,
                        deps_dir=deps,
                    )
                except env_mod.EnvContractError:
                    out[str(key)] = str(value)
        for key, value in defaults.items():
            out.setdefault(key, value)
        if extra:
            for raw_key, raw_value in extra.items():
                key = str(raw_key)
                if not _ENV_KEY_RE.fullmatch(key):
                    raise RpcError(
                        INVALID_PARAMS,
                        f"Invalid environment variable name: {key!r}",
                    )
                value = str(raw_value)
                if "\x00" in value:
                    raise RpcError(
                        INVALID_PARAMS,
                        f"Environment variable {key!r} contains NUL",
                    )
                out[key] = value
        return out

    def _ensure_volumes_sync(self) -> None:
        if self._volumes_ready or self.contract is None or self.executor is None:
            self._volumes_ready = True
            return
        slug = oci_build.workspace_slug(self.workspace_root)
        for rel in oci_scale.artifact_roots(self.contract):
            vol = oci_build.tier2_volume_name(self.workspace_root, rel, scope_id=self.scope_id)
            oci_build.ensure_volume(
                self.executor,
                vol,
                oci_build.helper_labels(
                    role="tier2",
                    workspace=slug,
                    extra={"tobi.tier2": rel},
                ),
            )
        self._volumes_ready = True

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
        return oci_build.sanitize_name(
            f"tobi-{self.session_id}-{suffix}", prefix="tobi", max_len=63
        )

    def _effective_readonly(self) -> bool:
        return self.readonly or self.policy == "read-only"

    def build_run_argv(
        self,
        command: str | list[str],
        *,
        container_name: str,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> list[str]:
        """Build the exact ``run`` argv enforcing tiers, policy, and env scrub."""
        if oci_lifecycle.runtime_is_ssh(self.runtime):
            raise sandbox_runtime_unavailable(
                "OCI session execution requires host bind mounts, which are not "
                "supported for remote SSH OCI runtimes without workspace synchronization",
                oci_lifecycle.runtime_error_data(self.runtime),
            )
        workdir = self._container_workdir(cwd)
        ro_policy = self._effective_readonly()
        mounts: list[tuple[str, str, bool]] = []
        ws = self.workspace_root
        git_path = Path(ws) / ".git"
        if ro_policy:
            mounts.append((ws, "/workspace", True))
        elif self.policy == "workspace-write":
            mounts.append((ws, "/workspace", False))
            if git_path.exists():
                mounts.append((str(git_path), "/workspace/.git", True))
        else:
            mounts.append((ws, "/workspace", False))
        if self.contract is not None:
            for rel in oci_scale.artifact_roots(self.contract):
                vol = oci_build.tier2_volume_name(ws, rel, scope_id=self.scope_id)
                mounts.append((vol, f"/workspace/{rel}", ro_policy))
        if self.relay_id:
            mounts.append((oci_build.relay_volume_name(self.relay_id), "/data/relay", True))
        env_map = self._session_env(env)
        user = oci_build.posix_user_spec()
        if user:
            env_map.setdefault("HOME", "/tmp")
        labels = oci_build.helper_labels(
            role="exec",
            workspace=oci_build.workspace_slug(ws),
            session_id=self.session_id,
            extra={"tobi.ephemeral": "true"},
        )
        extra_flags: list[str] = []
        if self._memory_limit:
            extra_flags.extend(["--memory", str(self._memory_limit)])
        if self._cpus:
            extra_flags.extend(["--cpus", str(self._cpus)])
        if self._pids_limit is not None and self._pids_limit > 0:
            extra_flags.extend(["--pids-limit", str(self._pids_limit)])
        if ro_policy:
            read_only = True
            network = "none"
            cap_drop_all = True
            no_new_privileges = True
            tmpfs: tuple[str, ...] = ("/tmp:rw,noexec,nosuid",)
        elif self.policy == "workspace-write":
            read_only = True
            network = (
                str(self._network).strip()
                if self._network and str(self._network).strip()
                else ("bridge" if self._allow_network else "none")
            )
            cap_drop_all = True
            no_new_privileges = True
            tmpfs = ("/tmp:rw",)
        else:
            read_only = False
            network = str(self._network).strip() if self._network else None
            cap_drop_all = False
            no_new_privileges = False
            tmpfs = ()
        inner = (
            ["/bin/sh", "-c", command]
            if isinstance(command, str)
            else [str(part) for part in command]
        )
        return oci_build.build_run_argv(
            name=container_name,
            image=self.image,
            inner_args=inner,
            labels=labels,
            mounts=mounts,
            env=env_map,
            workdir=workdir,
            tmpfs=tmpfs,
            user=user,
            network=network,
            read_only=read_only,
            cap_drop_all=cap_drop_all,
            no_new_privileges=no_new_privileges,
            extra_flags=extra_flags,
        )

    @staticmethod
    def _redact_argv(argv: list[str]) -> list[str]:
        out: list[str] = []
        redact_next = False
        for part in argv:
            if redact_next:
                redact_next = False
                if "=" in part:
                    key, _ = part.split("=", 1)
                    out.append(f"{key}=<redacted>")
                else:
                    out.append(part)
                continue
            if part in ("--env", "--label"):
                out.append(part)
                redact_next = part == "--env"
                continue
            if part.startswith("--env=") and "=" in part[len("--env=") :]:
                key, _ = part[len("--env=") :].split("=", 1)
                out.append(f"--env={key}=<redacted>")
                continue
            out.append(part)
        return out

    async def _force_remove_container(self, container_name: str) -> bool:
        if self.executor is None:
            return False
        try:
            proc = await asyncio.to_thread(
                self.executor.run,
                ["rm", "-f", container_name],
                timeout=10.0,
            )
            return int(getattr(proc, "returncode", 1)) == 0
        except Exception:  # noqa: BLE001
            return False

    # -- backward-compatible helper ----------------------------------------
    async def run(
        self,
        argv: list[str] | str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        command: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        target_cmd: str | list[str] = command if command is not None else argv
        return await self.exec(target_cmd, cwd=cwd, env=env, timeout_s=timeout)

    # -- lifecycle ----------------------------------------------------------
    async def status(self) -> SandboxSessionStatus:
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
                "env_hash": self.env_hash,
                "scope_id": self.scope_id,
                "relay_id": self.relay_id,
                "tier2_volumes": self.tier2_volumes(),
                "active_containers": sorted(self._active_containers),
            },
        )

    async def suspend(self) -> SandboxSessionStatus:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
            {"backend_id": self.backend_id},
        )

    async def resume(self) -> SandboxSessionStatus:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
            {"backend_id": self.backend_id},
        )

    async def destroy(self) -> None:
        await self.cleanup()
        self._state = "destroyed"
        backend = self._backend
        if backend is not None:
            try:
                await backend._release_session_resources(self)
            except Exception:  # noqa: BLE001
                backend._unregister_session(self)

    async def health(self) -> dict[str, Any]:
        rt_available = bool(getattr(self.runtime, "available", False))
        return {
            "ok": self._state == "ready" and rt_available,
            "state": self._state,
            "runtime": _runtime_dict(self.runtime) if self.runtime is not None else None,
            "image": self.image,
            "env_hash": self.env_hash,
            "workspace_root": self.workspace_root,
            "scope_id": self.scope_id,
            "relay_id": self.relay_id,
            "tier2_volumes": self.tier2_volumes(),
            "active_containers": sorted(self._active_containers),
        }

    # -- execution ----------------------------------------------------------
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
        """Run one command in an ephemeral OCI container with deterministic cleanup."""
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")
        if oci_lifecycle.runtime_is_ssh(self.runtime):
            raise sandbox_runtime_unavailable(
                "OCI session execution requires host bind mounts, which are not "
                "supported for remote SSH OCI runtimes without workspace synchronization",
                oci_lifecycle.runtime_error_data(self.runtime),
            )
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
        if self.executor is None or self.runtime is None:
            raise RpcError(
                PLUGIN_HOST_UNAVAILABLE,
                "OCI runtime executor is not configured",
                {"backend_id": self.backend_id},
            )
        await asyncio.to_thread(self._ensure_volumes_sync)
        eid = exec_id or _uid("exec")
        container_name = self._next_container_name(exec_id=exec_id)
        args = self.build_run_argv(command, container_name=container_name, cwd=cwd, env=env)
        full_argv = oci_runtime.build_cli_argv(self.runtime, args)
        cli_env = oci_runtime.build_cli_env(self.runtime)
        start = time.monotonic()
        self._active_containers.add(container_name)
        proc: Any = None
        timed_out = False
        out_b = b""
        err_b = b""
        try:
            proc = await spawn_async(full_argv, cwd=self.workspace_root, env=cli_env)
            self._active_execs[eid] = (container_name, proc)
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            except TimeoutError:
                timed_out = True
                await self._force_remove_container(container_name)
                if proc.pid:
                    kill_process_tree(proc.pid)
                try:
                    out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=5.0)
                except Exception:  # noqa: BLE001
                    out_b, err_b = b"", b""
            except asyncio.CancelledError:
                try:
                    await asyncio.shield(self._force_remove_container(container_name))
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
        res: dict[str, Any] = {
            "exit_code": (
                proc.returncode if (proc is not None and proc.returncode is not None) else -1
            ),
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": timed_out,
            "duration_s": duration,
            "policy": self.policy,
            "blocked": False,
            "argv": self._redact_argv(args),
            "container_name": container_name,
        }
        if stream and on_chunk is not None:
            for stream_name in ("stdout", "stderr"):
                chunk = res.get(stream_name) or ""
                if chunk:
                    cb_out = on_chunk({"exec_id": eid, "stream": stream_name, "chunk": chunk})
                    if inspect.isawaitable(cb_out):
                        await cb_out
        return res

    async def cancel(self, exec_id: str | None = None) -> bool:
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
        await self.cancel(None)

    # -- Scale API delegates ------------------------------------------------
    async def snapshot_save(self, name: str, *, include_tier2: bool = True) -> dict[str, Any]:
        if self._backend is None:
            raise NotImplementedError("snapshot_save is unavailable without a backend")
        return await self._backend.snapshot_save(
            self.thread_id,
            self.workspace_root,
            name,
            include_tier2=include_tier2,
        )

    async def artifact_export(
        self,
        *,
        paths: list[str] | None = None,
        destination: str = "host",
    ) -> dict[str, Any]:
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")
        if self._backend is None:
            raise NotImplementedError("artifact_export is unavailable without a backend")
        return await self._backend.artifact_export(
            self.thread_id,
            self.workspace_root,
            paths=paths,
            destination=destination,
            readonly=self._effective_readonly(),
        )

    async def artifact_import(
        self, relay_id: str, *, paths: list[str] | None = None
    ) -> dict[str, Any]:
        if self._backend is None:
            raise NotImplementedError("artifact_import is unavailable without a backend")
        return await self._backend.artifact_import(
            self.thread_id,
            self.workspace_root,
            relay_id,
            paths=paths,
        )

    # -- filesystem & git (host_shared, confined workspace) -----------------
    def _ensure_writable_path(self, path: str) -> None:
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")
        if self._effective_readonly():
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
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")
        if self._effective_readonly():
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "read-only sandbox policy forbids creating Git checkpoints in the host workspace",
                {"policy": self.policy},
            )
        return await self._fs_helper.checkpoint_create(turn_id)

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")
        if self._effective_readonly():
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "read-only sandbox policy forbids restoring Git checkpoints in the host workspace",
                {"policy": self.policy},
            )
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


__all__ = [
    "DEFAULT_OCI_IMAGE",
    "OciSandboxBackend",
    "OciSandboxSession",
    "create_oci_backend",
]
