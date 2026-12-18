"""Automations execution engine (definition CRUD, trust, scheduling, Review Inbox)."""

from __future__ import annotations

import asyncio
import datetime
import inspect
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..errors import INVALID_PARAMS, RpcError
from ..stores.session_store import SessionStore
from .cron import (
    format_iso_utc,
    next_cron_tick,
    parse_cron,
    resolve_timezone,
)
from .guardrails import (
    AUTOMATION_ALREADY_RUNNING,
    AUTOMATION_BUDGET_EXCEEDED,
    AUTOMATION_NOT_FOUND,
    AUTOMATION_RUN_NOT_FOUND,
    AUTOMATION_UNTRUSTED,
    PLUGIN_PERMISSION_DENIED,
    STARTER_TEMPLATES,
    _iso_now,
    evaluate_budget_guardrails,
    re_slug,
    render_dedup_key,
    verify_webhook_signature,
)
from .models import (
    AutomationDefinition,
    AutomationRecord,
)
from .repo_loader import (
    SANDBOX_POLICY_RANK,
    min_restrictive_sandbox_policy,
    parse_automation_toml_bytes,
    scan_repo_automations,
    validate_repo_definition,
)
from .scheduler import AutomationSchedulerMixin
from .worktree_ops import AutomationWorktreeMixin


