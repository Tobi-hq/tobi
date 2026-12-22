"""Snapshots, artifact relay, and fork helpers for ``sandbox-oci``.

Implements the scale primitives from ``docs/ENVIRONMENT.md`` §2 / §5:

* snapshot metadata (JSON under ``~/.tobi/sandbox-oci``) plus an OCI image tag;
* reversible tier-2 artifact export/import via managed relay volumes or host
  copies (never host-synced during normal execution);
* fork workspace preparation (``readonly``, Git ``worktree``, ``git_clone``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import threading
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import paths
from . import env as env_mod
from . import oci_build
from .subproc import run_sync

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class OciScaleError(RuntimeError):
    """Snapshot/artifact/fork operation failed with a safe diagnostic."""


def _now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_segment(name: str, value: str) -> str:
    text = str(value or "").strip()
    if not _SAFE_ID_RE.fullmatch(text):
        raise OciScaleError(f"Invalid {name}: {value!r}")
    return text


def validate_rel_path(rel: str, *, field: str = "path") -> str:
    """Validate a workspace-relative POSIX path without touching the host."""
    if not isinstance(rel, str) or not rel.strip():
        raise OciScaleError(f"{field} must be a non-empty relative path")
    raw = rel.strip().replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise OciScaleError(f"{field} must be relative: {rel!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise OciScaleError(f"{field} contains control characters")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise OciScaleError(f"{field} escapes workspace: {rel!r}")
    return "/".join(parts)


def _runtime_mode(runtime: Any) -> str:
    if isinstance(runtime, Mapping):
        return str(runtime.get("mode") or "").strip().lower()
    return str(getattr(runtime, "mode", "") or "").strip().lower()


def _runtime_ssh_target(runtime: Any) -> Any:
    if isinstance(runtime, Mapping):
        return runtime.get("ssh_target")
    return getattr(runtime, "ssh_target", None)


def is_remote_ssh_runtime(runtime: Any) -> bool:
    """Return ``True`` when the OCI CLI targets a remote daemon over SSH."""
    if runtime is None:
        return False
    return _runtime_mode(runtime) == "ssh" or _runtime_ssh_target(runtime) is not None


def _executor_runtime(executor: Any) -> Any | None:
    runtime = getattr(executor, "runtime", None)
    if runtime is not None:
        return runtime
    return getattr(executor, "_runtime", None)


def _is_host_mount_source(src: str) -> bool:
    text = str(src or "")
    if not text:
        return True
    if text.startswith(("/", "\\", "~", ".")):
        return True
    if re.match(r"^[A-Za-z]:", text):
        return True
    return "/" in text or "\\" in text


def validate_helper_mounts(
    runtime: Any,
    mounts: Sequence[tuple[str, str, bool]],
    *,
    action: str = "helper",
) -> None:
    """Reject local host bind mounts when the runtime is remote over SSH."""
    if not is_remote_ssh_runtime(runtime):
        return
    for mount in mounts:
        src, target = mount[0], mount[1]
        if _is_host_mount_source(str(src)):
            raise OciScaleError(
                f"{action} requires host bind mount {src!r} at {target!r}, "
                "which is not supported for remote SSH OCI runtimes"
            )


def require_host_bind_support(runtime: Any, *, action: str = "operation") -> None:
    """Refuse operations requiring host bind mounts on remote SSH runtimes."""
    if is_remote_ssh_runtime(runtime):
        raise OciScaleError(
            f"{action} requires host bind mounts, which are not supported "
            "for remote SSH OCI runtimes"
        )


def remove_volume(
    executor: Any,
    volume: str,
    *,
    timeout: float = oci_build.DEFAULT_GC_TIMEOUT_S,
) -> bool:
    """Best-effort removal of a managed volume; never raises."""
    name = str(volume or "").strip()
    if not name:
        return False
    try:
        proc = executor.run(["volume", "rm", name], timeout=timeout)
    except Exception:  # noqa: BLE001
        return False
    return int(getattr(proc, "returncode", 1)) == 0


def _path_within(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def validate_host_artifact_target(workspace_root: str | os.PathLike[str], rel: str) -> str:
    """Validate a host export target cannot escape the workspace via symlinks."""
    clean = validate_rel_path(rel, field="artifact path")
    root = Path(workspace_root).expanduser().resolve()
    cur = root
    for part in clean.split("/"):
        cur = cur / part
        if cur.is_symlink():
            target = cur.resolve(strict=False)
            if not _path_within(root, target):
                raise OciScaleError(
                    f"Host artifact target escapes workspace via symlink: {clean!r}"
                )
    resolved = (root / clean).resolve(strict=False)
    if not _path_within(root, resolved):
        raise OciScaleError(f"Host artifact target escapes workspace: {clean!r}")
    return clean


def contract_digest(contract: env_mod.EnvConfig | None) -> str | None:
    """Stable digest of the declared env contract (including artifacts)."""
    if contract is None:
        return None
    try:
        payload = contract.model_dump(mode="json")
    except Exception:  # noqa: BLE001
        payload = {}
    blob = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def resolve_git_head(workspace_root: str | os.PathLike[str]) -> str | None:
    """Return the current Git HEAD commit for a workspace, or ``None``."""
    root = Path(workspace_root).expanduser().resolve()
    if not (root / ".git").exists():
        return None
    try:
        proc = _run_git(["-C", str(root), "rev-parse", "--verify", "HEAD"], timeout=30.0)
    except Exception:  # noqa: BLE001
        return None
    if int(getattr(proc, "returncode", 1)) != 0:
        return None
    out = str(getattr(proc, "stdout", "") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{7,64}", out):
        return None
    return out


def default_state_dir() -> Path:
    return paths.tobi_home() / "sandbox-oci"


class SnapshotStore:
    """Thread-safe JSON metadata store for sandbox snapshots."""

    def __init__(self, state_dir: str | os.PathLike[str] | None = None) -> None:
        self.root = Path(state_dir) if state_dir else default_state_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "snapshots.json"
        self._lock = threading.RLock()

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if isinstance(data, dict):
            data = data.get("snapshots")
        if not isinstance(data, list):
            return []
        return [dict(x) for x in data if isinstance(x, dict)]

    def _write_unlocked(self, entries: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"version": 1, "snapshots": entries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def list(
        self,
        *,
        backend_id: str | None = None,
        workspace_root: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            entries = self._read_unlocked()
        out: list[dict[str, Any]] = []
        for entry in entries:
            if backend_id and entry.get("backend_id") != backend_id:
                continue
            if workspace_root:
                ws = str(Path(workspace_root).expanduser().resolve())
                if entry.get("workspace_root") != ws:
                    continue
            out.append(entry)
        return out

    def get(self, snapshot_id: str) -> dict[str, Any] | None:
        for entry in self.list():
            if entry.get("snapshot_id") == snapshot_id:
                return entry
        return None

    def put(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(entry)
        with self._lock:
            entries = self._read_unlocked()
            entries = [e for e in entries if e.get("snapshot_id") != data.get("snapshot_id")]
            entries.append(data)
            self._write_unlocked(entries)
        return data

    def remove(self, snapshot_id: str) -> dict[str, Any] | None:
        with self._lock:
            entries = self._read_unlocked()
            removed = next((e for e in entries if e.get("snapshot_id") == snapshot_id), None)
            if removed is None:
                return None
            self._write_unlocked([e for e in entries if e.get("snapshot_id") != snapshot_id])
            return removed

    def archives_dir(self, snapshot_id: str) -> Path:
        return self.root / "snapshots" / _validate_segment("snapshot_id", snapshot_id)


def artifact_roots(contract: env_mod.EnvConfig | None) -> list[str]:
    if contract is None:
        return []
    out: list[str] = []
    for raw in contract.artifacts:
        rel = validate_rel_path(str(raw), field="artifacts")
        if rel not in out:
            out.append(rel)
    return out


def normalize_artifact_paths(
    contract: env_mod.EnvConfig | None,
    paths: Sequence[str] | None,
) -> list[str]:
    """Restrict artifact operations to declared tier-2 artifact paths."""
    roots = artifact_roots(contract)
    if not paths:
        return roots
    out: list[str] = []
    for raw in paths:
        rel = validate_rel_path(str(raw), field="paths")
        if roots and not any(rel == root or rel.startswith(root + "/") for root in roots):
            raise OciScaleError(f"path {raw!r} is not under a configured artifacts entry: {roots}")
        if not roots and contract is not None:
            raise OciScaleError("no artifacts are configured in .tobi/env.yaml")
        if rel not in out:
            out.append(rel)
    return out


def _artifact_match(roots: Sequence[str], rel: str) -> tuple[str, str]:
    matches = [r for r in roots if rel == r or rel.startswith(r + "/")]
    if not matches:
        raise OciScaleError(f"path {rel!r} is not under configured artifacts")
    root = max(matches, key=len)
    sub = rel[len(root) :].lstrip("/")
    return root, sub


def _parse_wc_output(stdout: str) -> tuple[list[dict[str, Any]], int]:
    files: list[dict[str, Any]] = []
    total = 0
    for line in (stdout or "").splitlines():
        m = re.match(r"^\s*(\d+)\s+(.+?)\s*$", line)
        if not m:
            continue
        path = m.group(2)
        if path == "total" or path.endswith(" total"):
            continue
        size = int(m.group(1))
        total += size
        files.append({"path": path.lstrip("./"), "size_bytes": size})
    return files, total


def _helper_run(
    executor: Any,
    *,
    image: str,
    inner: Sequence[str],
    name: str,
    labels: Mapping[str, str],
    mounts: Sequence[tuple[str, str, bool]],
    timeout: float = oci_build.DEFAULT_HELPER_TIMEOUT_S,
    user: str | None = None,
) -> Any:
    validate_helper_mounts(
        _executor_runtime(executor),
        mounts,
        action=oci_build.sanitize_name(name, prefix="tobi-helper"),
    )
    args = oci_build.build_run_argv(
        name=oci_build.sanitize_name(name, prefix="tobi-helper"),
        image=image,
        inner_args=inner,
        labels=labels,
        mounts=mounts,
        tmpfs=("/tmp:rw",),
        user=user,
        cap_drop_all=True,
        no_new_privileges=True,
    )
    return executor.run(args, timeout=timeout)


def save_snapshot(
    executor: Any,
    store: SnapshotStore,
    *,
    backend_id: str,
    thread_id: str,
    workspace_root: str,
    name: str,
    include_tier2: bool,
    image: str,
    env_hash: str | None,
    contract: env_mod.EnvConfig | None,
    scope_id: str | None = None,
    timeout: float = oci_build.DEFAULT_HELPER_TIMEOUT_S,
) -> dict[str, Any]:
    """Tag the session image as a snapshot and archive tier-2 volumes."""
    ws_path = Path(workspace_root).expanduser().resolve()
    ws = str(ws_path)
    declared_artifacts = artifact_roots(contract)
    if include_tier2 and declared_artifacts:
        require_host_bind_support(_executor_runtime(executor), action="snapshot tier-2 archive")
    snapshot_id = oci_build.new_snapshot_id()
    ref = oci_build.snapshot_image_ref(ws, snapshot_id)
    proc = executor.run(["image", "tag", image, ref], timeout=timeout)
    if int(getattr(proc, "returncode", 1)) != 0:
        detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
        raise OciScaleError(f"Unable to tag snapshot image {ref}: {detail[:200]}")
    archives: dict[str, str] = {}
    archive_dir = store.archives_dir(snapshot_id)
    try:
        if include_tier2 and declared_artifacts:
            archive_dir.mkdir(parents=True, exist_ok=True)
            for rel in declared_artifacts:
                vol = oci_build.tier2_volume_name(ws, rel, scope_id=scope_id)
                if oci_build.inspect_volume(executor, vol) is None:
                    continue
                filename = f"{hashlib.sha256(rel.encode()).hexdigest()[:12]}.tar"
                labels = oci_build.helper_labels(
                    role="helper",
                    workspace=oci_build.workspace_slug(ws),
                    session_id=snapshot_id,
                    extra={"tobi.ephemeral": "true"},
                )
                cmd = f"tar -cf /backup/{filename} -C /src ."
                h = _helper_run(
                    executor,
                    image=image,
                    inner=["/bin/sh", "-c", cmd],
                    name=f"tobi-snap-{snapshot_id}-{len(archives)}",
                    labels=labels,
                    mounts=[
                        (vol, "/src", True),
                        (str(archive_dir), "/backup", False),
                    ],
                    timeout=timeout,
                )
                if int(getattr(h, "returncode", 1)) != 0:
                    detail = (getattr(h, "stderr", "") or getattr(h, "stdout", "") or "").strip()
                    raise OciScaleError(f"Unable to archive tier-2 path {rel!r}: {detail[:200]}")
                archives[rel] = filename
        entry = {
            "snapshot_id": snapshot_id,
            "name": name,
            "backend_id": backend_id,
            "thread_id": thread_id,
            "workspace_root": ws,
            "env_hash": env_hash,
            "image_ref": ref,
            "source_image": image,
            "created_at": _now_utc(),
            "includes_tier2": bool(archives),
            "archives": archives,
            "git_head": resolve_git_head(ws_path),
            "contract_digest": contract_digest(contract),
            "artifacts": declared_artifacts,
            "kind": "snapshot",
        }
        store.put(entry)
        return entry
    except Exception:
        shutil.rmtree(archive_dir, ignore_errors=True)
        try:
            executor.run(["image", "rm", ref], timeout=timeout)
        except Exception:  # noqa: BLE001
            pass
        raise


def public_snapshot(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "snapshot_id": str(entry.get("snapshot_id") or ""),
        "name": str(entry.get("name") or ""),
        "backend_id": str(entry.get("backend_id") or ""),
        "thread_id": entry.get("thread_id"),
        "workspace_root": entry.get("workspace_root"),
        "created_at": entry.get("created_at"),
        "env_hash": entry.get("env_hash"),
        "includes_tier2": bool(entry.get("includes_tier2")),
        "image_ref": entry.get("image_ref"),
        "kind": str(entry.get("kind") or "snapshot"),
        "git_head": entry.get("git_head"),
        "contract_digest": entry.get("contract_digest"),
        "artifacts": list(entry.get("artifacts") or []),
    }


def validate_snapshot_restore(
    entry: Mapping[str, Any],
    *,
    contract: env_mod.EnvConfig | None,
    env_hash: str | None = None,
    git_head: str | None = None,
    archive_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Validate snapshot metadata before restoring, refusing silent loss."""
    if not isinstance(entry, Mapping):
        raise OciScaleError("Snapshot entry is invalid")
    recorded_digest = entry.get("contract_digest")
    current_digest = contract_digest(contract)
    if recorded_digest != current_digest:
        raise OciScaleError(
            f"Snapshot contract mismatch: recorded {recorded_digest!r}, "
            f"current contract digest {current_digest!r}"
        )
    recorded_env_hash = entry.get("env_hash")
    if env_hash is not None and recorded_env_hash:
        if str(env_hash).strip() != str(recorded_env_hash).strip():
            raise OciScaleError(
                f"Snapshot env_hash mismatch: recorded {recorded_env_hash!r}, current {env_hash!r}"
            )
    recorded_head: str | None = None
    raw_head = entry.get("git_head")
    if raw_head is not None:
        recorded_head = str(raw_head).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{7,64}", recorded_head):
            raise OciScaleError(f"Snapshot git_head metadata is invalid: {raw_head!r}")
    if git_head is not None and recorded_head is not None:
        if str(git_head).strip().lower() != recorded_head:
            raise OciScaleError(
                f"Snapshot git HEAD mismatch: recorded {recorded_head!r}, current {git_head!r}"
            )
    raw_artifacts = entry.get("artifacts")
    recorded_artifacts: list[str] = []
    if raw_artifacts is not None:
        if not isinstance(raw_artifacts, Sequence) or isinstance(raw_artifacts, (str, bytes)):
            raise OciScaleError("Snapshot artifacts metadata is invalid")
        for item in raw_artifacts:
            rel = validate_rel_path(str(item), field="artifacts")
            if rel not in recorded_artifacts:
                recorded_artifacts.append(rel)
    raw_archives = entry.get("archives")
    if raw_archives is None:
        raw_archives = {}
    if not isinstance(raw_archives, Mapping):
        raise OciScaleError("Snapshot archives metadata is invalid")
    archives: dict[str, str] = {}
    for rel_raw, filename_raw in raw_archives.items():
        rel = validate_rel_path(str(rel_raw), field="archives")
        filename = _validate_segment("archive filename", str(filename_raw))
        if recorded_artifacts and not any(
            rel == root or rel.startswith(root + "/") for root in recorded_artifacts
        ):
            raise OciScaleError(f"Snapshot archive {rel!r} is not under recorded artifacts")
        archives[rel] = filename
    if archive_dir is not None:
        root_dir = Path(archive_dir)
        for rel, filename in archives.items():
            if not (root_dir / filename).is_file():
                raise OciScaleError(f"Snapshot tier-2 archive missing for {rel!r}: {filename}")
    return {
        "contract_digest": recorded_digest,
        "env_hash": recorded_env_hash,
        "git_head": recorded_head,
        "artifacts": recorded_artifacts,
        "archives": archives,
    }


