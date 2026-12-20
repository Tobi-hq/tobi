"""Real-time Tobi Core workspace file sync engine for ``proxied`` sandboxes."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import fnmatch
import hashlib
import inspect
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from tobi_core.types import (
    FileSyncChange,
    FileSyncConflictPolicy,
    FileSyncDirection,
    FileSyncState,
    FileSyncStatus,
)

from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from .local_session import _uid

SANDBOX_BACKEND_NOT_FOUND = getattr(_errors, "SANDBOX_BACKEND_NOT_FOUND", -32014)

DEFAULT_SYNC_IGNORES: tuple[str, ...] = (
    ".git",
    ".git/**",
    "node_modules",
    "node_modules/**",
    "__pycache__",
    "__pycache__/**",
    ".venv",
    ".venv/**",
    ".DS_Store",
    "*.pyc",
)

MAX_SYNC_FILE_BYTES = 16 * 1024 * 1024
DEFAULT_SYNC_CONCURRENCY = 8
MIN_SYNC_CONCURRENCY = 1
MAX_SYNC_CONCURRENCY = 32
_MAX_RECENT_CHANGES = 20


def _clamp_concurrency(value: int | None) -> int:
    if value is None:
        return DEFAULT_SYNC_CONCURRENCY
    return max(MIN_SYNC_CONCURRENCY, min(MAX_SYNC_CONCURRENCY, int(value)))


@dataclass(slots=True)
class _FileEntry:
    rel_path: str
    size: int
    mtime: float | None
    sha256: str | None = None


@dataclass(slots=True)
class _SyncBaseline:
    local_size: int | None
    local_mtime: float | None
    local_sha: str | None
    remote_size: int | None
    remote_mtime: float | None
    remote_sha: str | None


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_remote_subpath(raw: str | None) -> str:
    txt = str(raw or ".").strip().replace("\\", "/")
    if not txt or txt == ".":
        return "."
    parts: list[str] = []
    for part in txt.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            raise RpcError(INVALID_PARAMS, f"remote_path cannot traverse upwards: {raw!r}")
        parts.append(part)
    return "/".join(parts) if parts else "."


def _should_ignore(rel_posix: str, patterns: list[str]) -> bool:
    norm = rel_posix.strip("/")
    if not norm:
        return False
    parts = norm.split("/")
    name = parts[-1]
    for pat in patterns:
        p = str(pat or "").strip().replace("\\", "/")
        while p.startswith("./"):
            p = p[2:]
        p = p.lstrip("/")
        if not p:
            continue
        base_dir = p[:-3] if p.endswith("/**") else p
        if fnmatch.fnmatch(norm, p) or fnmatch.fnmatch(name, p):
            return True
        if "/" not in base_dir and base_dir in parts:
            return True
        if p.endswith("/**") and (norm == base_dir or norm.startswith(f"{base_dir}/")):
            return True
    return False


def _scan_local_dir_sync(local_root: Path, patterns: list[str]) -> dict[str, _FileEntry]:
    entries: dict[str, _FileEntry] = {}
    if not local_root.exists():
        return entries
    root_resolved = local_root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        cur_dir = Path(dirpath)
        try:
            rel_dir = cur_dir.resolve().relative_to(root_resolved).as_posix()
        except ValueError:
            dirnames[:] = []
            continue
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            rel = d if rel_dir == "." else f"{rel_dir}/{d}"
            if not _should_ignore(rel, patterns):
                kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fn in sorted(filenames):
            rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
            if _should_ignore(rel, patterns):
                continue
            fp = cur_dir / fn
            try:
                if fp.is_symlink():
                    continue
                st = fp.stat()
                if not os.path.isfile(fp) or st.st_size > MAX_SYNC_FILE_BYTES:
                    continue
                entries[rel] = _FileEntry(
                    rel_path=rel,
                    size=int(st.st_size),
                    mtime=float(st.st_mtime),
                )
            except OSError:
                continue
    return entries


def _read_local_bytes_sync(fp: Path) -> bytes:
    return fp.read_bytes()


def _write_local_bytes_sync(fp: Path, data: bytes) -> float:
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_name(f".{fp.name}.tobi-sync.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, fp)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    return float(fp.stat().st_mtime)


def _unlink_local_sync(fp: Path, root: Path) -> bool:
    if not fp.exists():
        return False
    fp.unlink()
    parent = fp.parent
    while parent != root and parent.is_dir():
        try:
            next(parent.iterdir())
            break
        except StopIteration:
            with contextlib.suppress(OSError):
                parent.rmdir()
            parent = parent.parent
    return True


def _mtime_matches(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) < 1e-5


class WorkspaceFileSyncEngine:
    """Core-level bidirectional / unidirectional file sync for ``proxied`` sandboxes."""

    def __init__(
        self,
        session: Any,
        *,
        on_update: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self._session = session
        self._on_update = on_update
        self._lock = asyncio.Lock()
        self._watch_task: asyncio.Task[None] | None = None

        self.sync_id: str = ""
        self.state: FileSyncState = "idle"
        self.direction: FileSyncDirection = "bidirectional"
        self.conflict: FileSyncConflictPolicy = "newer"
        self.watch: bool = False
        self.delete: bool = False
        self.interval_ms: int = 1000
        self.concurrency: int = DEFAULT_SYNC_CONCURRENCY
        self.local_root: Path = Path(getattr(session, "workspace_root", "") or ".").resolve()
        self.remote_root: str = "."
        self.ignore: list[str] = list(DEFAULT_SYNC_IGNORES)
        self.files_uploaded: int = 0
        self.files_downloaded: int = 0
        self.files_deleted: int = 0
        self.last_sync_at: float | None = None
        self.last_error: str | None = None
        self.recent_changes: list[FileSyncChange] = []
        self._baselines: dict[str, _SyncBaseline] = {}

    def set_on_update(self, cb: Callable[[dict[str, Any]], Any] | None) -> None:
        self._on_update = cb

    def status_dict(self) -> dict[str, Any]:
        return FileSyncStatus(
            sync_id=self.sync_id,
            session_id=str(getattr(self._session, "session_id", "")),
            thread_id=str(getattr(self._session, "thread_id", "")),
            backend_id=str(getattr(self._session, "backend_id", "")),
            engine="core_fallback",
            state=self.state,
            direction=self.direction,
            conflict=self.conflict,
            watch=self.watch,
            delete=self.delete,
            interval_ms=self.interval_ms,
            concurrency=self.concurrency,
            local_path=str(self.local_root),
            remote_path=self.remote_root,
            ignore=list(self.ignore),
            files_uploaded=self.files_uploaded,
            files_downloaded=self.files_downloaded,
            files_deleted=self.files_deleted,
            last_sync_at=self.last_sync_at,
            last_error=self.last_error,
            recent_changes=list(self.recent_changes),
        ).model_dump()

    def _emit_update(self) -> None:
        cb = self._on_update
        if cb is None:
            return
        payload = self.status_dict()
        with contextlib.suppress(Exception):
            res = cb(payload)
            if inspect.isawaitable(res):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    return
                loop.create_task(res)

    def _resolve_local_root(self, local_path: str | None) -> Path:
        ws_root = Path(getattr(self._session, "workspace_root", "") or ".").resolve()
        raw = str(local_path or "").strip()
        if not raw:
            return ws_root
        candidate = Path(raw)
        resolved = (
            candidate.resolve() if candidate.is_absolute() else (ws_root / candidate).resolve()
        )
        if resolved != ws_root and not resolved.is_relative_to(ws_root):
            raise RpcError(
                INVALID_PARAMS,
                "local_path must stay inside the thread workspace_root",
                {"local_path": raw, "workspace_root": str(ws_root)},
            )
        return resolved

    def _remote_join(self, rel_posix: str) -> str:
        rel_clean = rel_posix.strip("/")
        if self.remote_root == ".":
            return rel_clean or "."
        if not rel_clean:
            return self.remote_root
        return f"{self.remote_root}/{rel_clean}"

    async def _scan_remote_dir(self, patterns: list[str]) -> dict[str, _FileEntry]:
        entries: dict[str, _FileEntry] = {}
        frontier: list[tuple[str, str]] = [(self.remote_root, ".")]
        seen_dirs: set[str] = set()
        sem = asyncio.Semaphore(self.concurrency)

        async def _list_one(remote_dir: str, rel_dir: str) -> list[tuple[str, str]]:
            async with sem:
                try:
                    res = await self._session.fs_list(remote_dir, include_hidden=True, max_depth=0)
                except TypeError:
                    res = await self._session.fs_list(remote_dir)
            raw_items = res.get("entries", []) if isinstance(res, dict) else list(res or [])
            next_dirs: list[tuple[str, str]] = []
            for item in raw_items:
                d = (
                    item
                    if isinstance(item, dict)
                    else (item.model_dump() if hasattr(item, "model_dump") else {})
                )
                raw_name = str(d.get("name") or "").strip()
                raw_path = (
                    str(d.get("rel_path") or d.get("path") or "")
                    .strip()
                    .replace("\\", "/")
                    .lstrip("./")
                )
                name = raw_name or PurePosixPath(raw_path).name
                if not name or name in {".", ".."} or "/" in name or "\\" in name:
                    continue
                rel = name if rel_dir == "." else f"{rel_dir}/{name}"
                if _should_ignore(rel, patterns):
                    continue
                kind = str(d.get("kind") or "").lower()
                is_dir = kind == "dir" if kind else bool(d.get("is_dir", False))
                remote_child = self._remote_join(rel)
                if is_dir:
                    next_dirs.append((remote_child, rel))
                    continue
                size_raw = d.get("size_bytes") if "size_bytes" in d else d.get("size", 0)
                size = int(size_raw or 0)
                if size > MAX_SYNC_FILE_BYTES:
                    continue
                raw_mtime = d.get("mtime")
                mtime = float(raw_mtime) if raw_mtime is not None and float(raw_mtime) > 0 else None
                entries[rel] = _FileEntry(rel_path=rel, size=size, mtime=mtime)
            return next_dirs

        while frontier:
            batch: list[tuple[str, str]] = []
            for remote_dir, rel_dir in frontier:
                if remote_dir not in seen_dirs:
                    seen_dirs.add(remote_dir)
                    batch.append((remote_dir, rel_dir))
            if not batch:
                break
            results = await asyncio.gather(*(_list_one(r, rel) for r, rel in batch))
            frontier = [child for sub in results for child in sub]
        return entries

    async def _read_local(self, entry: _FileEntry) -> tuple[bytes, str]:
        fp = (self.local_root / entry.rel_path).resolve()
        if not fp.is_relative_to(self.local_root):
            raise RpcError(INVALID_PARAMS, f"Path escapes workspace_root: {entry.rel_path!r}")
        data = await asyncio.to_thread(_read_local_bytes_sync, fp)
        sha = _sha256_bytes(data)
        entry.sha256 = sha
        return data, sha

    async def _read_remote(self, entry: _FileEntry) -> tuple[bytes, str]:
        remote_target = self._remote_join(entry.rel_path)
        try:
            raw = await self._session.fs_read(
                remote_target, encoding="binary", max_bytes=MAX_SYNC_FILE_BYTES
            )
        except TypeError:
            raw = await self._session.fs_read(remote_target, binary=True)
        if isinstance(raw, dict):
            if raw.get("ok") is False:
                raise OSError(
                    str(raw.get("error") or f"Failed to read remote file: {remote_target}")
                )
            b64_content = str(raw.get("content") or "")
            try:
                data = base64.b64decode(b64_content.encode("ascii"))
            except Exception:  # noqa: BLE001
                data = b64_content.encode("utf-8", errors="replace")
        elif isinstance(raw, (bytes, bytearray)):
            data = bytes(raw)
        else:
            data = str(raw).encode("utf-8")
        sha = _sha256_bytes(data)
        entry.sha256 = sha
        return data, sha

    def _record_change(
        self,
        rel_path: str,
        action: str,
        size: int,
    ) -> None:
        chg = FileSyncChange(path=rel_path, action=action, size=size, ts=time.time())  # type: ignore[arg-type]
        self.recent_changes.append(chg)
        if len(self.recent_changes) > _MAX_RECENT_CHANGES:
            del self.recent_changes[: len(self.recent_changes) - _MAX_RECENT_CHANGES]

    async def _upload_file(
        self,
        rel: str,
        loc: _FileEntry,
        *,
        data: bytes | None = None,
        sha: str | None = None,
    ) -> _SyncBaseline:
        if data is None or sha is None:
            data, sha = await self._read_local(loc)
        remote_target = self._remote_join(rel)
        await self._session.fs_write(remote_target, data)
        r_mtime: float | None = None
        r_size = len(data)
        with contextlib.suppress(Exception):
            st = await self._session.fs_stat(remote_target)
            if isinstance(st, dict):
                raw_mtime = st.get("mtime")
                if raw_mtime is not None and float(raw_mtime) > 0:
                    r_mtime = float(raw_mtime)
                size_val = st.get("size_bytes") if "size_bytes" in st else st.get("size")
                if size_val is not None:
                    r_size = int(size_val)
        self.files_uploaded += 1
        self._record_change(rel, "uploaded", len(data))
        return _SyncBaseline(
            local_size=loc.size,
            local_mtime=loc.mtime,
            local_sha=sha,
            remote_size=r_size,
            remote_mtime=r_mtime,
            remote_sha=sha,
        )

    async def _download_file(
        self,
        rel: str,
        rem: _FileEntry,
        *,
        data: bytes | None = None,
        sha: str | None = None,
    ) -> _SyncBaseline:
        if data is None or sha is None:
            data, sha = await self._read_remote(rem)
        fp = (self.local_root / rel).resolve()
        if not fp.is_relative_to(self.local_root):
            raise RpcError(INVALID_PARAMS, f"Path escapes workspace_root: {rel!r}")
        l_mtime = await asyncio.to_thread(_write_local_bytes_sync, fp, data)
        self.files_downloaded += 1
        self._record_change(rel, "downloaded", len(data))
        return _SyncBaseline(
            local_size=len(data),
            local_mtime=l_mtime,
            local_sha=sha,
            remote_size=rem.size,
            remote_mtime=rem.mtime,
            remote_sha=sha,
        )

    async def _sync_single_path(
        self,
        rel: str,
        loc: _FileEntry | None,
        rem: _FileEntry | None,
        direction: FileSyncDirection,
        sem: asyncio.Semaphore,
    ) -> int:
        base = self._baselines.get(rel)

        if loc is None and rem is None:
            self._baselines.pop(rel, None)
            return 0

        async with sem:
            # Local-only file
            if loc is not None and rem is None:
                if direction == "download":
                    if self.delete and base is not None and base.remote_sha is not None:
                        fp = (self.local_root / rel).resolve()
                        if fp.is_relative_to(self.local_root):
                            removed = await asyncio.to_thread(
                                _unlink_local_sync, fp, self.local_root
                            )
                            if removed:
                                self.files_deleted += 1
                                self._record_change(rel, "deleted_local", 0)
                                self._baselines.pop(rel, None)
                                return 1
                        self._baselines.pop(rel, None)
                    return 0

                if base is not None and base.remote_sha is not None:
                    if self.delete:
                        fp = (self.local_root / rel).resolve()
                        if fp.is_relative_to(self.local_root):
                            removed = await asyncio.to_thread(
                                _unlink_local_sync, fp, self.local_root
                            )
                            if removed:
                                self.files_deleted += 1
                                self._record_change(rel, "deleted_local", 0)
                                self._baselines.pop(rel, None)
                                return 1
                        self._baselines.pop(rel, None)
                        return 0
                    if base.local_size == loc.size and _mtime_matches(base.local_mtime, loc.mtime):
                        base.remote_size = None
                        base.remote_mtime = None
                        base.remote_sha = None
                        return 0
                    _, l_sha = await self._read_local(loc)
                    if l_sha != base.local_sha:
                        self._baselines[rel] = await self._upload_file(rel, loc, sha=l_sha)
                        return 1
                    base.remote_size = None
                    base.remote_mtime = None
                    base.remote_sha = None
                    return 0

                self._baselines[rel] = await self._upload_file(rel, loc)
                return 1

            # Remote-only file
            if rem is not None and loc is None:
                if direction == "upload":
                    if self.delete and base is not None and base.local_sha is not None:
                        del_res = await self._session.fs_delete(self._remote_join(rel))
                        deleted = (
                            bool(del_res.get("deleted", del_res.get("ok", False)))
                            if isinstance(del_res, dict)
                            else bool(del_res)
                        )
                        self._baselines.pop(rel, None)
                        if deleted:
                            self.files_deleted += 1
                            self._record_change(rel, "deleted_remote", 0)
                            return 1
                    return 0

                if base is not None and base.local_sha is not None:
                    if self.delete:
                        del_res = await self._session.fs_delete(self._remote_join(rel))
                        deleted = (
                            bool(del_res.get("deleted", del_res.get("ok", False)))
                            if isinstance(del_res, dict)
                            else bool(del_res)
                        )
                        self._baselines.pop(rel, None)
                        if deleted:
                            self.files_deleted += 1
                            self._record_change(rel, "deleted_remote", 0)
                            return 1
                        return 0
                    if base.remote_size == rem.size and _mtime_matches(
                        base.remote_mtime, rem.mtime
                    ):
                        base.local_size = None
                        base.local_mtime = None
                        base.local_sha = None
                        return 0
                    _, r_sha = await self._read_remote(rem)
                    if r_sha != base.remote_sha:
                        self._baselines[rel] = await self._download_file(rel, rem, sha=r_sha)
                        return 1
                    base.local_size = None
                    base.local_mtime = None
                    base.local_sha = None
                    return 0

                self._baselines[rel] = await self._download_file(rel, rem)
                return 1

            # Both exist
            assert loc is not None and rem is not None
            if base is None:
                l_data, l_sha = await self._read_local(loc)
                r_data, r_sha = await self._read_remote(rem)
                if l_sha == r_sha:
                    self._baselines[rel] = _SyncBaseline(
                        local_size=loc.size,
                        local_mtime=loc.mtime,
                        local_sha=l_sha,
                        remote_size=rem.size,
                        remote_mtime=rem.mtime,
                        remote_sha=r_sha,
                    )
                    return 0
                if direction == "upload":
                    self._baselines[rel] = await self._upload_file(rel, loc, data=l_data, sha=l_sha)
                elif direction == "download":
                    self._baselines[rel] = await self._download_file(
                        rel, rem, data=r_data, sha=r_sha
                    )
                else:
                    choose_local = (
                        True
                        if self.conflict == "local"
                        else (
                            False
                            if self.conflict == "remote"
                            else ((loc.mtime or 0.0) >= (rem.mtime or 0.0))
                        )
                    )
                    if choose_local:
                        self._baselines[rel] = await self._upload_file(
                            rel, loc, data=l_data, sha=l_sha
                        )
                    else:
                        self._baselines[rel] = await self._download_file(
                            rel, rem, data=r_data, sha=r_sha
                        )
                return 1

            loc_fast_same = (
                base.local_sha is not None
                and base.local_size == loc.size
                and _mtime_matches(base.local_mtime, loc.mtime)
            )
            rem_fast_same = (
                base.remote_sha is not None
                and base.remote_size == rem.size
                and _mtime_matches(base.remote_mtime, rem.mtime)
            )
            if loc_fast_same and rem_fast_same:
                return 0

            l_data: bytes | None = None
            l_sha = base.local_sha
            if not loc_fast_same:
                l_data, l_sha = await self._read_local(loc)
            r_data: bytes | None = None
            r_sha = base.remote_sha
            if not rem_fast_same:
                r_data, r_sha = await self._read_remote(rem)

            loc_changed = l_sha != base.local_sha
            rem_changed = r_sha != base.remote_sha
            if not loc_changed and not rem_changed:
                base.local_size = loc.size
                base.local_mtime = loc.mtime
                base.remote_size = rem.size
                base.remote_mtime = rem.mtime
                return 0
            if l_sha is not None and l_sha == r_sha:
                self._baselines[rel] = _SyncBaseline(
                    local_size=loc.size,
                    local_mtime=loc.mtime,
                    local_sha=l_sha,
                    remote_size=rem.size,
                    remote_mtime=rem.mtime,
                    remote_sha=r_sha,
                )
                return 0

            if direction == "upload":
                if loc_changed:
                    self._baselines[rel] = await self._upload_file(rel, loc, data=l_data, sha=l_sha)
                    return 1
                return 0
            if direction == "download":
                if rem_changed:
                    self._baselines[rel] = await self._download_file(
                        rel, rem, data=r_data, sha=r_sha
                    )
                    return 1
                return 0
            if loc_changed and not rem_changed:
                self._baselines[rel] = await self._upload_file(rel, loc, data=l_data, sha=l_sha)
                return 1
            if rem_changed and not loc_changed:
                self._baselines[rel] = await self._download_file(rel, rem, data=r_data, sha=r_sha)
                return 1
            choose_local = (
                True
                if self.conflict == "local"
                else (
                    False
                    if self.conflict == "remote"
                    else ((loc.mtime or 0.0) >= (rem.mtime or 0.0))
                )
            )
            if choose_local:
                self._baselines[rel] = await self._upload_file(rel, loc, data=l_data, sha=l_sha)
            else:
                self._baselines[rel] = await self._download_file(rel, rem, data=r_data, sha=r_sha)
            return 1

    async def _sync_pass(self, *, direction_override: FileSyncDirection | None = None) -> int:
        direction = direction_override or self.direction
        self.local_root.mkdir(parents=True, exist_ok=True)
        local_entries, remote_entries = await asyncio.gather(
            asyncio.to_thread(_scan_local_dir_sync, self.local_root, self.ignore),
            self._scan_remote_dir(self.ignore),
        )
        all_paths = sorted(set(local_entries) | set(remote_entries) | set(self._baselines))
        if not all_paths:
            self.last_sync_at = time.time()
            return 0

        sem = asyncio.Semaphore(self.concurrency)
        counts = await asyncio.gather(
            *(
                self._sync_single_path(
                    rel,
                    local_entries.get(rel),
                    remote_entries.get(rel),
                    direction,
                    sem,
                )
                for rel in all_paths
            )
        )
        mutated = sum(counts)
        self.last_sync_at = time.time()
        return mutated

    def _is_session_dead(self) -> bool:
        return getattr(self._session, "_state", None) in ("destroyed", "error") or (
            getattr(self._session, "_invalidated_reason", None) is not None
        )

    def _is_fatal_sync_error(self, exc: Exception) -> bool:
        if self._is_session_dead():
            return True
        code = getattr(exc, "code", None)
        return code == SANDBOX_BACKEND_NOT_FOUND

    async def _watch_loop(self) -> None:
        consecutive_errors = 0
        try:
            while self.watch and self.state in ("watching", "syncing", "error"):
                base_delay = max(0.1, self.interval_ms / 1000.0)
                delay = (
                    min(30.0, base_delay * (2 ** min(consecutive_errors, 5)))
                    if consecutive_errors > 0
                    else base_delay
                )
                await asyncio.sleep(delay)
                if not self.watch:
                    break
                if self._is_session_dead():
                    self.watch = False
                    self.state = "error"
                    self.last_error = (
                        getattr(self._session, "_invalidated_reason", None)
                        or "Sandbox session is no longer active"
                    )
                    self._emit_update()
                    break
                try:
                    async with self._lock:
                        self.state = "syncing"
                        mutated = await self._sync_pass()
                        consecutive_errors = 0
                        self.last_error = None
                        self.state = "watching" if self.watch else "idle"
                    if mutated > 0:
                        self._emit_update()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    self.state = "error"
                    if self._is_fatal_sync_error(exc):
                        self.watch = False
                        self._emit_update()
                        break
                    consecutive_errors += 1
                    self._emit_update()
        except asyncio.CancelledError:
            return

    async def start(
        self,
        *,
        local_path: str | None = None,
        remote_path: str = ".",
        direction: FileSyncDirection = "bidirectional",
        watch: bool = True,
        ignore: list[str] | None = None,
        delete: bool = False,
        interval_ms: int = 1000,
        conflict: FileSyncConflictPolicy = "newer",
        concurrency: int | None = None,
    ) -> dict[str, Any]:
        if direction not in ("bidirectional", "upload", "download"):
            raise RpcError(INVALID_PARAMS, f"Unsupported sync direction: {direction!r}")
        if conflict not in ("newer", "local", "remote"):
            raise RpcError(INVALID_PARAMS, f"Unsupported conflict policy: {conflict!r}")

        await self.stop()

        async with self._lock:
            new_local_root = self._resolve_local_root(local_path)
            new_remote_root = _normalize_remote_subpath(remote_path)
            if new_local_root != self.local_root or new_remote_root != self.remote_root:
                self._baselines.clear()
            self.local_root = new_local_root
            self.remote_root = new_remote_root
            self.direction = direction
            self.conflict = conflict
            self.watch = bool(watch)
            self.delete = bool(delete)
            self.interval_ms = max(100, int(interval_ms))
            if concurrency is not None:
                self.concurrency = _clamp_concurrency(concurrency)
            self.ignore = list(ignore) if ignore is not None else list(DEFAULT_SYNC_IGNORES)
            self.sync_id = self.sync_id or _uid("sync")
            self.last_error = None
            self.state = "syncing"
            try:
                await self._sync_pass()
                self.state = "watching" if self.watch else "idle"
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                self.state = "error"
                self._emit_update()
                raise

        if self.watch:
            self._watch_task = asyncio.create_task(self._watch_loop())
        self._emit_update()
        return self.status_dict()

    async def sync_now(
        self,
        *,
        direction: FileSyncDirection | None = None,
        concurrency: int | None = None,
    ) -> dict[str, Any]:
        if direction is not None and direction not in ("bidirectional", "upload", "download"):
            raise RpcError(INVALID_PARAMS, f"Unsupported sync direction: {direction!r}")
        async with self._lock:
            if not self.sync_id:
                self.sync_id = _uid("sync")
            if concurrency is not None:
                self.concurrency = _clamp_concurrency(concurrency)
            prev_watch = self.watch
            self.state = "syncing"
            try:
                await self._sync_pass(direction_override=direction)
                self.last_error = None
                self.state = "watching" if prev_watch else "idle"
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                self.state = "error"
                self._emit_update()
                raise
        self._emit_update()
        return self.status_dict()

    async def stop(self) -> bool:
        was_running = self.watch or self._watch_task is not None or self.state == "watching"
        self.watch = False
        task = self._watch_task
        self._watch_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if was_running or self.sync_id:
            self.state = "stopped"
            self._emit_update()
        return was_running


__all__ = [
    "DEFAULT_SYNC_CONCURRENCY",
    "DEFAULT_SYNC_IGNORES",
    "MAX_SYNC_CONCURRENCY",
    "MAX_SYNC_FILE_BYTES",
    "MIN_SYNC_CONCURRENCY",
    "WorkspaceFileSyncEngine",
]