class AutomationEngine(AutomationWorktreeMixin, AutomationSchedulerMixin):
    """Coordinator for automation CRUD, SHA-256 repo trust, scheduling, and Review Inbox."""

    def __init__(
        self,
        store: SessionStore,
        *,
        workspace_root: str | None = None,
        run_executor: Callable[..., Awaitable[dict[str, Any]]] | None = None,
        worktree_create: Callable[[str, str, str], Awaitable[dict[str, Any]]] | None = None,
        worktree_apply: Callable[[str, str, str | None, str], Awaitable[dict[str, Any]]]
        | None = None,
        worktree_remove: Callable[[str, str, bool], Awaitable[dict[str, Any]]] | None = None,
        git_diff_fn: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        cancel_turn_fn: Callable[[str, str | None], Awaitable[Any]] | None = None,
        sink_invoker: Callable[
            [str, str, dict[str, Any], dict[str, Any], str, str], Awaitable[dict[str, Any]]
        ]
        | None = None,
        available_sinks_fn: Callable[[], list[dict[str, Any]]] | None = None,
        secret_lookup: Callable[[str], str | None] | None = None,
        emit_event: Callable[[str, dict[str, Any]], Any] | None = None,
        lock_path: Path | None = None,
        scheduler_interval_s: float = 15.0,
    ) -> None:
        self.store = store
        self.default_workspace = str(Path(workspace_root).resolve()) if workspace_root else ""
        self._run_executor = run_executor
        self._worktree_create = worktree_create
        self._worktree_apply = worktree_apply
        self._worktree_remove = worktree_remove
        self._git_diff_fn = git_diff_fn
        self._cancel_turn_fn = cancel_turn_fn
        self._sink_invoker = sink_invoker
        self._available_sinks_fn = available_sinks_fn
        self._secret_lookup = secret_lookup
        self._emit_cb = emit_event
        self._lock_path = lock_path
        self.scheduler_interval_s = scheduler_interval_s

        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._queued_kwargs: dict[str, tuple[str | None, dict[str, Any] | None]] = {}
        self._approval_events: dict[str, asyncio.Event] = {}
        self._scheduler_task: asyncio.Task[Any] | None = None
        self._scheduler_stop = asyncio.Event()
        self._lock_fd: int | None = None
        self._known_workspaces: set[str] = (
            {self.default_workspace} if self.default_workspace else set()
        )
        # Watcher state keyed by automation_id
        self._file_snapshots: dict[str, dict[str, tuple[int, int]]] = {}
        self._git_snapshots: dict[str, tuple[str, str, str]] = {}
        self._pending_debounce: dict[str, tuple[float, str, dict[str, Any]]] = {}

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        if self._emit_cb is None:
            return
        try:
            res = self._emit_cb(event, payload)
            if inspect.isawaitable(res):
                asyncio.create_task(res)
        except Exception:  # noqa: BLE001
            pass

    def register_workspace(self, workspace_root: str) -> None:
        """Track ``workspace_root`` so repo-shared ``.tobi/automations/*.toml`` files are scanned."""
        if workspace_root:
            self._known_workspaces.add(str(Path(workspace_root).resolve()))

    # -- Starter templates ------------------------------------------------
    def list_templates(self) -> list[dict[str, Any]]:
        """Return built-in starter automation templates as serializable dicts."""
        return [tpl.model_dump() for tpl in STARTER_TEMPLATES]

    # -- Definition CRUD & Trust -----------------------------------------
    def _validate_definition(self, defn: AutomationDefinition) -> None:
        if defn.trigger.kind == "schedule":
            if not defn.trigger.cron:
                raise RpcError(
                    INVALID_PARAMS,
                    f"Scheduled automation {defn.id!r} must provide trigger.cron",
                )
            parse_cron(defn.trigger.cron)
            resolve_timezone(defn.trigger.timezone)

    def _compute_initial_next_run(
        self, defn: AutomationDefinition, *, enabled: bool, now: datetime.datetime | None = None
    ) -> str | None:
        if not enabled or defn.trigger.kind != "schedule" or not defn.trigger.cron:
            return None
        nxt = next_cron_tick(
            defn.trigger.cron,
            timezone=defn.trigger.timezone,
            after=now,
            jitter_s=defn.trigger.jitter_s,
            automation_id=defn.id,
        )
        return format_iso_utc(nxt)

    def create(
        self,
        workspace_root: str,
        params: dict[str, Any],
        *,
        enabled: bool = True,
    ) -> dict[str, Any]:
        """Create and persist a new user-scoped automation definition."""
        ws = str(Path(workspace_root).resolve()) if workspace_root else self.default_workspace
        if ws:
            self.register_workspace(ws)
        raw_def = dict(params)
        if not raw_def.get("id"):
            slug = re_slug(str(raw_def.get("name") or "automation"))
            raw_def["id"] = f"{slug}-{uuid.uuid4().hex[:6]}"
        try:
            defn = AutomationDefinition.model_validate(raw_def)
        except Exception as exc:  # noqa: BLE001
            raise RpcError(INVALID_PARAMS, f"Invalid automation definition: {exc}") from None
        self._validate_definition(defn)
        if self.store.get_automation(defn.id) is not None:
            raise RpcError(INVALID_PARAMS, f"Automation {defn.id!r} already exists")

        next_run = self._compute_initial_next_run(defn, enabled=enabled)
        saved = self.store.save_automation(
            {
                "id": defn.id,
                "workspace_root": ws,
                "source": "user",
                "name": defn.name,
                "definition": defn.model_dump(),
                "enabled": enabled,
                "next_run_at": next_run,
            }
        )
        rec = self._row_to_record(saved)
        self._emit("automation.updated", {"automation": rec, "action": "created"})
        return rec

    def update(self, automation_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Patch a persisted user automation definition and recompute its next schedule."""
        existing = self.store.get_automation(automation_id)
        if existing is None:
            # Check if it's a repo automation (read-only via RPC)
            repo = self._find_repo_record(automation_id, patch.get("workspace_root"))
            if repo is not None:
                raise RpcError(
                    INVALID_PARAMS,
                    f"Repo-shared automation {automation_id!r} is defined in {repo.rel_path}; "
                    "edit the file and re-trust instead of updating via RPC",
                )
            raise RpcError(AUTOMATION_NOT_FOUND, f"Unknown automation: {automation_id!r}")

        cur_def = dict(existing.get("definition") or {})
        for key in ("name", "description", "icon", "prompt", "tags"):
            if key in patch and patch[key] is not None:
                cur_def[key] = patch[key]
        for sec in ("trigger", "execution", "guardrails", "delivery"):
            if isinstance(patch.get(sec), dict):
                merged = dict(cur_def.get(sec) or {})
                merged.update(patch[sec])
                cur_def[sec] = merged

        try:
            defn = AutomationDefinition.model_validate(cur_def)
        except Exception as exc:  # noqa: BLE001
            raise RpcError(INVALID_PARAMS, f"Invalid automation update: {exc}") from None
        self._validate_definition(defn)

        enabled = bool(patch["enabled"]) if "enabled" in patch else bool(existing["enabled"])
        next_run = self._compute_initial_next_run(defn, enabled=enabled)
        payload = {k: v for k, v in existing.items() if k != "definition_json"}
        saved = self.store.save_automation(
            {
                **payload,
                "name": defn.name,
                "definition": defn.model_dump(),
                "enabled": enabled,
                "next_run_at": next_run,
            }
        )
        rec = self._row_to_record(saved)
        self._emit("automation.updated", {"automation": rec, "action": "updated"})
        return rec

    def delete(self, automation_id: str) -> dict[str, Any]:
        """Delete a user automation by ``automation_id`` or raise ``AUTOMATION_NOT_FOUND``."""
        deleted = self.store.delete_automation(automation_id)
        if not deleted:
            raise RpcError(AUTOMATION_NOT_FOUND, f"Unknown automation: {automation_id!r}")
        self._emit("automation.updated", {"automation_id": automation_id, "action": "deleted"})
        return {"deleted": True, "automation_id": automation_id}

    def _find_repo_record(
        self, automation_id: str, workspace_root: str | None = None
    ) -> AutomationRecord | None:
        roots = (
            [str(Path(workspace_root).resolve())]
            if workspace_root
            else sorted(self._known_workspaces)
        )
        for ws in roots:
            for rec in scan_repo_automations(ws, self.store):
                if rec.id == automation_id:
                    return rec
        return None

    def _row_to_record(self, row: dict[str, Any]) -> dict[str, Any]:
        defn = AutomationDefinition.model_validate(row.get("definition") or {})
        runs = self.store.list_automation_runs(row["id"], limit=1)
        last_run = runs[0] if runs else None
        daily = self.store.daily_automation_cost_usd(row["id"])
        rec = AutomationRecord(
            id=row["id"],
            workspace_root=row.get("workspace_root", ""),
            source="user",
            definition=defn,
            enabled=bool(row.get("enabled", True)),
            next_run_at=row.get("next_run_at"),
            last_run_at=row.get("last_run_at"),
            daily_cost_usd=daily,
            daily_cost_date=_iso_now()[:10],
            created_at=row.get("created_at", ""),
            updated_at=row.get("updated_at", ""),
            last_run=last_run,
        )
        return rec.model_dump()

    def _repo_to_record_dict(self, rec: AutomationRecord) -> dict[str, Any]:
        runs = self.store.list_automation_runs(rec.id, workspace_root=rec.workspace_root, limit=1)
        rec.last_run = runs[0] if runs else None
        rec.daily_cost_usd = self.store.daily_automation_cost_usd(rec.id)
        rec.daily_cost_date = _iso_now()[:10]
        return rec.model_dump()

    def list_automations(
        self,
        *,
        workspace_root: str | None = None,
        source: str = "all",
        enabled: bool | None = None,
    ) -> list[dict[str, Any]]:
        """List user and/or repo-shared automations filtered by workspace, source, and enabled state."""
        if workspace_root:
            self.register_workspace(workspace_root)
        ws_filter = str(Path(workspace_root).resolve()) if workspace_root else None
        out: list[dict[str, Any]] = []
        if source in ("all", "user"):
            rows = self.store.list_automations(
                workspace_root=ws_filter, source="user", enabled=enabled
            )
            for r in rows:
                out.append(self._row_to_record(r))
        if source in ("all", "repo"):
            roots = [ws_filter] if ws_filter else sorted(self._known_workspaces)
            for ws in roots:
                for repo_rec in scan_repo_automations(ws, self.store):
                    if enabled is not None and repo_rec.enabled != enabled:
                        continue
                    out.append(self._repo_to_record_dict(repo_rec))
        return out

    def get_automation(
        self, automation_id: str, *, workspace_root: str | None = None
    ) -> dict[str, Any]:
        """Return a single user or repo automation along with its recent runs."""
        row = self.store.get_automation(automation_id)
        if row is not None:
            rec = self._row_to_record(row)
            rec["recent_runs"] = self.store.list_automation_runs(automation_id, limit=10)
            return rec
        repo = self._find_repo_record(automation_id, workspace_root)
        if repo is not None:
            rec = self._repo_to_record_dict(repo)
            rec["recent_runs"] = self.store.list_automation_runs(automation_id, limit=10)
            return rec
        raise RpcError(AUTOMATION_NOT_FOUND, f"Unknown automation: {automation_id!r}")

    def enable(self, automation_id: str, *, workspace_root: str | None = None) -> dict[str, Any]:
        """Enable a user automation or an already SHA-256-trusted repo automation."""
        row = self.store.get_automation(automation_id)
        if row is not None:
            defn = AutomationDefinition.model_validate(row["definition"])
            next_run = self._compute_initial_next_run(defn, enabled=True)
            saved = self.store.save_automation({**row, "enabled": True, "next_run_at": next_run})
            rec = self._row_to_record(saved)
            self._emit("automation.updated", {"automation": rec, "action": "enabled"})
            return rec

        repo = self._find_repo_record(automation_id, workspace_root)
        if repo is None:
            raise RpcError(AUTOMATION_NOT_FOUND, f"Unknown automation: {automation_id!r}")
        if repo.trust_state != "trusted":
            raise RpcError(
                AUTOMATION_UNTRUSTED,
                f"Repo automation {automation_id!r} has trust_state={repo.trust_state!r} and must be trusted before enabling",
                {
                    "automation_id": automation_id,
                    "trust_state": repo.trust_state,
                    "sha256": repo.sha256,
                },
            )
        if repo.validation_error:
            raise RpcError(PLUGIN_PERMISSION_DENIED, repo.validation_error)
        trust_row = self.store.get_automation_trust(repo.workspace_root, rel_path=repo.rel_path)
        assert trust_row is not None
        self.store.upsert_automation_trust({**trust_row, "enabled": True})
        repo.enabled = True
        rec = self._repo_to_record_dict(repo)
        self._emit("automation.updated", {"automation": rec, "action": "enabled"})
        return rec

    def disable(self, automation_id: str, *, workspace_root: str | None = None) -> dict[str, Any]:
        """Disable a user or repo automation without deleting its definition."""
        row = self.store.get_automation(automation_id)
        if row is not None:
            saved = self.store.save_automation({**row, "enabled": False, "next_run_at": None})
            rec = self._row_to_record(saved)
            self._emit("automation.updated", {"automation": rec, "action": "disabled"})
            return rec
        repo = self._find_repo_record(automation_id, workspace_root)
        if repo is None:
            raise RpcError(AUTOMATION_NOT_FOUND, f"Unknown automation: {automation_id!r}")
        trust_row = self.store.get_automation_trust(repo.workspace_root, rel_path=repo.rel_path)
        if trust_row is not None:
            self.store.upsert_automation_trust({**trust_row, "enabled": False})
        repo.enabled = False
        rec = self._repo_to_record_dict(repo)
        self._emit("automation.updated", {"automation": rec, "action": "disabled"})
        return rec

    def trust(
        self,
        workspace_root: str,
        automation_id: str,
        sha256: str,
        *,
        granted_sandbox_policy: str | None = None,
        enable: bool = True,
    ) -> dict[str, Any]:
        """Pin and trust a repo-shared ``.tobi/automations/*.toml`` file by its exact SHA-256 hash."""
        ws = str(Path(workspace_root).resolve())
        self.register_workspace(ws)
        repo = self._find_repo_record(automation_id, ws)
        if repo is None or not repo.rel_path:
            raise RpcError(AUTOMATION_NOT_FOUND, f"Unknown repo automation: {automation_id!r}")

        toml_path = Path(ws) / repo.rel_path
        raw_bytes = toml_path.read_bytes()
        defn, actual_sha = parse_automation_toml_bytes(
            raw_bytes, default_id=automation_id, strict_repo_policy=True
        )
        validate_repo_definition(defn)

        if actual_sha.lower() != (sha256 or "").strip().lower():
            raise RpcError(
                AUTOMATION_UNTRUSTED,
                f"SHA-256 mismatch while trusting {automation_id!r}: file changed on disk",
                {"expected_sha256": sha256, "actual_sha256": actual_sha},
            )

        self._validate_definition(defn)
        if granted_sandbox_policy is not None:
            clean_granted = str(granted_sandbox_policy).strip()
            if clean_granted not in SANDBOX_POLICY_RANK:
                raise RpcError(
                    INVALID_PARAMS,
                    f"Invalid granted_sandbox_policy: {granted_sandbox_policy!r}",
                )
            policy = min_restrictive_sandbox_policy(defn.execution.sandbox_policy, clean_granted)
        else:
            policy = defn.execution.sandbox_policy
        self.store.upsert_automation_trust(
            {
                "workspace_root": ws,
                "rel_path": repo.rel_path,
                "automation_id": defn.id,
                "trusted_sha256": actual_sha,
                "previous_definition_json": defn.model_dump(),
                "granted_policy": policy,
                "enabled": bool(enable),
            }
        )
        updated = self._find_repo_record(defn.id, ws)
        assert updated is not None
        rec = self._repo_to_record_dict(updated)
        self._emit("automation.updated", {"automation": rec, "action": "trusted"})
        return rec


__all__ = [
    "AUTOMATION_ALREADY_RUNNING",
    "AUTOMATION_BUDGET_EXCEEDED",
    "AUTOMATION_NOT_FOUND",
    "AUTOMATION_RUN_NOT_FOUND",
    "AUTOMATION_UNTRUSTED",
    "AutomationEngine",
    "STARTER_TEMPLATES",
    "evaluate_budget_guardrails",
    "render_dedup_key",
    "verify_webhook_signature",
]