def list_snapshots(
    executor: Any | None,
    store: SnapshotStore,
    *,
    backend_id: str,
    workspace_root: str | None = None,
) -> list[dict[str, Any]]:
    """List metadata snapshots plus available tier-3 base images."""
    out = [
        public_snapshot(entry)
        for entry in store.list(backend_id=backend_id, workspace_root=workspace_root)
    ]
    if workspace_root and executor is not None:
        try:
            slug = oci_build.workspace_slug(workspace_root)
            images = oci_build.list_managed_images(executor, workspace=slug)
            prefix = f"{oci_build.ENV_IMAGE_REPO_PREFIX}/"
            for info in images:
                ref = str(info.get("ref") or "")
                labels = info.get("labels") or {}
                if not ref.startswith(prefix):
                    continue
                digest = str(labels.get(oci_build.ENV_HASH_LABEL) or "")
                if not digest:
                    continue
                out.append(
                    {
                        "snapshot_id": f"base:{digest}",
                        "name": f"tobi-env base {digest}",
                        "backend_id": backend_id,
                        "created_at": info.get("created") or None,
                        "env_hash": digest,
                        "includes_tier2": False,
                        "image_ref": ref,
                        "kind": "base",
                    }
                )
        except Exception:  # noqa: BLE001
            pass
    return out


