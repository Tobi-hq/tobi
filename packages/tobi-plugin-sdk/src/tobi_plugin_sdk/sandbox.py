"""Sandbox plugin base classes and DTOs for Stable Tier plugins.

Supports local OS, local container, and remote/cloud execution environments
across both ``host_shared`` and ``proxied`` filesystem modes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from .models import SandboxFsMode, SandboxKind, SandboxPolicy, SdkModel

if TYPE_CHECKING:
    from .host_client import HostClient

SessionState = Literal["ready", "starting", "suspended", "destroyed", "error"]
PortProtocol = Literal["http", "https", "tcp"]
PortForwardState = Literal["active", "starting", "stopped", "error"]
FileSyncDirection = Literal["bidirectional", "upload", "download"]
FileSyncState = Literal["idle", "syncing", "watching", "paused", "error", "stopped"]
FileSyncConflictPolicy = Literal["newer", "local", "remote"]
FileSyncEngine = Literal["native", "core_fallback"]


class FileSyncRequest(SdkModel):
    """Parameters passed to :meth:`SandboxSession.sync_start`."""

    local_path: str = ""
    remote_path: str = "."
    direction: FileSyncDirection = "bidirectional"
    watch: bool = True
    ignore: list[str] = Field(default_factory=list)
    delete: bool = False
    interval_ms: int = 1000
    conflict: FileSyncConflictPolicy = "newer"


class FileSyncChange(SdkModel):
    """Single file mutation recorded during sandbox workspace synchronization."""

    path: str
    action: Literal["uploaded", "downloaded", "deleted_local", "deleted_remote"]
    size: int = 0
    ts: float | None = None


class FileSyncStatus(SdkModel):
    """Runtime status returned by ``sync_start``, ``sync_now``, and ``sync_status``."""

    sync_id: str = ""
    session_id: str = ""
    thread_id: str = ""
    backend_id: str = ""
    engine: FileSyncEngine = "native"
    state: FileSyncState = "idle"
    direction: FileSyncDirection = "bidirectional"
    conflict: FileSyncConflictPolicy = "newer"
    watch: bool = False
    delete: bool = False
    interval_ms: int = 1000
    local_path: str = ""
    remote_path: str = "."
    ignore: list[str] = Field(default_factory=list)
    files_uploaded: int = 0
    files_downloaded: int = 0
    files_deleted: int = 0
    last_sync_at: float | None = None
    last_error: str | None = None
    recent_changes: list[FileSyncChange] = Field(default_factory=list)


class PortForwardRequest(SdkModel):
    """Parameters passed to :meth:`SandboxSession.port_forward`."""

    remote_port: int
    local_port: int | None = None
    protocol: PortProtocol = "http"
    label: str = ""
    public_preview: bool = False


class PortForwardInfo(SdkModel):
    """Descriptor returned by :meth:`SandboxSession.port_forward` and ``port_list``."""

    forward_id: str
    remote_port: int
    local_host: str = "127.0.0.1"
    local_port: int | None = None
    protocol: PortProtocol = "http"
    local_url: str | None = None
    preview_url: str | None = None
    label: str = ""
    state: PortForwardState = "active"
    error: str | None = None


class SandboxCapabilities(SdkModel):
    backend_id: str
    kind: SandboxKind = "remote_cloud"
    fs_mode: SandboxFsMode = "proxied"
    supported_policies: list[SandboxPolicy] = Field(default_factory=lambda: ["workspace-write"])
    supports_network_isolation: bool = False
    supports_ro_git: bool = False
    supports_native_checkpoint: bool = False
    supports_suspend_resume: bool = False
    supports_port_forward: bool = False
    supports_file_sync: bool = False
    supports_pty: bool = False
    supports_targets: bool = False
    supports_grep: bool = True
    supports_glob: bool = True
    supports_apply_patch: bool = True
    supports_env_build: bool = False
    supports_snapshots: bool = False
    supports_fork: bool = False
    supports_artifact_relay: bool = False
    persistent_root: str = "/data"


class SessionCreateRequest(SdkModel):
    thread_id: str
    workspace_root: str = ""
    policy: SandboxPolicy = "workspace-write"
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxSessionInfo(SdkModel):
    session_id: str
    backend_id: str = ""
    state: SessionState = "ready"
    fs_mode: SandboxFsMode = "proxied"
    workspace_handle: str | None = None
    detail: str | None = None
    supports_port_forward: bool = False
    supports_file_sync: bool = False
    supports_pty: bool = False
    supports_targets: bool = False
    supports_grep: bool = True
    supports_glob: bool = True
    supports_apply_patch: bool = True
    metrics: dict[str, Any] = Field(default_factory=dict)


class PtyOpenRequest(SdkModel):
    cols: int = 80
    rows: int = 24
    cwd: str | None = None
    shell: str | None = None
    env: dict[str, str] = Field(default_factory=dict)


class PtyInfo(SdkModel):
    pty_id: str
    shell: str = ""
    cwd: str = ""
    cols: int = 80
    rows: int = 24


class SandboxTarget(SdkModel):
    """Selectable target instance/profile advertised by a :class:`SandboxBackend`."""

    target_id: str
    label: str
    description: str | None = None
    status: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    is_default: bool = False


class ExecRequest(SdkModel):
    exec_id: str = ""
    command: str | None = None
    argv: list[str] | None = None
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    timeout_s: float | None = 120.0
    stream: bool = False


class ExecResult(SdkModel):
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_s: float = 0.0
    blocked: bool = False
    error: str | None = None


class FsEntry(SdkModel):
    name: str
    path: str
    is_dir: bool = False
    is_file: bool = True
    size: int = 0
    mtime: float | None = None


class FsStat(SdkModel):
    path: str
    exists: bool = True
    is_dir: bool = False
    is_file: bool = True
    size: int = 0
    mtime: float | None = None


class GrepMatch(SdkModel):
    path: str
    line: int
    text: str


class PatchResult(SdkModel):
    ok: bool = True
    applied_files: list[str] = Field(default_factory=list)
    output: str = ""
    error: str | None = None


class GitStatus(SdkModel):
    branch: str = ""
    clean: bool = True
    staged: list[str] = Field(default_factory=list)
    modified: list[str] = Field(default_factory=list)
    untracked: list[str] = Field(default_factory=list)
    raw: str = ""


class GitDiff(SdkModel):
    diff: str = ""
    files: list[str] = Field(default_factory=list)


class CheckpointRef(SdkModel):
    checkpoint_id: str
    turn_id: str = ""
    strategy: Literal["git_tree", "native"] = "native"
    created_at: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SandboxSession:
    """Base class for a thread-bound sandbox execution session.

    Subclasses implement command execution, base ``fs_*`` primitives (when
    ``fs_mode == "proxied"``), ``git_*`` inspection, and checkpoints. High-level
    ``fs_apply_patch``, ``fs_grep``, and ``fs_glob`` are optional single-RTT
    optimizations; omitting them triggers automatic fallback in ``tobi-harness``.
    """

    session_id: str
    backend_id: str = ""
    fs_mode: SandboxFsMode = "proxied"
    host: HostClient | None = None

    def detected_fs_capabilities(self) -> dict[str, bool]:
        cls = type(self)
        return {
            "supports_grep": cls.fs_grep is not SandboxSession.fs_grep,
            "supports_glob": cls.fs_glob is not SandboxSession.fs_glob,
            "supports_apply_patch": cls.fs_apply_patch is not SandboxSession.fs_apply_patch,
            "supports_port_forward": cls.port_forward is not SandboxSession.port_forward,
            "supports_file_sync": cls.sync_start is not SandboxSession.sync_start,
            "supports_pty": cls.pty_open is not SandboxSession.pty_open,
        }

    # -- Lifecycle -----------------------------------------------------------
    async def status(self) -> SandboxSessionInfo:
        caps = self.detected_fs_capabilities()
        return SandboxSessionInfo(
            session_id=getattr(self, "session_id", ""),
            backend_id=getattr(self, "backend_id", ""),
            state="ready",
            fs_mode=getattr(self, "fs_mode", "proxied"),
            **caps,
        )

    async def suspend(self) -> SandboxSessionInfo:
        raise NotImplementedError("suspend is not supported by this sandbox backend")

    async def resume(self) -> SandboxSessionInfo:
        raise NotImplementedError("resume is not supported by this sandbox backend")

    async def destroy(self) -> None:
        return None

    # -- Command execution ---------------------------------------------------
    async def exec(self, req: ExecRequest) -> ExecResult:
        raise NotImplementedError("exec must be implemented by SandboxSession")

    async def cancel(self, exec_id: str) -> bool:
        return False

    # -- Base filesystem proxy primitives -----------------------------------
    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        raise NotImplementedError("fs_list must be implemented for proxied sandboxes")

    async def fs_stat(self, path: str) -> FsStat:
        raise NotImplementedError("fs_stat must be implemented for proxied sandboxes")

    async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
        raise NotImplementedError("fs_read must be implemented for proxied sandboxes")

    async def fs_write(self, path: str, content: bytes | str) -> None:
        raise NotImplementedError("fs_write must be implemented for proxied sandboxes")

    async def fs_delete(self, path: str) -> bool:
        raise NotImplementedError("fs_delete must be implemented for proxied sandboxes")

    # -- Optional single-RTT batch filesystem primitives ---------------------
    async def fs_apply_patch(self, patch: str) -> PatchResult:
        raise NotImplementedError("fs_apply_patch not implemented")

    async def fs_grep(
        self,
        pattern: str,
        path: str = ".",
        *,
        regex: bool = True,
        max_matches: int = 500,
    ) -> list[GrepMatch]:
        raise NotImplementedError("fs_grep not implemented")

    async def fs_glob(self, pattern: str, path: str = ".") -> list[str]:
        raise NotImplementedError("fs_glob not implemented")

    # -- Git & checkpoints ---------------------------------------------------
    async def git_status(self) -> GitStatus:
        raise NotImplementedError("git_status not implemented")

    async def git_diff(
        self, *, staged: bool = False, path: str | None = None, base: str | None = None
    ) -> GitDiff:
        raise NotImplementedError("git_diff not implemented")

    async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
        raise NotImplementedError("checkpoint_create not implemented")

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        raise NotImplementedError("checkpoint_restore not implemented")

    # -- Optional Scale API: snapshots & tier-2 artifact relay ---------------
    async def snapshot_save(self, name: str, *, include_tier2: bool = True) -> dict[str, Any]:
        """Optional: save a reusable snapshot of this active session."""
        raise NotImplementedError("snapshot_save is not supported by this sandbox backend")

    async def artifact_export(
        self, paths: list[str] | None = None, destination: str = "host"
    ) -> dict[str, Any]:
        """Optional: export tier-2 artifacts to the host or a relay volume."""
        raise NotImplementedError("artifact_export is not supported by this sandbox backend")

    async def artifact_import(
        self, relay_id: str, paths: list[str] | None = None
    ) -> dict[str, Any]:
        """Optional: import tier-2 artifacts from a relay volume into this session."""
        raise NotImplementedError("artifact_import is not supported by this sandbox backend")

    # -- Port forwarding & preview tunnels -----------------------------------
    async def port_forward(self, req: PortForwardRequest) -> PortForwardInfo:
        raise NotImplementedError("port_forward is not supported by this sandbox backend")

    async def port_unforward(self, forward_id: str) -> bool:
        raise NotImplementedError("port_unforward is not supported by this sandbox backend")

    async def port_list(self) -> list[PortForwardInfo]:
        return []

    # -- Real-time workspace file sync ---------------------------------------
    async def sync_start(self, req: FileSyncRequest) -> FileSyncStatus:
        raise NotImplementedError("sync_start is not implemented by this sandbox backend")

    async def sync_stop(self, sync_id: str | None = None) -> bool:
        raise NotImplementedError("sync_stop is not implemented by this sandbox backend")

    async def sync_now(
        self,
        sync_id: str | None = None,
        *,
        direction: FileSyncDirection | None = None,
    ) -> FileSyncStatus:
        raise NotImplementedError("sync_now is not implemented by this sandbox backend")

    async def sync_status(self) -> FileSyncStatus:
        return FileSyncStatus(
            session_id=getattr(self, "session_id", ""),
            backend_id=getattr(self, "backend_id", ""),
            state="idle",
        )

    # -- Optional interactive PTY forwarding ---------------------------------
    async def pty_open(self, req: PtyOpenRequest) -> PtyInfo:
        raise NotImplementedError("pty_open is not supported by this sandbox backend")

    async def pty_write(self, pty_id: str, data: str) -> None:
        raise NotImplementedError("pty_write is not supported by this sandbox backend")

    async def pty_resize(self, pty_id: str, cols: int, rows: int) -> None:
        raise NotImplementedError("pty_resize is not supported by this sandbox backend")

    async def pty_close(self, pty_id: str) -> bool:
        raise NotImplementedError("pty_close is not supported by this sandbox backend")

    async def emit_pty_output(self, pty_id: str, data: str) -> None:
        """Emit live PTY output to the host terminal panel."""
        if self.host is not None:
            await self.host.notify_sandbox_pty_output(
                pty_id, data, session_id=getattr(self, "session_id", "") or None
            )

    async def emit_pty_exit(self, pty_id: str, exit_code: int = 0) -> None:
        """Notify the host terminal panel that the remote PTY exited."""
        if self.host is not None:
            await self.host.notify_sandbox_pty_exit(
                pty_id, exit_code, session_id=getattr(self, "session_id", "") or None
            )


class SandboxBackend:
    """Global descriptor and factory for creating :class:`SandboxSession` instances."""

    backend_id: str = ""
    kind: SandboxKind = "remote_cloud"
    fs_mode: SandboxFsMode = "proxied"
    supported_policies: list[SandboxPolicy] = ["workspace-write"]
    supports_network_isolation: bool = False
    supports_ro_git: bool = False
    supports_native_checkpoint: bool = False
    supports_suspend_resume: bool = False
    supports_port_forward: bool = False
    supports_file_sync: bool = False
    supports_pty: bool = False
    supports_targets: bool = False
    supports_grep: bool = True
    supports_glob: bool = True
    supports_apply_patch: bool = True
    supports_env_build: bool = False
    supports_snapshots: bool = False
    supports_fork: bool = False
    supports_artifact_relay: bool = False
    persistent_root: str = "/data"

    def __init__(
        self,
        *,
        settings: dict[str, Any] | None = None,
        secrets: dict[str, str] | None = None,
        permissions: dict[str, Any] | None = None,
        host: HostClient | None = None,
    ) -> None:
        self.settings: dict[str, Any] = dict(settings or {})
        self.secrets: dict[str, str] = dict(secrets or {})
        self.permissions: dict[str, Any] = dict(permissions or {})
        self.host: HostClient | None = host

    def capabilities(self) -> SandboxCapabilities:
        detected_targets = bool(
            self.supports_targets or type(self).list_targets is not SandboxBackend.list_targets
        )
        cls = type(self)
        detected_env_build = bool(
            self.supports_env_build or cls.env_build is not SandboxBackend.env_build
        )
        detected_snapshots = bool(
            self.supports_snapshots
            or cls.snapshot_list is not SandboxBackend.snapshot_list
            or cls.snapshot_save is not SandboxBackend.snapshot_save
            or cls.snapshot_delete is not SandboxBackend.snapshot_delete
        )
        detected_fork = bool(self.supports_fork or cls.fork is not SandboxBackend.fork)
        detected_artifact_relay = bool(
            self.supports_artifact_relay
            or cls.artifact_export is not SandboxBackend.artifact_export
            or cls.artifact_import is not SandboxBackend.artifact_import
        )
        return SandboxCapabilities(
            backend_id=self.backend_id,
            kind=self.kind,
            fs_mode=self.fs_mode,
            supported_policies=list(self.supported_policies),
            supports_network_isolation=self.supports_network_isolation,
            supports_ro_git=self.supports_ro_git,
            supports_native_checkpoint=self.supports_native_checkpoint,
            supports_suspend_resume=self.supports_suspend_resume,
            supports_port_forward=self.supports_port_forward,
            supports_file_sync=self.supports_file_sync,
            supports_pty=self.supports_pty,
            supports_targets=detected_targets,
            supports_grep=self.supports_grep,
            supports_glob=self.supports_glob,
            supports_apply_patch=self.supports_apply_patch,
            supports_env_build=detected_env_build,
            supports_snapshots=detected_snapshots,
            supports_fork=detected_fork,
            supports_artifact_relay=detected_artifact_relay,
            persistent_root=str(self.persistent_root or "/data"),
        )

    async def list_targets(
        self,
        workspace_root: str | None = None,
    ) -> list[SandboxTarget]:
        """Optional: return selectable target instances/profiles for UI pickers."""
        return []

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        raise NotImplementedError("SandboxBackend.create_session must be implemented")

    # -- Optional Scale API: env build/GC, snapshots, fork, relay, packages ---
    async def env_build(
        self,
        workspace_root: str,
        env_hash: str,
        contract: dict[str, Any],
        *,
        config: dict[str, Any] | None = None,
        force: bool = False,
        on_log: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """Optional: build the tier-3 environment base image/snapshot."""
        raise NotImplementedError("env_build is not supported by this sandbox backend")

    async def env_gc(
        self,
        workspace_root: str | None = None,
        env_hash: str | None = None,
        *,
        config: dict[str, Any] | None = None,
        prune_orphans: bool = True,
    ) -> dict[str, Any]:
        """Optional: garbage-collect stale managed environment images/volumes."""
        raise NotImplementedError("env_gc is not supported by this sandbox backend")

    async def snapshot_list(
        self,
        workspace_root: str | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Optional: list available snapshots for this backend."""
        raise NotImplementedError("snapshot_list is not supported by this sandbox backend")

    async def snapshot_save(
        self,
        thread_id: str,
        workspace_root: str,
        name: str,
        *,
        include_tier2: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Optional backend-level fallback for saving a thread's snapshot."""
        raise NotImplementedError("snapshot_save is not supported by this sandbox backend")

    async def snapshot_delete(
        self,
        snapshot_id: str,
        *,
        config: dict[str, Any] | None = None,
    ) -> bool:
        """Optional: delete an unused snapshot; returns True when removed."""
        raise NotImplementedError("snapshot_delete is not supported by this sandbox backend")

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
        """Optional: fork/scale isolated instances from a session or snapshot."""
        raise NotImplementedError("fork is not supported by this sandbox backend")

    async def artifact_export(
        self,
        thread_id: str,
        workspace_root: str,
        paths: list[str] | None = None,
        destination: str = "host",
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Optional backend-level fallback for exporting tier-2 artifacts."""
        raise NotImplementedError("artifact_export is not supported by this sandbox backend")

    async def artifact_import(
        self,
        thread_id: str,
        workspace_root: str,
        relay_id: str = "",
        paths: list[str] | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Optional backend-level fallback for importing tier-2 artifacts."""
        raise NotImplementedError("artifact_import is not supported by this sandbox backend")

    async def packages_list(
        self,
        workspace_root: str,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Optional: list tier-3 dependency packages for the project toolchains."""
        raise NotImplementedError("packages_list is not supported by this sandbox backend")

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
        """Optional: add/remove/upgrade tier-3 project packages."""
        raise NotImplementedError("packages_mutate is not supported by this sandbox backend")


__all__ = [
    "SessionState",
    "PortProtocol",
    "PortForwardState",
    "PortForwardRequest",
    "PortForwardInfo",
    "FileSyncDirection",
    "FileSyncState",
    "FileSyncConflictPolicy",
    "FileSyncEngine",
    "FileSyncRequest",
    "FileSyncChange",
    "FileSyncStatus",
    "SandboxCapabilities",
    "SessionCreateRequest",
    "SandboxSessionInfo",
    "PtyOpenRequest",
    "PtyInfo",
    "SandboxTarget",
    "ExecRequest",
    "ExecResult",
    "FsEntry",
    "FsStat",
    "GrepMatch",
    "PatchResult",
    "GitStatus",
    "GitDiff",
    "CheckpointRef",
    "SandboxSession",
    "SandboxBackend",
]
