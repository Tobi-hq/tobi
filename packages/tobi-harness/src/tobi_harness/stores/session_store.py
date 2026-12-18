"""SQLite ``SessionStore`` (WAL) persisting Threads, Turns, events, and approvals."""

from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

from tobi_core.seams import SessionStore as SessionStoreProto

from ..paths import state_db_path
from .session_automations import AutomationStoreMixin
from .session_schema import (
    SCHEMA,
    _iso_now,
    _normalize_extra_roots,
    _normalize_folder_key,
    _normalize_project_folders,
    _row_to_approval,
    _row_to_project,
    _row_to_subagent_run,
    _row_to_swarm_message,
    _row_to_thread,
)

_KERNEL32: Any = None


def _get_kernel32() -> Any:
    """Return a cached kernel32 handle with Win64-safe HANDLE argtypes/restype."""
    global _KERNEL32
    if _KERNEL32 is not None:
        return _KERNEL32
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    _KERNEL32 = k32
    return k32


def _is_pid_alive(pid: int) -> bool:
    """Return True if an OS process with ``pid`` is currently running."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            k32 = _get_kernel32()
        except Exception:  # noqa: BLE001
            return False
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERROR_ACCESS_DENIED = 5
        STILL_ACTIVE = 259
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.get_last_error()
            return err == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return False
    return True


class SessionStore(AutomationStoreMixin, SessionStoreProto):
    """Thread-safe SQLite WAL store for threads, turns, events, approvals, and automations."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = str(db_path or state_db_path())
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._head_seq_cache: dict[str, int] = {}
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # WAL + busy_timeout prevent SQLITE_BUSY across concurrent RPC/UI readers.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA temp_store=MEMORY")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(SCHEMA)
        # Idempotent online migrations for databases created by earlier versions.
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(threads)").fetchall()}
        if "provider" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN provider TEXT")
        if "automation_id" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN automation_id TEXT")
        if "run_id" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN run_id TEXT")
        if "project_id" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN project_id TEXT")
        if "additional_roots" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN additional_roots TEXT")
        if "reasoning_effort" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN reasoning_effort TEXT")
        if "plan_mode" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN plan_mode INTEGER DEFAULT 0")
        if "goal_mode" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN goal_mode INTEGER DEFAULT 0")
        if "llm_auto_approve" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN llm_auto_approve INTEGER DEFAULT 0")
        if "sandbox_backend" not in cols:
            self._conn.execute(
                "ALTER TABLE threads ADD COLUMN sandbox_backend TEXT DEFAULT 'local-os'"
            )
        if "sandbox_config" not in cols:
            self._conn.execute("ALTER TABLE threads ADD COLUMN sandbox_config TEXT")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_threads_project ON threads(project_id)")
        trust_cols = {
            r[1] for r in self._conn.execute("PRAGMA table_info(automation_trust)").fetchall()
        }
        if "enabled" not in trust_cols:
            self._conn.execute(
                "ALTER TABLE automation_trust ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1"
            )
        ap_cols = {
            r[1] for r in self._conn.execute("PRAGMA table_info(pending_approvals)").fetchall()
        }
        if "suggested_prefix" not in ap_cols:
            self._conn.execute("ALTER TABLE pending_approvals ADD COLUMN suggested_prefix TEXT")
        for col_name in ("llm_verdict", "llm_summary", "llm_risk_reason", "llm_model"):
            if col_name not in ap_cols:
                self._conn.execute(f"ALTER TABLE pending_approvals ADD COLUMN {col_name} TEXT")
        turn_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(turns)").fetchall()}
        if "owner_pid" not in turn_cols:
            self._conn.execute("ALTER TABLE turns ADD COLUMN owner_pid INTEGER")
        sub_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(subagent_runs)").fetchall()}
        if "owner_pid" not in sub_cols:
            self._conn.execute("ALTER TABLE subagent_runs ADD COLUMN owner_pid INTEGER")
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._head_seq_cache.clear()
            self._conn.close()

    # -- projects ----------------------------------------------------------
    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM projects ORDER BY updated_at DESC, created_at DESC"
            ).fetchall()
        return [_row_to_project(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM projects WHERE project_id=?", (project_id,)
            ).fetchone()
        return _row_to_project(row) if row else None

    def find_project_by_folder(self, path: str) -> dict[str, Any] | None:
        target = _normalize_folder_key(path)
        if not target:
            return None
        for proj in self.list_projects():
            for f in proj.get("folders") or []:
                if _normalize_folder_key(str(f.get("path") or "")) == target:
                    return proj
        return None

    def create_project(
        self,
        project_id: str,
        name: str,
        folders: list[Any],
        *,
        adopt_workspace_roots: list[str] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        norm_folders = _normalize_project_folders(folders)
        clean_name = (name or "").strip()
        if not clean_name and norm_folders:
            clean_name = Path(norm_folders[0]["path"]).name or norm_folders[0]["path"]
        clean_name = clean_name or "Project"
        with self._lock:
            self._conn.execute(
                """INSERT INTO projects (project_id, name, folders_json, created_at, updated_at)
                   VALUES (?,?,?,?,?)""",
                (project_id, clean_name, json.dumps(norm_folders, ensure_ascii=False), now, now),
            )
            self._conn.commit()
        if adopt_workspace_roots:
            self.adopt_threads_for_project(project_id, adopt_workspace_roots)
        elif norm_folders:
            self.adopt_threads_for_project(project_id, [f["path"] for f in norm_folders])
        return self.get_project(project_id)  # type: ignore[return-value]

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        folders: list[Any] | None = None,
        primary_path: str | None = None,
        adopt_workspace_roots: list[str] | None = None,
    ) -> dict[str, Any] | None:
        cur = self.get_project(project_id)
        if cur is None:
            return None
        next_name = cur["name"] if name is None else ((name or "").strip() or cur["name"])
        raw_folders = cur["folders"] if folders is None else folders
        norm_folders = _normalize_project_folders(raw_folders)
        if primary_path:
            target_key = _normalize_folder_key(primary_path)
            if any(_normalize_folder_key(f["path"]) == target_key for f in norm_folders):
                for f in norm_folders:
                    f["is_primary"] = _normalize_folder_key(f["path"]) == target_key
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE projects SET name=?, folders_json=?, updated_at=? WHERE project_id=?",
                (next_name, json.dumps(norm_folders, ensure_ascii=False), now, project_id),
            )
            self._conn.commit()
        to_adopt = list(adopt_workspace_roots or [])
        for f in norm_folders:
            if f["path"] not in to_adopt:
                to_adopt.append(f["path"])
        if to_adopt:
            self.adopt_threads_for_project(project_id, to_adopt)
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        with self._lock:
            self._conn.execute(
                "UPDATE threads SET project_id=NULL WHERE project_id=?", (project_id,)
            )
            cur = self._conn.execute("DELETE FROM projects WHERE project_id=?", (project_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def adopt_threads_for_project(self, project_id: str, workspace_roots: list[str]) -> int:
        targets = {_normalize_folder_key(p) for p in workspace_roots if p and p.strip()}
        if not targets:
            return 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT thread_id, workspace_root FROM threads WHERE project_id IS NULL"
            ).fetchall()
            matched = [
                r["thread_id"]
                for r in rows
                if _normalize_folder_key(str(r["workspace_root"] or "")) in targets
            ]
            if not matched:
                return 0
            placeholders = ",".join("?" for _ in matched)
            cur = self._conn.execute(
                f"UPDATE threads SET project_id=? WHERE thread_id IN ({placeholders})",
                [project_id, *matched],
            )
            self._conn.commit()
            return cur.rowcount

    # -- threads -----------------------------------------------------------
    def create_thread(self, thread: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        extra_roots = _normalize_extra_roots(thread.get("additional_roots"))
        sb_backend = str(thread.get("sandbox_backend") or "local-os").strip() or "local-os"
        raw_sb_cfg = thread.get("sandbox_config")
        sb_cfg_json = (
            json.dumps(raw_sb_cfg, ensure_ascii=False)
            if isinstance(raw_sb_cfg, dict) and raw_sb_cfg
            else None
        )
        with self._lock:
            self._conn.execute(
                """INSERT INTO threads (thread_id, workspace_root, title, provider, model,
                    provider_protocol, profile, billing_mode, sandbox_backend, sandbox_config,
                    sandbox_policy, approval_policy, frozen_toolset_digest, static_prefix,
                    horizon_step, head_seq, parent_thread_id, active_turn_id,
                    automation_id, run_id, project_id, additional_roots,
                    reasoning_effort, plan_mode, goal_mode, llm_auto_approve, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    thread["thread_id"],
                    thread["workspace_root"],
                    thread.get("title"),
                    thread.get("provider"),
                    thread.get("model"),
                    thread.get("provider_protocol"),
                    thread.get("profile"),
                    thread.get("billing_mode"),
                    sb_backend,
                    sb_cfg_json,
                    thread.get("sandbox_policy"),
                    thread.get("approval_policy"),
                    thread.get("frozen_toolset_digest"),
                    thread.get("static_prefix"),
                    thread.get("horizon_step", 0),
                    thread.get("head_seq", 0),
                    thread.get("parent_thread_id"),
                    None,
                    thread.get("automation_id"),
                    thread.get("run_id"),
                    thread.get("project_id"),
                    json.dumps(extra_roots, ensure_ascii=False),
                    thread.get("reasoning_effort"),
                    int(bool(thread.get("plan_mode", False))),
                    int(bool(thread.get("goal_mode", False))),
                    int(bool(thread.get("llm_auto_approve", False))),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            self._head_seq_cache[thread["thread_id"]] = int(thread.get("head_seq", 0))
        return self.get_thread(thread["thread_id"])  # type: ignore[return-value]

    def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM threads WHERE thread_id=?", (thread_id,)
            ).fetchone()
        return _row_to_thread(row) if row else None

    def update_thread(self, thread_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "additional_roots" in fields and not isinstance(fields["additional_roots"], str):
            fields["additional_roots"] = json.dumps(
                _normalize_extra_roots(fields["additional_roots"]), ensure_ascii=False
            )
        if "sandbox_config" in fields and not isinstance(fields["sandbox_config"], str):
            raw_sc = fields["sandbox_config"]
            fields["sandbox_config"] = (
                json.dumps(raw_sc, ensure_ascii=False)
                if isinstance(raw_sc, dict) and raw_sc
                else None
            )
        if "plan_mode" in fields:
            fields["plan_mode"] = int(bool(fields["plan_mode"]))
        if "goal_mode" in fields:
            fields["goal_mode"] = int(bool(fields["goal_mode"]))
        if "llm_auto_approve" in fields:
            fields["llm_auto_approve"] = int(bool(fields["llm_auto_approve"]))
        fields.setdefault("updated_at", time.time())
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [thread_id]
        with self._lock:
            self._conn.execute(f"UPDATE threads SET {cols} WHERE thread_id=?", vals)
            self._conn.commit()
            if "head_seq" in fields:
                self._head_seq_cache[thread_id] = int(fields["head_seq"])

    def delete_thread(self, thread_id: str) -> bool:
        """Permanently delete a thread and all its associated SQLite records."""
        with self._lock:
            self._conn.execute("DELETE FROM events WHERE thread_id=?", (thread_id,))
            self._conn.execute("DELETE FROM pending_approvals WHERE thread_id=?", (thread_id,))
            self._conn.execute("DELETE FROM turns WHERE thread_id=?", (thread_id,))
            self._conn.execute(
                "DELETE FROM subagent_runs WHERE parent_thread_id=? OR child_thread_id=?",
                (thread_id, thread_id),
            )
            self._conn.execute(
                "DELETE FROM swarm_messages WHERE thread_id=? OR sender_thread_id=?",
                (thread_id, thread_id),
            )
            cur = self._conn.execute("DELETE FROM threads WHERE thread_id=?", (thread_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_threads(
        self,
        workspace_root: str | None = None,
        limit: int = 50,
        offset: int = 0,
        *,
        include_subagents: bool = False,
    ) -> list[dict[str, Any]]:
        subq = (
            "(SELECT tu.prompt FROM turns tu "
            "WHERE tu.thread_id = t.thread_id AND TRIM(COALESCE(tu.prompt, '')) != '' "
            "ORDER BY tu.created_at ASC, tu.rowid ASC LIMIT 1) AS _first_prompt"
        )
        filters: list[str] = []
        args: list[Any] = []
        if workspace_root:
            filters.append("t.workspace_root=?")
            args.append(workspace_root)
        if not include_subagents:
            filters.append("t.thread_id NOT LIKE '%:%' AND t.thread_id NOT LIKE '%__sub_%'")
        where_sql = f"WHERE {' AND '.join(filters)} " if filters else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT t.*, {subq} FROM threads t {where_sql}"
                "ORDER BY t.updated_at DESC LIMIT ? OFFSET ?",
                (*args, limit, offset),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = _row_to_thread(r)
            first_prompt = d.pop("_first_prompt", None)
            if not d.get("title") and isinstance(first_prompt, str) and first_prompt.strip():
                clean = " ".join(first_prompt.strip().split())
                d["title"] = clean[:57] + "…" if len(clean) > 60 else clean
            out.append(d)
        return out

    # -- turns -------------------------------------------------------------
    def create_turn(self, turn: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        status = str(turn.get("status", "running"))
        owner_pid = (
            turn.get("owner_pid")
            if "owner_pid" in turn
            else (os.getpid() if status in ("running", "in_progress") else None)
        )
        with self._lock:
            self._conn.execute(
                """INSERT INTO turns (turn_id, thread_id, status, checkpoint_ref, prompt,
                    seq_start, seq_end, owner_pid, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    turn["turn_id"],
                    turn["thread_id"],
                    status,
                    turn.get("checkpoint_ref"),
                    turn.get("prompt"),
                    turn.get("seq_start", 0),
                    turn.get("seq_end", 0),
                    owner_pid,
                    now,
                    now,
                ),
            )
            if status in ("running", "in_progress"):
                self._conn.execute(
                    "UPDATE threads SET active_turn_id=?, updated_at=? WHERE thread_id=?",
                    (turn["turn_id"], now, turn["thread_id"]),
                )
            self._conn.commit()
        return self.get_turn(turn["turn_id"])  # type: ignore[return-value]

    def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM turns WHERE turn_id=?", (turn_id,)).fetchone()
        return dict(row) if row else None

    def update_turn(self, turn_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [turn_id]
        with self._lock:
            self._conn.execute(f"UPDATE turns SET {cols} WHERE turn_id=?", vals)
            self._conn.commit()

    def finish_turn(self, turn_id: str, status: str, seq_end: int | None = None) -> None:
        thread_id = None
        with self._lock:
            row = self._conn.execute(
                "SELECT thread_id FROM turns WHERE turn_id=?", (turn_id,)
            ).fetchone()
            if row:
                thread_id = row["thread_id"]
            upd: dict[str, Any] = {"status": status}
            if seq_end is not None:
                upd["seq_end"] = seq_end
            self.update_turn(turn_id, **upd)
            if thread_id:
                self._conn.execute(
                    "UPDATE threads SET active_turn_id=NULL, updated_at=? WHERE thread_id=? AND active_turn_id=?",
                    (time.time(), thread_id, turn_id),
                )
                self._conn.commit()

    def list_turns(
        self, thread_id: str, *, include_rolled_back: bool = False
    ) -> list[dict[str, Any]]:
        with self._lock:
            if include_rolled_back:
                rows = self._conn.execute(
                    "SELECT * FROM turns WHERE thread_id=? ORDER BY created_at ASC, rowid ASC",
                    (thread_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM turns WHERE thread_id=? AND status != 'rolled_back' "
                    "ORDER BY created_at ASC, rowid ASC",
                    (thread_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def mark_turns_rolled_back(self, thread_id: str, target_turn_id: str) -> list[str]:
        """Mark ``target_turn_id`` and all subsequent turns on ``thread_id`` as ``rolled_back``."""
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_id FROM turns WHERE thread_id=? AND status != 'rolled_back' "
                "ORDER BY created_at ASC, rowid ASC",
                (thread_id,),
            ).fetchall()
            ids = [str(r["turn_id"]) for r in rows]
            if target_turn_id not in ids:
                return []
            pos = ids.index(target_turn_id)
            to_mark = ids[pos:]
            placeholders = ",".join("?" for _ in to_mark)
            self._conn.execute(
                f"UPDATE turns SET status='rolled_back', updated_at=? "
                f"WHERE thread_id=? AND turn_id IN ({placeholders})",
                [now, thread_id, *to_mark],
            )
            self._conn.commit()
            return to_mark

    # -- seq / events ------------------------------------------------------
    def next_seq(self, thread_id: str) -> int:
        """Preview the next seq_id without consuming it (gapless allocation)."""
        with self._lock:
            cached = self._head_seq_cache.get(thread_id)
            if cached is not None:
                return cached + 1
            row = self._conn.execute(
                "SELECT head_seq FROM threads WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if row is None:
                raise KeyError(thread_id)
            cur = int(row["head_seq"])
            self._head_seq_cache[thread_id] = cur
            return cur + 1

    def _refresh_head_seq_locked(self, thread_id: str) -> int:
        row = self._conn.execute(
            "SELECT head_seq FROM threads WHERE thread_id=?", (thread_id,)
        ).fetchone()
        if row is None:
            raise KeyError(thread_id)
        max_row = self._conn.execute(
            "SELECT COALESCE(MAX(seq_id), 0) AS max_seq FROM events WHERE thread_id=?",
            (thread_id,),
        ).fetchone()
        cur = max(int(row["head_seq"]), int(max_row["max_seq"]) if max_row else 0)
        self._head_seq_cache[thread_id] = cur
        return cur

    def append_event(
        self, thread_id: str, event: str, payload: dict[str, Any], ts: float | None = None
    ) -> int:
        """Atomically allocate the next seq_id and persist the event."""
        ts = time.time() if ts is None else ts
        payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            cur_seq = self._head_seq_cache.get(thread_id)
            if cur_seq is None:
                cur_seq = self._refresh_head_seq_locked(thread_id)
            for attempt in range(5):
                seq = cur_seq + 1
                try:
                    self._conn.execute(
                        "INSERT INTO events (thread_id, seq_id, event, payload, ts) VALUES (?,?,?,?,?)",
                        (thread_id, seq, event, payload_json, ts),
                    )
                    self._conn.execute(
                        "UPDATE threads SET head_seq=?, updated_at=? WHERE thread_id=?",
                        (seq, ts, thread_id),
                    )
                    self._conn.commit()
                    self._head_seq_cache[thread_id] = seq
                    return seq
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    if attempt >= 4:
                        raise
                    cur_seq = self._refresh_head_seq_locked(thread_id)
        raise RuntimeError("unreachable")

    def append_events_batch(
        self,
        thread_id: str,
        items: list[tuple[str, dict[str, Any], float | None]],
    ) -> list[int]:
        """Atomically persist multiple events for ``thread_id`` in one transaction."""
        if not items:
            return []
        now = time.time()
        with self._lock:
            cur_seq = self._head_seq_cache.get(thread_id)
            if cur_seq is None:
                cur_seq = self._refresh_head_seq_locked(thread_id)
            for attempt in range(5):
                seq_cursor = cur_seq
                seqs: list[int] = []
                rows: list[tuple[str, int, str, str, float]] = []
                last_ts = now
                for event, payload, item_ts in items:
                    seq_cursor += 1
                    ets = now if item_ts is None else item_ts
                    last_ts = ets
                    seqs.append(seq_cursor)
                    rows.append(
                        (
                            thread_id,
                            seq_cursor,
                            event,
                            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                            ets,
                        )
                    )
                try:
                    self._conn.executemany(
                        "INSERT INTO events (thread_id, seq_id, event, payload, ts) VALUES (?,?,?,?,?)",
                        rows,
                    )
                    self._conn.execute(
                        "UPDATE threads SET head_seq=?, updated_at=? WHERE thread_id=?",
                        (seq_cursor, last_ts, thread_id),
                    )
                    self._conn.commit()
                    self._head_seq_cache[thread_id] = seq_cursor
                    return seqs
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    if attempt >= 4:
                        raise
                    cur_seq = self._refresh_head_seq_locked(thread_id)
        raise RuntimeError("unreachable")

    def events_since(self, thread_id: str, since_seq: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq_id, event, payload, ts FROM events "
                "WHERE thread_id=? AND seq_id>? ORDER BY seq_id ASC",
                (thread_id, since_seq),
            ).fetchall()
        loads = json.loads
        out = []
        for r in rows:
            try:
                payload = loads(r["payload"])
            except ValueError:
                payload = {}
            out.append(
                {
                    "thread_id": thread_id,
                    "seq_id": int(r["seq_id"]),
                    "event": r["event"],
                    "payload": payload,
                    "timestamp": r["ts"],
                }
            )
        return out

    def head_seq(self, thread_id: str) -> int:
        with self._lock:
            cached = self._head_seq_cache.get(thread_id)
            if cached is not None:
                return cached
            row = self._conn.execute(
                "SELECT head_seq FROM threads WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if row is None:
                return 0
            val = int(row["head_seq"])
            self._head_seq_cache[thread_id] = val
            return val

    # -- pending approvals (first-writer-wins CAS) -------------------------
    def create_approval(self, approval: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._conn.execute(
                """INSERT INTO pending_approvals (approval_id, thread_id, turn_id, step,
                    tool_name, reason, command_preview, suggested_prefix, affected_paths,
                    llm_verdict, llm_summary, llm_risk_reason, llm_model, status,
                    decision, created_at, resolved_at, resolved_by_client_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    approval["approval_id"],
                    approval["thread_id"],
                    approval.get("turn_id"),
                    approval.get("step", 0),
                    approval.get("tool_name"),
                    approval.get("reason"),
                    approval.get("command_preview"),
                    approval.get("suggested_prefix"),
                    json.dumps(approval.get("affected_paths", [])),
                    approval.get("llm_verdict"),
                    approval.get("llm_summary"),
                    approval.get("llm_risk_reason"),
                    approval.get("llm_model"),
                    "pending",
                    None,
                    approval.get("created_at", _iso_now()),
                    None,
                    None,
                ),
            )
            self._conn.commit()
        return self.get_approval(approval["approval_id"])  # type: ignore[return-value]

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pending_approvals WHERE approval_id=?", (approval_id,)
            ).fetchone()
        return _row_to_approval(row) if row else None

    def list_pending_approvals(
        self, thread_id: str, *, include_resolved: bool = False
    ) -> list[dict[str, Any]]:
        with self._lock:
            if include_resolved:
                rows = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE thread_id=? ORDER BY created_at ASC",
                    (thread_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE thread_id=? AND status='pending' "
                    "ORDER BY created_at ASC",
                    (thread_id,),
                ).fetchall()
        return [_row_to_approval(r) for r in rows]

    def resolve_approval(
        self, approval_id: str, decision: str, client_id: str | None = None
    ) -> dict[str, Any]:
        """Atomic CAS: only the first resolver wins. Idempotent for racers."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_approvals SET status='resolved', decision=?, resolved_at=?, "
                "resolved_by_client_id=? WHERE approval_id=? AND status='pending'",
                (decision, _iso_now(), client_id, approval_id),
            )
            won = cur.rowcount == 1
            self._conn.commit()
            row = self._conn.execute(
                "SELECT decision, status FROM pending_approvals WHERE approval_id=?",
                (approval_id,),
            ).fetchone()
        if row is None:
            raise KeyError(approval_id)
        if won:
            return {"accepted": True, "already_resolved": False, "decision": decision}
        return {
            "accepted": False,
            "already_resolved": True,
            "decision": row["decision"],
        }

    def cancel_pending_approvals_for_turn(
        self, thread_id: str, turn_id: str | None = None, *, client_id: str = "server_cancel"
    ) -> int:
        """Resolve any pending approvals belonging to ``turn_id`` (or all in thread)."""
        now_iso = _iso_now()
        with self._lock:
            if turn_id is not None:
                cur = self._conn.execute(
                    "UPDATE pending_approvals SET status='resolved', decision='cancelled', "
                    "resolved_at=?, resolved_by_client_id=? "
                    "WHERE thread_id=? AND status='pending' AND (turn_id=? OR turn_id IS NULL)",
                    (now_iso, client_id, thread_id, turn_id),
                )
            else:
                cur = self._conn.execute(
                    "UPDATE pending_approvals SET status='resolved', decision='cancelled', "
                    "resolved_at=?, resolved_by_client_id=? "
                    "WHERE thread_id=? AND status='pending'",
                    (now_iso, client_id, thread_id),
                )
            self._conn.commit()
            return int(cur.rowcount)

    def reconcile_orphaned_runs(
        self,
        *,
        active_turn_ids: set[str] | None = None,
        active_subagent_ids: set[str] | None = None,
        reason: str = "server_restarted",
    ) -> list[dict[str, Any]]:
        """Finalize turns and subagent runs whose owning server process is no longer alive.

        Persists a terminal ``turn.cancelled`` event (with ``reason``) when the parent
        thread still exists so SSE/RPC clients and thread replay immediately reflect the
        interrupted state rather than spinning forever after a backend restart or crash.
        """
        active_turns = active_turn_ids or set()
        active_subs = active_subagent_ids or set()
        my_pid = os.getpid()
        now = time.time()

        def _is_orphaned(owner_pid: Any) -> bool:
            if owner_pid is None:
                return True
            try:
                pid_val = int(owner_pid)
            except (TypeError, ValueError):
                return True
            if pid_val == my_pid:
                return True
            return not _is_pid_alive(pid_val)

        reconciled: list[dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_id, thread_id, owner_pid FROM turns WHERE status IN ('running', 'in_progress')"
            ).fetchall()
            orphaned_turns = [
                (str(r["turn_id"]), str(r["thread_id"]))
                for r in rows
                if str(r["turn_id"]) not in active_turns and _is_orphaned(r["owner_pid"])
            ]
            for turn_id, thread_id in orphaned_turns:
                thread_exists = (
                    self._conn.execute(
                        "SELECT 1 FROM threads WHERE thread_id=?", (thread_id,)
                    ).fetchone()
                    is not None
                )
                seq_end = 0
                if thread_exists:
                    seq_end = self.append_event(
                        thread_id,
                        "turn.cancelled",
                        {"turn_id": turn_id, "thread_id": thread_id, "reason": reason},
                        ts=now,
                    )
                self._conn.execute(
                    "UPDATE turns SET status='cancelled', seq_end=?, updated_at=? WHERE turn_id=?",
                    (seq_end, now, turn_id),
                )
                self._conn.execute(
                    "UPDATE threads SET active_turn_id=NULL, updated_at=? WHERE thread_id=? AND active_turn_id=?",
                    (now, thread_id, turn_id),
                )
                self.cancel_pending_approvals_for_turn(
                    thread_id, turn_id, client_id="server_reconcile"
                )
                reconciled.append({"thread_id": thread_id, "turn_id": turn_id})

            dangling_rows = self._conn.execute(
                """
                SELECT t.thread_id, t.active_turn_id
                FROM threads t
                LEFT JOIN turns tr ON t.active_turn_id = tr.turn_id
                WHERE t.active_turn_id IS NOT NULL
                  AND (tr.turn_id IS NULL OR tr.status NOT IN ('running', 'in_progress'))
                """
            ).fetchall()
            for dr in dangling_rows:
                self._conn.execute(
                    "UPDATE threads SET active_turn_id=NULL, updated_at=? WHERE thread_id=?",
                    (now, dr["thread_id"]),
                )

            sub_rows = self._conn.execute(
                "SELECT run_id, owner_pid FROM subagent_runs WHERE status='running'"
            ).fetchall()
            for sr in sub_rows:
                run_id = str(sr["run_id"])
                if run_id in active_subs or not _is_orphaned(sr["owner_pid"]):
                    continue
                self._conn.execute(
                    "UPDATE subagent_runs SET status='cancelled', error=?, ended_at=?, updated_at=? "
                    "WHERE run_id=?",
                    ("Interrupted because the backend server restarted.", now, now, run_id),
                )
            self._conn.commit()
        return reconciled

    # -- subagent runs & swarm message board -------------------------------
    def upsert_subagent_run(self, run: dict[str, Any]) -> None:
        """Persist or update a subagent run record idempotently."""
        now = time.time()
        parent_tid = str(run.get("parent_thread_id") or run.get("thread_id") or "")
        child_tid = str(run.get("child_thread_id") or "")
        name = str(run.get("name") or run.get("role") or run.get("profile") or "subagent")
        role = str(run.get("role") or name)
        profile = str(run.get("profile") or "explore")
        goal = str(run.get("goal") or "")
        status = str(run.get("status") or "running")
        workspace_mode = str(run.get("workspace_mode") or "inherit")
        worktree_path = run.get("worktree_path")
        result_text = str(run.get("result_text") or "")
        error = run.get("error")
        tool_calls_count = int(run.get("tool_calls_count") or 0)
        turns_count = int(run.get("turns_count") or 1)
        allowed_tools_json = json.dumps(list(run.get("allowed_tools") or []), ensure_ascii=False)
        model = run.get("model")
        owner_pid = (
            run.get("owner_pid")
            if "owner_pid" in run
            else (os.getpid() if status == "running" else None)
        )
        started_at = float(run.get("started_at") or now)
        ended_at = run.get("ended_at")
        with self._lock:
            self._conn.execute(
                """INSERT INTO subagent_runs (
                    run_id, parent_thread_id, child_thread_id, name, role, profile, goal,
                    status, workspace_mode, worktree_path, result_text, error,
                    tool_calls_count, turns_count, allowed_tools_json, model, owner_pid,
                    started_at, ended_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET
                    name=excluded.name,
                    role=excluded.role,
                    status=excluded.status,
                    workspace_mode=excluded.workspace_mode,
                    worktree_path=excluded.worktree_path,
                    result_text=excluded.result_text,
                    error=excluded.error,
                    tool_calls_count=excluded.tool_calls_count,
                    turns_count=excluded.turns_count,
                    allowed_tools_json=excluded.allowed_tools_json,
                    model=excluded.model,
                    owner_pid=excluded.owner_pid,
                    ended_at=excluded.ended_at,
                    updated_at=excluded.updated_at""",
                (
                    run["run_id"],
                    parent_tid,
                    child_tid,
                    name,
                    role,
                    profile,
                    goal,
                    status,
                    workspace_mode,
                    worktree_path,
                    result_text,
                    error,
                    tool_calls_count,
                    turns_count,
                    allowed_tools_json,
                    model,
                    owner_pid,
                    started_at,
                    ended_at,
                    now,
                ),
            )
            self._conn.commit()

    def get_subagent_run(self, run_id: str) -> dict[str, Any] | None:
        """Fetch a persisted subagent run by ``run_id``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM subagent_runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return _row_to_subagent_run(row) if row else None

    def get_subagent_run_by_child_thread(self, child_thread_id: str) -> dict[str, Any] | None:
        """Fetch a persisted subagent run matching ``child_thread_id``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM subagent_runs WHERE child_thread_id=? "
                "ORDER BY started_at DESC LIMIT 1",
                (child_thread_id,),
            ).fetchone()
        return _row_to_subagent_run(row) if row else None

    def list_subagent_runs(
        self, parent_thread_id: str | None = None, *, include_finished: bool = True
    ) -> list[dict[str, Any]]:
        """List persisted subagent runs, optionally filtered by parent thread and status."""
        clauses: list[str] = []
        args: list[Any] = []
        if parent_thread_id:
            clauses.append("parent_thread_id=?")
            args.append(parent_thread_id)
        if not include_finished:
            clauses.append("status='running'")
        where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM subagent_runs {where_sql}ORDER BY started_at DESC",
                args,
            ).fetchall()
        return [_row_to_subagent_run(r) for r in rows]

    def append_swarm_message(
        self,
        thread_id: str,
        sender: str,
        text: str,
        *,
        sender_thread_id: str | None = None,
        mentions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Append a monotonic message to the parent thread's Swarm Message Board."""
        now = time.time()
        mentions_json = json.dumps(list(mentions or []), ensure_ascii=False)
        with self._lock:
            for attempt in range(5):
                row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM swarm_messages WHERE thread_id=?",
                    (thread_id,),
                ).fetchone()
                seq = int(row["next_seq"]) if row else 1
                try:
                    self._conn.execute(
                        """INSERT INTO swarm_messages (
                            thread_id, seq, sender, sender_thread_id, text, mentions_json, created_at
                        ) VALUES (?,?,?,?,?,?,?)""",
                        (thread_id, seq, sender, sender_thread_id, text, mentions_json, now),
                    )
                    self._conn.commit()
                    break
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    if attempt >= 4:
                        raise
            saved = self._conn.execute(
                "SELECT * FROM swarm_messages WHERE thread_id=? AND seq=?",
                (thread_id, seq),
            ).fetchone()
        return _row_to_swarm_message(saved)  # type: ignore[arg-type]

    def list_swarm_messages(
        self, thread_id: str, *, since_seq: int = 0, limit: int = 200
    ) -> list[dict[str, Any]]:
        """List Swarm Message Board posts for ``thread_id`` after ``since_seq``."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM swarm_messages WHERE thread_id=? AND seq>? ORDER BY seq ASC LIMIT ?",
                (thread_id, max(0, int(since_seq)), max(1, int(limit))),
            ).fetchall()
        return [_row_to_swarm_message(r) for r in rows]

    def swarm_head_seq(self, thread_id: str) -> int:
        """Return the highest Swarm Board sequence number for ``thread_id``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS head FROM swarm_messages WHERE thread_id=?",
                (thread_id,),
            ).fetchone()
        return int(row["head"]) if row else 0


__all__ = ["SCHEMA", "SessionStore"]