def delete_snapshot(
    executor: Any,
    store: SnapshotStore,
    *,
    backend_id: str,
    snapshot_id: str,
) -> bool:
    snapshot_id = _validate_segment("snapshot_id", snapshot_id)
    entry = store.get(snapshot_id)
    if entry is None:
        return False
    if str(entry.get("backend_id") or "") != backend_id:
        return False
    ref = entry.get("image_ref")
    if ref:
        try:
            executor.run(["image", "rm", str(ref)], timeout=oci_build.DEFAULT_GC_TIMEOUT_S)
        except Exception:  # noqa: BLE001
            pass
    shutil.rmtree(store.archives_dir(snapshot_id), ignore_errors=True)
    return store.remove(snapshot_id) is not None


def restore_snapshot_archives(
    executor: Any,
    *,
    archive_dir: Path,
    archives: Mapping[str, str],
    workspace_root: str,
    scope_id: str,
    image: str,
    name_prefix: str = "restore",
    timeout: float = oci_build.DEFAULT_HELPER_TIMEOUT_S,
) -> dict[str, str]:
    """Restore archived tier-2 volumes into a new per-instance scope."""
    if not archives:
        return {}
    require_host_bind_support(_executor_runtime(executor), action="snapshot tier-2 restore")
    prepared: list[tuple[str, str]] = []
    for rel_raw, filename_raw in archives.items():
        rel = validate_rel_path(str(rel_raw), field="archives")
        filename = _validate_segment("archive filename", str(filename_raw))
        if not (archive_dir / filename).is_file():
            raise OciScaleError(f"Snapshot tier-2 archive missing: {filename}")
        prepared.append((rel, filename))
    slug = oci_build.workspace_slug(workspace_root)
    restored: dict[str, str] = {}
    created: list[str] = []
    try:
        for idx, (rel, filename) in enumerate(prepared):
            vol = oci_build.tier2_volume_name(workspace_root, rel, scope_id=scope_id)
            if oci_build.ensure_volume(
                executor,
                vol,
                oci_build.helper_labels(
                    role="tier2",
                    workspace=slug,
                    extra={"tobi.tier2": rel},
                ),
            ):
                created.append(vol)
            labels = oci_build.helper_labels(
                role="helper",
                workspace=slug,
                session_id=scope_id,
                extra={"tobi.ephemeral": "true"},
            )
            cmd = f"tar -xf /backup/{filename} -C /dst"
            h = _helper_run(
                executor,
                image=image,
                inner=["/bin/sh", "-c", cmd],
                name=f"tobi-{name_prefix}-{idx}-{scope_id}",
                labels=labels,
                mounts=[(str(archive_dir), "/backup", True), (vol, "/dst", False)],
                timeout=timeout,
            )
            if int(getattr(h, "returncode", 1)) != 0:
                detail = (getattr(h, "stderr", "") or getattr(h, "stdout", "") or "").strip()
                raise OciScaleError(f"Unable to restore tier-2 path {rel!r}: {detail[:200]}")
            restored[rel] = vol
    except Exception:
        for vol in reversed(created):
            remove_volume(executor, vol)
        raise
    return restored


