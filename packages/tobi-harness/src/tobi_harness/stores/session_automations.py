"""Automation definition, trust-pinning, and run queries for SessionStore."""

from __future__ import annotations

import json
from typing import Any

from .session_schema import _iso_now, _row_to_automation, _row_to_run, _row_to_trust


class AutomationStoreMixin:
    """SQLite persistence mixin for automations, SHA-256 trust pinning, and run records."""

    def save_automation(self, record: dict[str, Any]) -> dict[str, Any]:
        now = _iso_now()
        if "definition" in record and record["definition"] is not None:
            defn_obj = record["definition"]
            defn_raw = (
                defn_obj if isinstance(defn_obj, str) else json.dumps(defn_obj, ensure_ascii=False)
            )
        else:
            defn_raw = record.get("definition_json")
            if defn_raw is None:
                defn_raw = "{}"
            elif not isinstance(defn_raw, str):
                defn_raw = json.dumps(defn_raw, ensure_ascii=False)
        with self._lock:
            existing = self._conn.execute(
                "SELECT created_at FROM automations WHERE id=?", (record["id"],)
            ).fetchone()
            created_at = existing["created_at"] if existing else record.get("created_at") or now
            self._conn.execute(
                """INSERT INTO automations (
                    id, workspace_root, source, name, definition_json, enabled,
                    next_run_at, last_run_at, daily_cost_usd, daily_cost_date,
                    created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_root=excluded.workspace_root,
                    source=excluded.source,
                    name=excluded.name,
                    definition_json=excluded.definition_json,
                    enabled=excluded.enabled,
                    next_run_at=excluded.next_run_at,
                    last_run_at=excluded.last_run_at,
                    daily_cost_usd=excluded.daily_cost_usd,
                    daily_cost_date=excluded.daily_cost_date,
                    updated_at=excluded.updated_at""",
                (
                    record["id"],
                    record.get("workspace_root", ""),
                    record.get("source", "user"),
                    record.get("name", record["id"]),
                    defn_raw,
                    1 if record.get("enabled", True) else 0,
                    record.get("next_run_at"),
                    record.get("last_run_at"),
                    float(record.get("daily_cost_usd") or 0.0),
                    record.get("daily_cost_date"),
                    created_at,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_automation(record["id"])  # type: ignore[return-value]

    def get_automation(self, automation_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM automations WHERE id=?", (automation_id,)
            ).fetchone()
        return _row_to_automation(row) if row else None

    def list_automations(
        self,
        workspace_root: str | None = None,
        *,
        source: str | None = None,
        enabled: bool | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if workspace_root is not None:
            clauses.append("workspace_root=?")
            args.append(workspace_root)
        if source is not None:
            clauses.append("source=?")
            args.append(source)
        if enabled is not None:
            clauses.append("enabled=?")
            args.append(1 if enabled else 0)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM automations {where} ORDER BY created_at DESC", args
            ).fetchall()
        return [_row_to_automation(r) for r in rows]

    def delete_automation(self, automation_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM automations WHERE id=?", (automation_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # -- automation_trust --------------------------------------------------
    def upsert_automation_trust(self, trust: dict[str, Any]) -> dict[str, Any]:
        prev_raw = trust.get("previous_definition_json")
        if prev_raw is not None and not isinstance(prev_raw, str):
            prev_raw = json.dumps(prev_raw, ensure_ascii=False)
        trusted_at = trust.get("trusted_at") or _iso_now()
        with self._lock:
            self._conn.execute(
                """INSERT INTO automation_trust (
                    workspace_root, rel_path, automation_id, trusted_sha256,
                    previous_definition_json, granted_policy, enabled, trusted_at
                ) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(workspace_root, rel_path) DO UPDATE SET
                    automation_id=excluded.automation_id,
                    trusted_sha256=excluded.trusted_sha256,
                    previous_definition_json=excluded.previous_definition_json,
                    granted_policy=excluded.granted_policy,
                    enabled=excluded.enabled,
                    trusted_at=excluded.trusted_at""",
                (
                    trust["workspace_root"],
                    trust["rel_path"],
                    trust["automation_id"],
                    trust["trusted_sha256"],
                    prev_raw,
                    trust["granted_policy"],
                    1 if trust.get("enabled", True) else 0,
                    trusted_at,
                ),
            )
            self._conn.commit()
        return self.get_automation_trust(  # type: ignore[return-value]
            trust["workspace_root"], rel_path=trust["rel_path"]
        )

    def get_automation_trust(
        self,
        workspace_root: str,
        *,
        rel_path: str | None = None,
        automation_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            if rel_path is not None:
                row = self._conn.execute(
                    "SELECT * FROM automation_trust WHERE workspace_root=? AND rel_path=?",
                    (workspace_root, rel_path),
                ).fetchone()
            elif automation_id is not None:
                row = self._conn.execute(
                    "SELECT * FROM automation_trust WHERE workspace_root=? AND automation_id=?",
                    (workspace_root, automation_id),
                ).fetchone()
            else:
                return None
        return _row_to_trust(row) if row else None

    def list_automation_trust(self, workspace_root: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if workspace_root is not None:
                rows = self._conn.execute(
                    "SELECT * FROM automation_trust WHERE workspace_root=? ORDER BY rel_path ASC",
                    (workspace_root,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM automation_trust ORDER BY workspace_root ASC, rel_path ASC"
                ).fetchall()
        return [_row_to_trust(r) for r in rows]

    # -- automation_runs ---------------------------------------------------
    def create_automation_run(self, run: dict[str, Any]) -> dict[str, Any]:
        now = _iso_now()
        diff_files_raw = run.get("diff_files_json")
        if diff_files_raw is None:
            diff_files_raw = json.dumps(list(run.get("diff_files") or []), ensure_ascii=False)
        elif not isinstance(diff_files_raw, str):
            diff_files_raw = json.dumps(list(diff_files_raw), ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """INSERT INTO automation_runs (
                    run_id, automation_id, thread_id, workspace_root, trigger_kind,
                    dedup_key, status, worktree_id, worktree_path, worktree_branch,
                    diff_files_json, diff_add, diff_del, cost_usd, pricing_source,
                    total_tokens, started_at, finished_at, created_at, updated_at, error_message
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run["run_id"],
                    run["automation_id"],
                    run.get("thread_id"),
                    run.get("workspace_root", ""),
                    run.get("trigger_kind", "manual"),
                    run.get("dedup_key"),
                    run.get("status", "queued"),
                    run.get("worktree_id"),
                    run.get("worktree_path"),
                    run.get("worktree_branch"),
                    diff_files_raw,
                    int(run.get("diff_add") or 0),
                    int(run.get("diff_del") or 0),
                    run.get("cost_usd"),
                    run.get("pricing_source"),
                    int(run.get("total_tokens") or 0),
                    run.get("started_at"),
                    run.get("finished_at"),
                    run.get("created_at") or now,
                    now,
                    run.get("error_message"),
                ),
            )
            self._conn.commit()
        return self.get_automation_run(run["run_id"])  # type: ignore[return-value]

    def update_automation_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_automation_run(run_id)
        if "diff_files" in fields:
            fields["diff_files_json"] = json.dumps(
                list(fields.pop("diff_files") or []), ensure_ascii=False
            )
        fields["updated_at"] = _iso_now()
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [run_id]
        with self._lock:
            self._conn.execute(f"UPDATE automation_runs SET {cols} WHERE run_id=?", vals)
            self._conn.commit()
        return self.get_automation_run(run_id)

    def get_automation_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM automation_runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return _row_to_run(row) if row else None

    def list_automation_runs(
        self,
        automation_id: str | None = None,
        *,
        workspace_root: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if automation_id is not None:
            clauses.append("automation_id=?")
            args.append(automation_id)
        if workspace_root is not None:
            clauses.append("workspace_root=?")
            args.append(workspace_root)
        if status is not None:
            clauses.append("status=?")
            args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.extend([int(limit), int(offset)])
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM automation_runs {where} "
                "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                args,
            ).fetchall()
        return [_row_to_run(r) for r in rows]

    def daily_automation_cost_usd(
        self,
        automation_id: str,
        date_str: str | None = None,
        *,
        exclude_run_id: str | None = None,
    ) -> float:
        day = date_str or _iso_now()[:10]
        sql = """SELECT COALESCE(SUM(cost_usd), 0.0) AS total
                 FROM automation_runs
                 WHERE automation_id=?
                   AND cost_usd IS NOT NULL
                   AND pricing_source != 'estimated_ratio'
                   AND substr(COALESCE(started_at, created_at), 1, 10) = ?"""
        args: list[Any] = [automation_id, day]
        if exclude_run_id is not None:
            sql += " AND run_id != ?"
            args.append(exclude_run_id)
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
        return float(row["total"]) if row else 0.0
