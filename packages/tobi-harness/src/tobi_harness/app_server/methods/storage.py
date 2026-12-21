"""Storage inspection and safe cleanup RPC handlers (`storage.inspect`, `storage.clean`).

Computes disk usage under ``tobi_home()`` (``~/.tobi``) without ever exposing
arbitrary host filesystem paths, and provides safe, targeted cleanup actions
that never touch user configs, credentials, themes, plugins, or running turns.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from ...errors import invalid_params
from ...paths import (
    marketplaces_dir,
    plugin_env_dir,
    plugins_dir,
    pricing_cache_path,
    run_dir,
    safe_session_dirname,
    sessions_dir,
    state_db_path,
    tobi_home,
)

_ALLOWED_CLEAN_TARGETS: frozenset[str] = frozenset(
    {
        "orphan_sessions",
        "caches_logs",
        "archived_sessions",
        "active_step_archives",
        "vacuum_db",
    }
)


def _scan_path(path: Path) -> tuple[int, int]:
    """Return ``(total_bytes, file_count)`` for a file or directory, skipping symlinks."""
    try:
        st = path.lstat()
    except OSError:
        return 0, 0
    if path.is_symlink():
        return 0, 0
    if not os.path.isdir(path):
        return int(st.st_size), 1
    total = 0
    count = 0
    stack: list[Path] = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += int(entry.stat(follow_symlinks=False).st_size)
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, count


def _remove_tree_safe(path: Path, *, root: Path) -> tuple[int, int, str | None]:
    """Delete ``path`` confined inside ``root`` and return ``(freed_bytes, deleted_files, err)``."""
    try:
        resolved_root = root.resolve()
        resolved_target = path.resolve(strict=False)
        resolved_target.relative_to(resolved_root)
    except (OSError, ValueError):
        return 0, 0, f"refused to delete path outside tobi_home: {path}"
    if resolved_target == resolved_root or not path.exists():
        return 0, 0, None
    size, files = _scan_path(path)
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        return size, files, None
    except OSError as exc:
        return 0, 0, str(exc)


def _classify_session_dirs(
    root_sessions: Path,
    active_dir_names: set[str],
    archived_dir_names: set[str],
) -> tuple[list[Path], list[Path], list[Path]]:
    """Partition ``sessions/*`` into ``(active_dirs, archived_dirs, orphan_dirs)``."""
    active_dirs: list[Path] = []
    archived_dirs: list[Path] = []
    orphan_dirs: list[Path] = []
    if not root_sessions.is_dir():
        return active_dirs, archived_dirs, orphan_dirs
    try:
        with os.scandir(root_sessions) as it:
            for entry in it:
                if entry.is_symlink():
                    continue
                p = Path(entry.path)
                if entry.name in active_dir_names:
                    active_dirs.append(p)
                elif entry.name in archived_dir_names:
                    archived_dirs.append(p)
                else:
                    orphan_dirs.append(p)
    except OSError:
        pass
    return active_dirs, archived_dirs, orphan_dirs


def _inspect_storage_sync(
    *,
    active_dir_names: set[str],
    archived_dir_names: set[str],
) -> dict[str, Any]:
    home = tobi_home()
    s_dir = sessions_dir()
    active_dirs, archived_dirs, orphan_dirs = _classify_session_dirs(
        s_dir, active_dir_names, archived_dir_names
    )

    orphan_bytes = 0
    orphan_files = 0
    for p in orphan_dirs:
        b, f = _scan_path(p)
        orphan_bytes += b
        orphan_files += f

    archived_bytes = 0
    archived_files = 0
    for p in archived_dirs:
        b, f = _scan_path(p)
        archived_bytes += b
        archived_files += f

    active_steps_bytes = 0
    active_steps_files = 0
    active_other_bytes = 0
    active_other_files = 0
    for p in active_dirs:
        total_b, total_f = _scan_path(p)
        step_b = 0
        step_f = 0
        for sub_name in ("steps", "spilled"):
            sb, sf = _scan_path(p / sub_name)
            step_b += sb
            step_f += sf
        active_steps_bytes += step_b
        active_steps_files += step_f
        active_other_bytes += max(0, total_b - step_b)
        active_other_files += max(0, total_f - step_f)

    # Caches & logs (never server.json / scheduler.lock)
    cache_bytes = 0
    cache_files = 0
    for p in (pricing_cache_path(), marketplaces_dir(), home / "cache", home / "tmp"):
        b, f = _scan_path(p)
        cache_bytes += b
        cache_files += f
    r_dir = run_dir()
    if r_dir.is_dir():
        try:
            with os.scandir(r_dir) as it:
                for entry in it:
                    if entry.is_file(follow_symlinks=False) and entry.name.endswith(".log"):
                        try:
                            cache_bytes += int(entry.stat(follow_symlinks=False).st_size)
                            cache_files += 1
                        except OSError:
                            continue
        except OSError:
            pass

    # SQLite database (main + WAL + SHM)
    db_path = state_db_path()
    db_bytes = 0
    db_files = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        b, f = _scan_path(p)
        db_bytes += b
        db_files += f

    # Themes & wallpapers
    themes_path = home / "themes"
    themes_bytes, themes_files = _scan_path(themes_path)

    # Plugins & shared plugin venv
    plug_b1, plug_f1 = _scan_path(plugins_dir())
    plug_b2, plug_f2 = _scan_path(plugin_env_dir())
    plugins_bytes = plug_b1 + plug_b2
    plugins_files = plug_f1 + plug_f2

    # Total under tobi_home() and remainder ("other": configs, credentials, locks, etc.)
    home_total_bytes, home_total_files = _scan_path(home)
    accounted_bytes = (
        orphan_bytes
        + archived_bytes
        + active_steps_bytes
        + active_other_bytes
        + cache_bytes
        + db_bytes
        + themes_bytes
        + plugins_bytes
    )
    accounted_files = (
        orphan_files
        + archived_files
        + active_steps_files
        + active_other_files
        + cache_files
        + db_files
        + themes_files
        + plugins_files
    )
    other_bytes = max(0, home_total_bytes - accounted_bytes)
    other_files = max(0, home_total_files - accounted_files)

    categories: list[dict[str, Any]] = [
        {
            "id": "orphan_sessions",
            "bytes": orphan_bytes,
            "file_count": orphan_files,
            "path": str(s_dir),
            "cleanable": True,
            "safe_auto": True,
            "action": "orphan_sessions",
        },
        {
            "id": "caches_logs",
            "bytes": cache_bytes,
            "file_count": cache_files,
            "path": str(home),
            "cleanable": True,
            "safe_auto": True,
            "action": "caches_logs",
        },
        {
            "id": "archived_sessions",
            "bytes": archived_bytes,
            "file_count": archived_files,
            "path": str(s_dir),
            "cleanable": True,
            "safe_auto": False,
            "action": "archived_sessions",
        },
        {
            "id": "active_step_archives",
            "bytes": active_steps_bytes,
            "file_count": active_steps_files,
            "path": str(s_dir),
            "cleanable": True,
            "safe_auto": False,
            "action": "active_step_archives",
        },
        {
            "id": "active_attachments",
            "bytes": active_other_bytes,
            "file_count": active_other_files,
            "path": str(s_dir),
            "cleanable": False,
            "safe_auto": False,
        },
        {
            "id": "state_db",
            "bytes": db_bytes,
            "file_count": db_files,
            "path": str(db_path),
            "cleanable": True,
            "safe_auto": True,
            "action": "vacuum_db",
        },
        {
            "id": "themes_assets",
            "bytes": themes_bytes,
            "file_count": themes_files,
            "path": str(themes_path),
            "cleanable": False,
            "safe_auto": False,
        },
        {
            "id": "plugins",
            "bytes": plugins_bytes,
            "file_count": plugins_files,
            "path": str(plugins_dir()),
            "cleanable": False,
            "safe_auto": False,
        },
        {
            "id": "other",
            "bytes": other_bytes,
            "file_count": other_files,
            "path": str(home),
            "cleanable": False,
            "safe_auto": False,
        },
    ]

    total_bytes = max(home_total_bytes, accounted_bytes)
    reclaimable_bytes = orphan_bytes + cache_bytes + archived_bytes + active_steps_bytes
    safe_reclaimable_bytes = orphan_bytes + cache_bytes

    return {
        "root_path": str(home),
        "total_bytes": total_bytes,
        "total_files": max(home_total_files, accounted_files),
        "reclaimable_bytes": reclaimable_bytes,
        "safe_reclaimable_bytes": safe_reclaimable_bytes,
        "categories": categories,
    }


def _clean_storage_sync(
    *,
    targets: list[str],
    active_dir_names: set[str],
    archived_dir_names: set[str],
    running_dir_names: set[str],
) -> tuple[int, int, list[str]]:
    home = tobi_home()
    s_dir = sessions_dir()
    active_dirs, archived_dirs, orphan_dirs = _classify_session_dirs(
        s_dir, active_dir_names, archived_dir_names
    )

    freed = 0
    deleted = 0
    errors: list[str] = []

    if "orphan_sessions" in targets:
        for p in orphan_dirs:
            b, f, err = _remove_tree_safe(p, root=home)
            freed += b
            deleted += f
            if err:
                errors.append(err)

    if "caches_logs" in targets:
        for p in (pricing_cache_path(), marketplaces_dir(), home / "cache", home / "tmp"):
            b, f, err = _remove_tree_safe(p, root=home)
            freed += b
            deleted += f
            if err:
                errors.append(err)
        r_dir = run_dir()
        if r_dir.is_dir():
            try:
                with os.scandir(r_dir) as it:
                    for entry in it:
                        if entry.is_file(follow_symlinks=False) and entry.name.endswith(".log"):
                            b, f, err = _remove_tree_safe(Path(entry.path), root=home)
                            freed += b
                            deleted += f
                            if err:
                                errors.append(err)
            except OSError as exc:
                errors.append(str(exc))

    if "archived_sessions" in targets:
        for p in archived_dirs:
            if p.name in running_dir_names:
                continue
            b, f, err = _remove_tree_safe(p, root=home)
            freed += b
            deleted += f
            if err:
                errors.append(err)

    if "active_step_archives" in targets:
        for p in active_dirs:
            if p.name in running_dir_names:
                continue
            for sub_name in ("steps", "spilled"):
                sub = p / sub_name
                if sub.exists():
                    b, f, err = _remove_tree_safe(sub, root=home)
                    freed += b
                    deleted += f
                    if err:
                        errors.append(err)

    if "vacuum_db" in targets:
        db_path = state_db_path()
        if db_path.is_file():
            before = sum(_scan_path(Path(f"{db_path}{suf}"))[0] for suf in ("", "-wal", "-shm"))
            try:
                conn = sqlite3.connect(str(db_path), timeout=5.0)
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    conn.execute("VACUUM")
                finally:
                    conn.close()
                after = sum(_scan_path(Path(f"{db_path}{suf}"))[0] for suf in ("", "-wal", "-shm"))
                if before > after:
                    freed += before - after
            except sqlite3.Error as exc:
                errors.append(f"SQLite vacuum failed: {exc}")

    return freed, deleted, errors


class StorageMethodsMixin:
    """RPC handlers for ``storage.inspect`` and ``storage.clean``."""

    def _collect_session_dir_sets(self) -> tuple[set[str], set[str], set[str]]:
        active_names: set[str] = set()
        archived_names: set[str] = set()
        running_names: set[str] = set()
        store = getattr(self, "store", None)
        if store is not None:
            try:
                for row in store.list_threads(include_archived=True):
                    tid = str(row.get("thread_id") or "")
                    if not tid:
                        continue
                    dname = safe_session_dirname(tid)
                    if row.get("archived"):
                        archived_names.add(dname)
                    else:
                        active_names.add(dname)
            except Exception:  # noqa: BLE001
                pass
        threads = getattr(self, "threads", None)
        if isinstance(threads, dict):
            for tid, st in threads.items():
                dname = safe_session_dirname(str(tid))
                active_names.add(dname)
                if getattr(st, "active_turn_id", None):
                    running_names.add(dname)
        archived_names -= active_names
        return active_names, archived_names, running_names

    async def _rpc_storage_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        del params
        active_names, archived_names, _ = self._collect_session_dir_sets()
        return await asyncio.to_thread(
            _inspect_storage_sync,
            active_dir_names=active_names,
            archived_dir_names=archived_names,
        )

    async def _rpc_storage_clean(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_targets = params.get("targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            raise invalid_params("targets must be a non-empty list of cleanup target ids")
        targets: list[str] = []
        for item in raw_targets:
            tid = str(item or "").strip()
            if tid not in _ALLOWED_CLEAN_TARGETS:
                raise invalid_params(
                    f"invalid cleanup target {tid!r}; allowed: {sorted(_ALLOWED_CLEAN_TARGETS)}"
                )
            if tid not in targets:
                targets.append(tid)

        active_names, archived_names, running_names = self._collect_session_dir_sets()
        freed, deleted, errors = await asyncio.to_thread(
            _clean_storage_sync,
            targets=targets,
            active_dir_names=active_names,
            archived_dir_names=archived_names,
            running_dir_names=running_names,
        )
        snapshot = await asyncio.to_thread(
            _inspect_storage_sync,
            active_dir_names=active_names,
            archived_dir_names=archived_names,
        )
        return {
            "ok": len(errors) == 0,
            "targets": targets,
            "freed_bytes": freed,
            "deleted_files": deleted,
            "errors": errors,
            "snapshot": snapshot,
        }