def copy_snapshot_archives_to_relay(
    executor: Any,
    *,
    archive_dir: Path,
    archives: Mapping[str, str],
    workspace_root: str,
    relay_volume: str,
    image: str,
    timeout: float = oci_build.DEFAULT_HELPER_TIMEOUT_S,
) -> None:
    if not archives:
        return
    require_host_bind_support(_executor_runtime(executor), action="snapshot relay seed")
    prepared: list[tuple[str, str]] = []
    for rel_raw, filename_raw in archives.items():
        rel = validate_rel_path(str(rel_raw), field="archives")
        filename = _validate_segment("archive filename", str(filename_raw))
        if not (archive_dir / filename).is_file():
            raise OciScaleError(f"Snapshot tier-2 archive missing: {filename}")
        prepared.append((rel, filename))
    slug = oci_build.workspace_slug(workspace_root)
    for idx, (rel, filename) in enumerate(prepared):
        dest = shlex.quote(f"/dst/{rel}")
        cmd = f"mkdir -p {dest} && tar -xf /backup/{filename} -C {dest}"
        labels = oci_build.helper_labels(
            role="helper",
            workspace=slug,
            extra={"tobi.ephemeral": "true"},
        )
        h = _helper_run(
            executor,
            image=image,
            inner=["/bin/sh", "-c", cmd],
            name=f"tobi-relay-load-{idx}-{oci_build.new_instance_id()}",
            labels=labels,
            mounts=[(str(archive_dir), "/backup", True), (relay_volume, "/dst", False)],
            timeout=timeout,
        )
        if int(getattr(h, "returncode", 1)) != 0:
            detail = (getattr(h, "stderr", "") or getattr(h, "stdout", "") or "").strip()
            raise OciScaleError(f"Unable to seed relay with {rel!r}: {detail[:200]}")


def _walk_host_files(
    workspace_root: Path,
    paths: Iterable[str],
    *,
    max_files: int = 5000,
) -> tuple[list[dict[str, Any]], int]:
    files: list[dict[str, Any]] = []
    total = 0
    root_base = workspace_root.resolve()
    for rel in paths:
        root = root_base / rel
        if not root.exists():
            continue
        candidates = [root] if root.is_file() else sorted(root.rglob("*"))
        for path in candidates:
            if not path.is_file():
                continue
            try:
                resolved = path.resolve(strict=False)
                if not _path_within(root_base, resolved):
                    continue
                size = path.stat().st_size
                rel_path = path.relative_to(root_base).as_posix()
            except (OSError, ValueError):
                continue
            total += size
            if len(files) < max_files:
                files.append(
                    {
                        "path": rel_path,
                        "size_bytes": int(size),
                        "host_path": str(path),
                        "source": "tier2_volume",
                    }
                )
    return files, total


def export_artifacts(
    executor: Any,
    *,
    thread_id: str,
    workspace_root: str,
    contract: env_mod.EnvConfig | None,
    paths: Sequence[str] | None,
    destination: str,
    image: str,
    scope_id: str | None = None,
    timeout: float = oci_build.DEFAULT_HELPER_TIMEOUT_S,
) -> dict[str, Any]:
    """Copy tier-2 artifact volumes to the host workspace or a relay volume."""
    if destination not in {"host", "relay"}:
        raise OciScaleError("destination must be host or relay")
    ws_path = Path(workspace_root).expanduser().resolve()
    ws = str(ws_path)
    selected = normalize_artifact_paths(contract, paths)
    roots = artifact_roots(contract)
    if not selected:
        out: dict[str, Any] = {"destination": destination, "files": [], "total_bytes": 0}
        if destination == "relay":
            relay_id = oci_build.new_relay_id()
            ensure_relay_volume(executor, relay_id=relay_id, workspace_root=ws)
            out["relay_id"] = relay_id
        return out
    slug = oci_build.workspace_slug(ws)
    if destination == "relay":
        relay_id = oci_build.new_relay_id()
        relay_vol = ensure_relay_volume(executor, relay_id=relay_id, workspace_root=ws)
        files: list[dict[str, Any]] = []
        total = 0
        try:
            for idx, rel in enumerate(selected):
                root, sub = _artifact_match(roots, rel)
                vol = oci_build.tier2_volume_name(ws, root, scope_id=scope_id)
                if oci_build.inspect_volume(executor, vol) is None:
                    continue
                src = "/src" + (f"/{shlex.quote(sub)}" if sub else "")
                dest = shlex.quote(f"/dst/{rel}")
                cmd = (
                    f"mkdir -p {dest} && cp -a {src}/. {dest}/ && "
                    f"cd /dst && find {shlex.quote(rel)} -type f -exec wc -c {{}} +"
                )
                labels = oci_build.helper_labels(
                    role="helper",
                    workspace=slug,
                    session_id=thread_id,
                    extra={"tobi.ephemeral": "true"},
                )
                h = _helper_run(
                    executor,
                    image=image,
                    inner=["/bin/sh", "-c", cmd],
                    name=f"tobi-export-{idx}-{oci_build.new_instance_id()}",
                    labels=labels,
                    mounts=[(vol, "/src", True), (relay_vol, "/dst", False)],
                    timeout=timeout,
                )
                if int(getattr(h, "returncode", 1)) != 0:
                    detail = (getattr(h, "stderr", "") or getattr(h, "stdout", "") or "").strip()
                    raise OciScaleError(f"Unable to export {rel!r} to relay: {detail[:200]}")
                parsed_files, parsed_total = _parse_wc_output(getattr(h, "stdout", "") or "")
                for item in parsed_files:
                    files.append(
                        {
                            "path": item["path"],
                            "size_bytes": item["size_bytes"],
                            "source": "tier2_volume",
                        }
                    )
                total += parsed_total
        except Exception:
            remove_volume(executor, relay_vol)
            raise
        return {
            "destination": "relay",
            "relay_id": relay_id,
            "files": files,
            "total_bytes": total,
        }
    # destination == host
    require_host_bind_support(_executor_runtime(executor), action="artifact export to host")
    for rel in selected:
        validate_host_artifact_target(ws_path, rel)
    user = oci_build.posix_user_spec()
    for idx, rel in enumerate(selected):
        root, sub = _artifact_match(roots, rel)
        vol = oci_build.tier2_volume_name(ws, root, scope_id=scope_id)
        if oci_build.inspect_volume(executor, vol) is None:
            continue
        src = "/src" + (f"/{shlex.quote(sub)}" if sub else "")
        dest = shlex.quote(f"/dst/{rel}")
        parent = shlex.quote(str(Path(f"/dst/{rel}").parent))
        cmd = f"mkdir -p {parent} && cp -a {src}/. {dest}/"
        labels = oci_build.helper_labels(
            role="helper",
            workspace=slug,
            session_id=thread_id,
            extra={"tobi.ephemeral": "true"},
        )
        h = _helper_run(
            executor,
            image=image,
            inner=["/bin/sh", "-c", cmd],
            name=f"tobi-export-host-{idx}-{oci_build.new_instance_id()}",
            labels=labels,
            mounts=[(vol, "/src", True), (ws, "/dst", False)],
            timeout=timeout,
            user=user,
        )
        if int(getattr(h, "returncode", 1)) != 0:
            detail = (getattr(h, "stderr", "") or getattr(h, "stdout", "") or "").strip()
            raise OciScaleError(f"Unable to export {rel!r} to host: {detail[:200]}")
    files, total = _walk_host_files(ws_path, selected)
    return {"destination": "host", "files": files, "total_bytes": total}


def _validate_relay_volume_info(
    info: Mapping[str, Any] | None,
    *,
    relay_id: str,
    allowed_workspaces: Sequence[str],
) -> None:
    if info is None:
        raise OciScaleError(f"Relay volume not found for relay_id {relay_id!r}")
    labels = info.get("labels") or {}
    if str(labels.get(oci_build.MANAGED_LABEL) or "") != "true":
        raise OciScaleError(f"Relay volume for {relay_id!r} is not a managed volume")
    if str(labels.get(oci_build.ROLE_LABEL) or "") != "relay":
        raise OciScaleError(f"Relay volume for {relay_id!r} has an invalid role label")
    if str(labels.get(oci_build.RELAY_LABEL) or "") != relay_id:
        raise OciScaleError(f"Relay volume label mismatch for relay_id {relay_id!r}")
    owner = str(labels.get(oci_build.WORKSPACE_LABEL) or "")
    if not owner or owner not in set(allowed_workspaces):
        raise OciScaleError(f"Relay volume for {relay_id!r} belongs to a different workspace")


def verify_relay_volume(
    executor: Any,
    *,
    relay_id: str,
    workspace_root: str,
    allow_workspace_roots: Sequence[str] = (),
) -> str:
    """Verify a relay volume exists and is owned by the expected workspace."""
    relay_id = _validate_segment("relay_id", relay_id)
    relay_vol = oci_build.relay_volume_name(relay_id)
    slugs = [oci_build.workspace_slug(workspace_root)]
    for extra in allow_workspace_roots:
        if str(extra or "").strip():
            slug = oci_build.workspace_slug(extra)
            if slug not in slugs:
                slugs.append(slug)
    info = oci_build.inspect_volume(executor, relay_vol)
    _validate_relay_volume_info(info, relay_id=relay_id, allowed_workspaces=slugs)
    return relay_vol


def remove_relay_volume(
    executor: Any,
    *,
    relay_id: str,
    workspace_root: str | None = None,
    allow_workspace_roots: Sequence[str] = (),
    timeout: float = oci_build.DEFAULT_GC_TIMEOUT_S,
) -> bool:
    """Remove a relay volume only after label/ownership verification."""
    try:
        relay_id = _validate_segment("relay_id", relay_id)
    except OciScaleError:
        return False
    relay = oci_build.relay_volume_name(relay_id)
    info = oci_build.inspect_volume(executor, relay)
    if info is None:
        return False
    labels = info.get("labels") or {}
    if str(labels.get(oci_build.MANAGED_LABEL) or "") != "true":
        return False
    if str(labels.get(oci_build.ROLE_LABEL) or "") != "relay":
        return False
    if str(labels.get(oci_build.RELAY_LABEL) or "") != relay_id:
        return False
    if workspace_root is not None:
        roots = [workspace_root]
        roots.extend(str(extra) for extra in allow_workspace_roots if str(extra or "").strip())
        allowed = {oci_build.workspace_slug(root) for root in roots}
        owner = str(labels.get(oci_build.WORKSPACE_LABEL) or "")
        if owner not in allowed:
            return False
    return remove_volume(executor, relay, timeout=timeout)


def cleanup_tier2_scope_volumes(
    executor: Any,
    *,
    workspace_root: str,
    artifacts: Sequence[str],
    scope_id: str,
) -> list[str]:
    """Remove label-verified tier-2 volumes for a temporary fork scope."""
    slug = oci_build.workspace_slug(workspace_root)
    removed: list[str] = []
    for rel_raw in artifacts:
        rel = validate_rel_path(str(rel_raw), field="artifacts")
        vol = oci_build.tier2_volume_name(workspace_root, rel, scope_id=scope_id)
        info = oci_build.inspect_volume(executor, vol)
        if info is None:
            continue
        labels = info.get("labels") or {}
        if str(labels.get(oci_build.MANAGED_LABEL) or "") != "true":
            continue
        if str(labels.get(oci_build.ROLE_LABEL) or "") != "tier2":
            continue
        if str(labels.get(oci_build.WORKSPACE_LABEL) or "") != slug:
            continue
        if str(labels.get(oci_build.TIER2_LABEL) or "") != rel:
            continue
        if remove_volume(executor, vol):
            removed.append(vol)
    return removed


def ensure_relay_volume(executor: Any, *, relay_id: str, workspace_root: str) -> str:
    relay_id = _validate_segment("relay_id", relay_id)
    relay = oci_build.relay_volume_name(relay_id)
    slug = oci_build.workspace_slug(workspace_root)
    info = oci_build.inspect_volume(executor, relay)
    if info is not None:
        _validate_relay_volume_info(info, relay_id=relay_id, allowed_workspaces=[slug])
        return relay
    created = oci_build.ensure_volume(
        executor,
        relay,
        oci_build.helper_labels(
            role="relay",
            workspace=slug,
            extra={oci_build.RELAY_LABEL: relay_id},
        ),
    )
    if not created:
        info = oci_build.inspect_volume(executor, relay)
        _validate_relay_volume_info(info, relay_id=relay_id, allowed_workspaces=[slug])
    return relay


def import_artifacts(
    executor: Any,
    *,
    thread_id: str,
    workspace_root: str,
    contract: env_mod.EnvConfig | None,
    relay_id: str,
    paths: Sequence[str] | None,
    image: str,
    scope_id: str | None = None,
    relay_workspace_root: str | None = None,
    timeout: float = oci_build.DEFAULT_HELPER_TIMEOUT_S,
) -> dict[str, Any]:
    """Copy tier-2 artifacts from a relay volume into target tier-2 volumes."""
    _validate_segment("relay_id", relay_id)
    ws = str(Path(workspace_root).expanduser().resolve())
    if relay_workspace_root is not None:
        relay_vol = verify_relay_volume(
            executor,
            relay_id=relay_id,
            workspace_root=relay_workspace_root,
            allow_workspace_roots=(ws,),
        )
    else:
        relay_vol = verify_relay_volume(executor, relay_id=relay_id, workspace_root=ws)
    selected = normalize_artifact_paths(contract, paths)
    roots = artifact_roots(contract)
    files_imported = 0
    bytes_imported = 0
    imported_paths: list[str] = []
    slug = oci_build.workspace_slug(ws)
    created: list[str] = []
    try:
        for idx, rel in enumerate(selected):
            root, sub = _artifact_match(roots, rel)
            vol = oci_build.tier2_volume_name(ws, root, scope_id=scope_id)
            if oci_build.ensure_volume(
                executor,
                vol,
                oci_build.helper_labels(
                    role="tier2",
                    workspace=slug,
                    extra={"tobi.tier2": root},
                ),
            ):
                created.append(vol)
            src_dir = shlex.quote(f"/relay/{rel}")
            dest_dir = shlex.quote("/dst" + (f"/{sub}" if sub else ""))
            cmd = (
                f"mkdir -p {dest_dir} && cp -a {src_dir}/. {dest_dir}/ && "
                f"cd {src_dir} && find . -type f -exec wc -c {{}} +"
            )
            labels = oci_build.helper_labels(
                role="helper",
                workspace=slug,
                session_id=thread_id,
                extra={"tobi.ephemeral": "true"},
            )
            h = _helper_run(
                executor,
                image=image,
                inner=["/bin/sh", "-c", cmd],
                name=f"tobi-import-{idx}-{oci_build.new_instance_id()}",
                labels=labels,
                mounts=[(relay_vol, "/relay", True), (vol, "/dst", False)],
                timeout=timeout,
            )
            if int(getattr(h, "returncode", 1)) != 0:
                detail = (getattr(h, "stderr", "") or getattr(h, "stdout", "") or "").strip()
                raise OciScaleError(f"Unable to import {rel!r} from relay: {detail[:200]}")
            parsed_files, parsed_total = _parse_wc_output(getattr(h, "stdout", "") or "")
            files_imported += len(parsed_files)
            bytes_imported += parsed_total
            imported_paths.append(rel)
    except Exception:
        for vol in reversed(created):
            remove_volume(executor, vol)
        raise
    return {
        "relay_id": relay_id,
        "files_imported": files_imported,
        "bytes_imported": bytes_imported,
        "paths": imported_paths,
    }


def _git_env() -> dict[str, str]:
    allow = {
        "PATH",
        "PATHEXT",
        "HOME",
        "USER",
        "USERNAME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_CONFIG_GLOBAL",
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allow}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run_git(args: Sequence[str], *, cwd: str | None = None, timeout: float = 120.0) -> Any:
    return run_sync(
        ["git", *[str(a) for a in args]],
        cwd=cwd,
        env=_git_env(),
        timeout=timeout,
    )


def prepare_fork_workspace(
    mode: str,
    source_root: str,
    dest_root: str | os.PathLike[str],
    *,
    instance_id: str,
    timeout: float = 120.0,
    base_ref: str | None = None,
    runtime: Any | None = None,
) -> tuple[str, bool, str | None]:
    """Prepare an isolated fork workspace.

    Returns ``(workspace_root, readonly, created_path)`` where
    ``created_path`` is the newly-created worktree/clone to clean up later.
    """
    if runtime is not None:
        require_host_bind_support(runtime, action="fork workspace preparation")
    src = str(Path(source_root).expanduser().resolve())
    if mode == "readonly":
        return src, True, None
    if mode not in {"worktree", "git_clone"}:
        raise OciScaleError(f"Unsupported workspace_mode: {mode!r}")
    instance_id = _validate_segment("instance_id", instance_id)
    commit = "HEAD"
    if base_ref is not None:
        ref = str(base_ref).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{7,64}", ref):
            raise OciScaleError(f"Invalid fork base_ref: {base_ref!r}")
        commit = ref
    if not (Path(src) / ".git").exists():
        raise OciScaleError(f"workspace is not a git repository: {src!r}")
    dest_base = Path(dest_root) / ("worktrees" if mode == "worktree" else "clones")
    dest_base = dest_base / oci_build.workspace_slug(src)
    dest_base.mkdir(parents=True, exist_ok=True)
    dest = dest_base / f"{mode}-{instance_id}"
    if dest.exists():
        raise OciScaleError(f"fork destination already exists: {dest}")
    if mode == "worktree":
        proc = _run_git(
            ["-C", src, "worktree", "add", "--detach", str(dest), commit],
            timeout=timeout,
        )
        if int(getattr(proc, "returncode", 1)) != 0:
            detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
            raise OciScaleError(f"git worktree add failed: {detail[:240]}")
        return str(dest), False, str(dest)
    proc = _run_git(
        ["clone", "--local", src, str(dest)],
        timeout=timeout,
    )
    if int(getattr(proc, "returncode", 1)) != 0:
        shutil.rmtree(dest, ignore_errors=True)
        detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
        raise OciScaleError(f"git clone failed: {detail[:240]}")
    if base_ref is not None:
        proc = _run_git(
            ["-C", str(dest), "checkout", "--detach", commit],
            timeout=timeout,
        )
        if int(getattr(proc, "returncode", 1)) != 0:
            shutil.rmtree(dest, ignore_errors=True)
            detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
            raise OciScaleError(f"git checkout snapshot base {commit} failed: {detail[:240]}")
    return str(dest), False, str(dest)


def cleanup_fork_workspace(mode: str, source_root: str, created_path: str | None) -> None:
    if not created_path:
        return
    if mode not in {"worktree", "git_clone"}:
        return
    try:
        src = Path(source_root).expanduser().resolve()
        created = Path(created_path).expanduser().resolve()
    except OSError:
        return
    if created == src or created in src.parents:
        return
    if not created.name.startswith(f"{mode}-"):
        return
    if mode == "worktree":
        try:
            _run_git(["-C", str(src), "worktree", "remove", "--force", str(created)])
        except Exception:  # noqa: BLE001
            pass
    if created.exists():
        shutil.rmtree(created, ignore_errors=True)
