"""Automation trigger execution, cron scheduler, file watchers, and webhooks."""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
import os
import sys
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from ..errors import INVALID_PARAMS, UNAUTHORIZED, RpcError
from ..sandbox.subproc import run_sync
from .cron import (
    evaluate_wake_catchup,
    format_iso_utc,
    parse_iso_utc,
)
from .guardrails import (
    AUTOMATION_ALREADY_RUNNING,
    AUTOMATION_BUDGET_EXCEEDED,
    AUTOMATION_UNTRUSTED,
    PLUGIN_PERMISSION_DENIED,
    _default_lock_path,
    _iso_now,
    _match_glob,
    _uid,
    evaluate_budget_guardrails,
    render_dedup_key,
    verify_webhook_signature,
)
from .models import (
    ACTIVE_RUN_STATUSES,
    AutomationDefinition,
)
from .repo_loader import min_restrictive_sandbox_policy


class AutomationSchedulerMixin:
    """Mixin driving automation triggers, single-leader lock, watchers, webhooks, and cron ticks."""

    def _resolve_trigger_target(
        self, automation_id: str, workspace_root: str | None
    ) -> tuple[dict[str, Any], AutomationDefinition]:
        rec = self.get_automation(automation_id, workspace_root=workspace_root)
        if rec["source"] == "repo":
            if rec.get("validation_error"):
                raise RpcError(PLUGIN_PERMISSION_DENIED, str(rec["validation_error"]))
            if rec.get("trust_state") != "trusted":
                raise RpcError(
                    AUTOMATION_UNTRUSTED,
                    f"Repo automation {automation_id!r} is {rec.get('trust_state')}; explicit SHA-256 trust required",
                    {
                        "automation_id": automation_id,
                        "trust_state": rec.get("trust_state"),
                        "sha256": rec.get("sha256"),
                    },
                )
        defn = AutomationDefinition.model_validate(rec["definition"])
        if rec["source"] == "repo":
            ws = rec.get("workspace_root") or (
                str(Path(workspace_root).resolve()) if workspace_root else self.default_workspace
            )
            trust_row = None
            if rec.get("rel_path"):
                trust_row = self.store.get_automation_trust(ws, rel_path=rec["rel_path"])
            if trust_row is None:
                trust_row = self.store.get_automation_trust(ws, automation_id=defn.id)
            granted = trust_row.get("granted_policy") if trust_row else None
            if granted:
                eff_policy = min_restrictive_sandbox_policy(
                    defn.execution.sandbox_policy, str(granted)
                )
                defn.execution.sandbox_policy = eff_policy
                if isinstance(rec.get("definition"), dict) and isinstance(
                    rec["definition"].get("execution"), dict
                ):
                    rec["definition"]["execution"]["sandbox_policy"] = eff_policy
        self._validate_definition(defn)
        return rec, defn

    async def trigger_run(
        self,
        automation_id: str,
        *,
        workspace_root: str | None = None,
        trigger_kind: str = "manual",
        prompt_override: str | None = None,
        dedup_key: str | None = None,
        trigger_payload: dict[str, Any] | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Enqueue and execute an automation run subject to trust, dedup, cooldown, and concurrency rules."""
        rec, defn = self._resolve_trigger_target(automation_id, workspace_root)
        ws = rec.get("workspace_root") or (
            str(Path(workspace_root).resolve()) if workspace_root else self.default_workspace
        )

        # Dedup check
        eff_dedup = dedup_key or render_dedup_key(
            defn.guardrails.dedup_key_template,
            automation_id=defn.id,
            trigger_kind=trigger_kind,
            tick=_iso_now()[:16],
            payload=trigger_payload,
        )
        if eff_dedup:
            prior = [
                r
                for r in self.store.list_automation_runs(defn.id, limit=25)
                if r.get("dedup_key") == eff_dedup and r.get("status") != "cancelled"
            ]
            if prior:
                return {
                    "deduped": True,
                    "dedup_key": eff_dedup,
                    "existing_run": prior[0],
                    "run_id": prior[0]["run_id"],
                }

        # Cooldown check (skipped for explicit manual runs if desired? Keep uniform when cooldown_s > 0)
        if defn.guardrails.cooldown_s > 0 and trigger_kind != "manual":
            last_at = parse_iso_utc(rec.get("last_run_at"))
            if last_at is not None:
                elapsed = (datetime.datetime.now(datetime.UTC) - last_at).total_seconds()
                if elapsed < defn.guardrails.cooldown_s:
                    raise RpcError(
                        AUTOMATION_ALREADY_RUNNING,
                        f"Automation {defn.id!r} is in cooldown ({elapsed:.1f}s < {defn.guardrails.cooldown_s}s)",
                        {"automation_id": defn.id, "cooldown_s": defn.guardrails.cooldown_s},
                    )

        # Daily budget pre-check
        if defn.guardrails.max_cost_usd_per_day is not None:
            daily_spent = self.store.daily_automation_cost_usd(defn.id)
            if daily_spent >= defn.guardrails.max_cost_usd_per_day:
                raise RpcError(
                    AUTOMATION_BUDGET_EXCEEDED,
                    f"Automation {defn.id!r} reached max_cost_usd_per_day=${defn.guardrails.max_cost_usd_per_day:.2f}",
                    {"automation_id": defn.id, "daily_cost_usd": daily_spent},
                )

        # Concurrency policy check
        recent_runs = self.store.list_automation_runs(defn.id, limit=20)
        active = [r for r in recent_runs if r["status"] in ACTIVE_RUN_STATUSES]
        queued_now = [r for r in active if r["status"] == "queued"]
        running_now = [r for r in active if r["status"] in ("running", "awaiting_approval")]

        if running_now:
            policy = defn.guardrails.concurrency_policy
            if policy == "skip_if_running":
                raise RpcError(
                    AUTOMATION_ALREADY_RUNNING,
                    f"Automation {defn.id!r} already has an active run ({running_now[0]['run_id']})",
                    {"automation_id": defn.id, "active_run_id": running_now[0]["run_id"]},
                )
            if policy == "queue":
                if queued_now:
                    return queued_now[0]
                run_id = _uid("run")
                q_row = self.store.create_automation_run(
                    {
                        "run_id": run_id,
                        "automation_id": defn.id,
                        "workspace_root": ws,
                        "trigger_kind": trigger_kind,
                        "dedup_key": eff_dedup,
                        "status": "queued",
                    }
                )
                self._queued_kwargs[run_id] = (prompt_override, trigger_payload)
                self._emit("automation.run.updated", {"run": q_row})
                return q_row
            if policy == "cancel_previous":
                for act in running_now:
                    await self.cancel_run(act["run_id"])

        run_id = _uid("run")
        run_row = self.store.create_automation_run(
            {
                "run_id": run_id,
                "automation_id": defn.id,
                "workspace_root": ws,
                "trigger_kind": trigger_kind,
                "dedup_key": eff_dedup,
                "status": "queued",
            }
        )
        return await self._launch_run(
            run_row,
            defn,
            ws,
            prompt_override=prompt_override,
            trigger_payload=trigger_payload,
            wait=wait,
        )

    async def _launch_run(
        self,
        run_row: dict[str, Any],
        defn: AutomationDefinition,
        ws: str,
        *,
        prompt_override: str | None = None,
        trigger_payload: dict[str, Any] | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        run_id = run_row["run_id"]
        mutating = defn.execution.sandbox_policy != "read-only"
        iso_mode = defn.execution.worktree_isolation
        is_git = bool(ws and (Path(ws) / ".git").exists())

        worktree_id: str | None = None
        worktree_path: str | None = None
        worktree_branch: str | None = None
        exec_workspace = ws

        if mutating and iso_mode in ("required", "auto"):
            if iso_mode == "required" and not is_git and self._worktree_create is None:
                failed = self.store.update_automation_run(
                    run_id,
                    status="failed",
                    finished_at=_iso_now(),
                    error_message="worktree_isolation='required' requires a Git repository",
                )
                self._emit(
                    "automation.run.completed",
                    {
                        "run_id": run_id,
                        "automation_id": defn.id,
                        "automation_name": defn.name,
                        "thread_id": None,
                        "status": "failed",
                        "needs_review": False,
                    },
                )
                await self._deliver_sinks(
                    defn, failed or run_row, "Worktree isolation requires Git"
                )
                return failed or run_row

            if is_git or self._worktree_create is not None:
                wt_name = f"auto-{defn.id}-{run_id[-8:]}"
                wt_branch = f"auto/{defn.id}/{run_id}"
                try:
                    wt = await self._create_worktree(ws, wt_name, wt_branch)
                    worktree_id = str(wt.get("worktree_id") or wt_name)
                    worktree_path = str(wt.get("path") or "")
                    worktree_branch = str(wt.get("branch") or wt_branch)
                    if worktree_path:
                        exec_workspace = worktree_path
                except Exception as exc:  # noqa: BLE001
                    if iso_mode == "required":
                        failed = self.store.update_automation_run(
                            run_id,
                            status="failed",
                            finished_at=_iso_now(),
                            error_message=f"Failed to create isolated worktree: {exc}",
                        )
                        self._emit(
                            "automation.run.completed",
                            {
                                "run_id": run_id,
                                "automation_id": defn.id,
                                "automation_name": defn.name,
                                "thread_id": None,
                                "status": "failed",
                                "needs_review": False,
                            },
                        )
                        await self._deliver_sinks(defn, failed or run_row, str(exc))
                        return failed or run_row

        now_iso = _iso_now()
        run_row = (
            self.store.update_automation_run(
                run_id,
                status="running",
                worktree_id=worktree_id,
                worktree_path=worktree_path,
                worktree_branch=worktree_branch,
                started_at=now_iso,
            )
            or run_row
        )
        db_auto = self.store.get_automation(defn.id)
        if db_auto is not None:
            self.store.save_automation({**db_auto, "last_run_at": now_iso})

        self._emit(
            "automation.run.started",
            {
                "run_id": run_id,
                "automation_id": defn.id,
                "thread_id": run_row.get("thread_id"),
                "trigger_kind": run_row.get("trigger_kind"),
                "worktree_id": worktree_id,
            },
        )

        coro = self._execute_run(
            run_row,
            defn,
            root_workspace=ws,
            exec_workspace=exec_workspace,
            prompt_override=prompt_override,
            trigger_payload=trigger_payload,
        )
        if wait:
            await coro
            return self.store.get_automation_run(run_id) or run_row

        task = asyncio.create_task(coro)
        self._active_tasks[run_id] = task
        task.add_done_callback(lambda _t, rid=run_id: self._active_tasks.pop(rid, None))
        return run_row

    async def _execute_run(
        self,
        run_row: dict[str, Any],
        defn: AutomationDefinition,
        *,
        root_workspace: str,
        exec_workspace: str,
        prompt_override: str | None,
        trigger_payload: dict[str, Any] | None,
    ) -> None:
        run_id = run_row["run_id"]
        prompt = prompt_override if prompt_override is not None else defn.prompt
        started_mono = asyncio.get_running_loop().time()
        thread_id = run_row.get("thread_id")
        summary = ""
        final_status = "clean"
        err_msg: str | None = None
        cost_usd: float | None = None
        pricing_source: str | None = None
        total_tokens = 0
        turns_used = 1

        try:
            if self._run_executor is not None:
                coro = self._run_executor(
                    run=run_row,
                    definition=defn,
                    workspace_root=exec_workspace,
                    prompt=prompt,
                    trigger_payload=trigger_payload,
                )
                timeout_s = defn.guardrails.timeout_s
                if timeout_s is not None and timeout_s > 0:
                    res = await asyncio.wait_for(coro, timeout=timeout_s)
                else:
                    res = await coro
                res = dict(res or {})
                thread_id = res.get("thread_id") or thread_id
                summary = str(res.get("summary") or res.get("assistant_text") or "")
                pricing_source = res.get("pricing_source")
                raw_cost = res.get("cost_usd")
                total_tokens = int(res.get("total_tokens") or 0)
                turns_used = int(res.get("turns_used") or 1)
                elapsed_s = asyncio.get_running_loop().time() - started_mono
                daily_spent = self.store.daily_automation_cost_usd(defn.id, exclude_run_id=run_id)
                viol_status, viol_reason, cost_usd = evaluate_budget_guardrails(
                    defn.guardrails,
                    cost_usd=raw_cost,
                    pricing_source=pricing_source,
                    total_tokens=total_tokens,
                    turns_used=turns_used,
                    elapsed_s=elapsed_s,
                    daily_spent_usd=daily_spent,
                )
                if res.get("status") in ("budget_exceeded", "timed_out", "failed", "cancelled"):
                    final_status = str(res["status"])
                    err_msg = res.get("error_message")
                elif viol_status is not None:
                    final_status = viol_status
                    err_msg = viol_reason
                    if self._cancel_turn_fn and thread_id:
                        with contextlib.suppress(Exception):
                            await self._cancel_turn_fn(thread_id, None)
            else:
                summary = f"Completed automation {defn.name}"
        except TimeoutError:
            final_status = "timed_out"
            err_msg = f"Automation run exceeded timeout_s={defn.guardrails.timeout_s}"
            if self._cancel_turn_fn and thread_id:
                with contextlib.suppress(Exception):
                    await self._cancel_turn_fn(thread_id, None)
        except asyncio.CancelledError:
            final_status = "cancelled"
            err_msg = "Cancelled"
            if self._cancel_turn_fn and thread_id:
                with contextlib.suppress(Exception):
                    await self._cancel_turn_fn(thread_id, None)
        except Exception as exc:  # noqa: BLE001
            final_status = "failed"
            err_msg = f"{type(exc).__name__}: {exc}"

        # Inspect worktree diff if run finished cleanly in a worktree
        diff_files: list[str] = []
        diff_add = 0
        diff_del = 0
        mutating = defn.execution.sandbox_policy != "read-only"
        wt_path = run_row.get("worktree_path")
        wt_id = run_row.get("worktree_id")
        if final_status == "clean" and mutating and wt_path and Path(wt_path).exists():
            d_info = await self._inspect_worktree_diff(wt_path)
            diff_files = list(d_info.get("files") or [])
            diff_add = int(d_info.get("add") or 0)
            diff_del = int(d_info.get("del") or 0)
            if diff_files or diff_add > 0 or diff_del > 0:
                final_status = "needs_review"
            else:
                # Clean zero-diff worktree -> remove temporary worktree automatically
                if wt_id:
                    with contextlib.suppress(Exception):
                        await self._remove_worktree(root_workspace, wt_id, True)

        # Ensure honest null USD when pricing_source == "estimated_ratio"
        if pricing_source == "estimated_ratio":
            cost_usd = None

        updated = (
            self.store.update_automation_run(
                run_id,
                thread_id=thread_id,
                status=final_status,
                diff_files=diff_files,
                diff_add=diff_add,
                diff_del=diff_del,
                cost_usd=cost_usd,
                pricing_source=pricing_source,
                total_tokens=total_tokens,
                finished_at=_iso_now(),
                error_message=err_msg,
            )
            or run_row
        )
        self._emit(
            "automation.run.updated",
            {
                "run_id": run_id,
                "status": final_status,
                "cost_usd": cost_usd,
                "pricing_source": pricing_source,
                "diff_add": diff_add,
                "diff_del": diff_del,
            },
        )
        self._emit(
            "automation.run.completed",
            {
                "run_id": run_id,
                "automation_id": defn.id,
                "automation_name": defn.name,
                "thread_id": thread_id,
                "status": final_status,
                "needs_review": final_status == "needs_review",
            },
        )
        await self._deliver_sinks(defn, updated, summary)

        # Start next queued run if any
        if defn.guardrails.concurrency_policy == "queue":
            queued = [
                r
                for r in self.store.list_automation_runs(defn.id, status="queued", limit=5)
                if r["run_id"] != run_id
            ]
            if queued:
                nxt = queued[-1]
                q_prompt, q_payload = self._queued_kwargs.pop(nxt["run_id"], (None, None))
                await self._launch_run(
                    nxt,
                    defn,
                    nxt.get("workspace_root") or root_workspace,
                    prompt_override=q_prompt,
                    trigger_payload=q_payload,
                    wait=False,
                )

    # -- Mid-run guardrail & approval helpers for ServerKernel ------------
    def check_run_guardrails(
        self,
        run_id: str,
        *,
        cost_usd: float | None,
        pricing_source: str | None,
        total_tokens: int,
        turns_used: int,
    ) -> tuple[str | None, str | None]:
        """Check mid-run guardrails after ``llm/after-response``."""
        run_row = self.store.get_automation_run(run_id)
        if run_row is None:
            return None, None
        _, defn = self._resolve_trigger_target(
            run_row["automation_id"], run_row.get("workspace_root") or None
        )
        started = parse_iso_utc(run_row.get("started_at"))
        elapsed_s = (
            (datetime.datetime.now(datetime.UTC) - started).total_seconds() if started else 0.0
        )
        daily_spent = self.store.daily_automation_cost_usd(defn.id, exclude_run_id=run_id)
        viol_status, viol_reason, eff_cost = evaluate_budget_guardrails(
            defn.guardrails,
            cost_usd=cost_usd,
            pricing_source=pricing_source,
            total_tokens=total_tokens,
            turns_used=turns_used,
            elapsed_s=elapsed_s,
            daily_spent_usd=daily_spent,
        )
        self.store.update_automation_run(
            run_id,
            cost_usd=eff_cost,
            pricing_source=pricing_source,
            total_tokens=total_tokens,
        )
        return viol_status, viol_reason

    async def handle_unattended_approval(
        self,
        run_id: str,
        wait_for_decision: Callable[[], Awaitable[str]],
    ) -> str:
        """Handle approval requests on an automation thread per ``on_approval_required``."""
        run_row = self.store.get_automation_run(run_id)
        if run_row is None:
            return await wait_for_decision()
        _, defn = self._resolve_trigger_target(
            run_row["automation_id"], run_row.get("workspace_root") or None
        )
        if defn.execution.on_approval_required == "deny_and_continue":
            return "deny"

        self.store.update_automation_run(run_id, status="awaiting_approval")
        self._emit(
            "automation.run.updated",
            {"run_id": run_id, "status": "awaiting_approval"},
        )
        try:
            decision = await asyncio.wait_for(
                wait_for_decision(), timeout=defn.execution.approval_timeout_s
            )
            self.store.update_automation_run(run_id, status="running")
            self._emit("automation.run.updated", {"run_id": run_id, "status": "running"})
            return decision
        except TimeoutError:
            self.store.update_automation_run(
                run_id,
                status="timed_out",
                finished_at=_iso_now(),
                error_message="Approval timeout elapsed",
            )
            self._emit("automation.run.updated", {"run_id": run_id, "status": "timed_out"})
            return "deny"

    def acquire_scheduler_lock(self) -> bool:
        """Acquire a non-blocking OS file lock ensuring at most one active scheduler leader."""
        if self._lock_fd is not None:
            return True
        lp = self._lock_path or _default_lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lp), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            self._lock_fd = fd
            return True
        except OSError:
            os.close(fd)
            return False

    def release_scheduler_lock(self) -> None:
        """Release the OS scheduler leader lock held by this process, if any."""
        fd = self._lock_fd
        self._lock_fd = None
        if fd is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                with contextlib.suppress(OSError):
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                with contextlib.suppress(OSError):
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)

    async def tick_scheduler(self, *, now: datetime.datetime | None = None) -> list[dict[str, Any]]:
        """Evaluate all enabled ``schedule`` automations and fire due runs."""
        now_utc = now or datetime.datetime.now(datetime.UTC)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=datetime.UTC)
        fired: list[dict[str, Any]] = []

        for rec in self.list_automations(enabled=True):
            if rec.get("source") == "repo" and rec.get("trust_state") != "trusted":
                continue
            defn = AutomationDefinition.model_validate(rec["definition"])
            if defn.trigger.kind != "schedule" or not defn.trigger.cron:
                continue

            should_fire, nxt_dt, _ = evaluate_wake_catchup(
                defn.trigger.cron,
                timezone=defn.trigger.timezone,
                last_next_run_at=rec.get("next_run_at"),
                now=now_utc,
                missed_run_policy=defn.trigger.missed_run_policy,
                jitter_s=defn.trigger.jitter_s,
                automation_id=defn.id,
            )
            nxt_iso = format_iso_utc(nxt_dt)
            if rec["source"] == "user":
                db_row = self.store.get_automation(defn.id)
                if db_row is not None:
                    self.store.save_automation({**db_row, "next_run_at": nxt_iso})

            if should_fire:
                try:
                    run_res = await self.trigger_run(
                        defn.id,
                        workspace_root=rec.get("workspace_root") or None,
                        trigger_kind="schedule",
                        dedup_key=render_dedup_key(
                            defn.guardrails.dedup_key_template,
                            automation_id=defn.id,
                            trigger_kind="schedule",
                            tick=rec.get("next_run_at") or format_iso_utc(now_utc),
                        ),
                    )
                    fired.append(run_res)
                except RpcError:
                    pass
        return fired

    # -- Watchers: file_watch & git_event ---------------------------------
    def _scan_files_for_globs(
        self, workspace_root: str, globs: list[str]
    ) -> dict[str, tuple[int, int]]:
        root = Path(workspace_root)
        if not root.is_dir():
            return {}
        pats = globs or ["**/*"]
        skip_dirs = {".git", ".venv", "node_modules", "__pycache__"}
        worktrees_dir = os.path.normcase(os.path.normpath(str(root / ".tobi" / "worktrees")))
        snap: dict[str, tuple[int, int]] = {}
        stack: list[tuple[str, str]] = [(str(root), "")]
        while stack:
            cur_dir, rel_prefix = stack.pop()
            try:
                with os.scandir(cur_dir) as it:
                    for ent in it:
                        name = ent.name
                        rel = f"{rel_prefix}/{name}" if rel_prefix else name
                        try:
                            is_dir = ent.is_dir(follow_symlinks=False)
                        except OSError:
                            continue
                        if is_dir:
                            if name in skip_dirs:
                                continue
                            if (
                                name == "worktrees"
                                and os.path.normcase(os.path.normpath(ent.path)) == worktrees_dir
                            ):
                                continue
                            stack.append((ent.path, rel))
                        elif any(_match_glob(rel, pat) for pat in pats):
                            try:
                                st = ent.stat(follow_symlinks=False)
                                snap[rel] = (st.st_mtime_ns, st.st_size)
                            except OSError:
                                pass
            except OSError:
                continue
        return snap

    def _read_git_snapshot(self, workspace_root: str) -> tuple[str, str, str] | None:
        if not (Path(workspace_root) / ".git").exists():
            return None
        head = run_sync(
            ["git", "-C", workspace_root, "rev-parse", "HEAD"], cwd=workspace_root, timeout=10
        )
        branch = run_sync(
            ["git", "-C", workspace_root, "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=workspace_root,
            timeout=10,
        )
        status = run_sync(
            ["git", "-C", workspace_root, "status", "--porcelain"],
            cwd=workspace_root,
            timeout=10,
        )
        return (
            (head.stdout or "").strip() if head.returncode == 0 else "",
            (branch.stdout or "").strip() if branch.returncode == 0 else "",
            (status.stdout or "").strip() if status.returncode == 0 else "",
        )

    async def poll_watchers(self, *, now_ts: float | None = None) -> list[dict[str, Any]]:
        """Poll ``file_watch`` and ``git_event`` automations with debounce."""
        import time

        now = time.monotonic() if now_ts is None else now_ts
        fired: list[dict[str, Any]] = []

        for rec in self.list_automations(enabled=True):
            if rec.get("source") == "repo" and rec.get("trust_state") != "trusted":
                continue
            defn = AutomationDefinition.model_validate(rec["definition"])
            ws = rec.get("workspace_root") or self.default_workspace
            if not ws:
                continue

            if defn.trigger.kind == "file_watch":
                cur = self._scan_files_for_globs(ws, defn.trigger.globs)
                prev = self._file_snapshots.get(defn.id)
                if prev is None:
                    self._file_snapshots[defn.id] = cur
                    continue
                if cur != prev:
                    changed = sorted(set(cur.keys()) ^ set(prev.keys())) + sorted(
                        k for k in (set(cur.keys()) & set(prev.keys())) if cur[k] != prev[k]
                    )
                    self._file_snapshots[defn.id] = cur
                    self._pending_debounce[defn.id] = (
                        now,
                        "file_watch",
                        {"changed_files": changed[:50]},
                    )

            elif defn.trigger.kind == "git_event":
                cur_git = self._read_git_snapshot(ws)
                if cur_git is None:
                    continue
                prev_git = self._git_snapshots.get(defn.id)
                if prev_git is None:
                    self._git_snapshots[defn.id] = cur_git
                    continue
                if cur_git != prev_git:
                    events_wanted = set(defn.trigger.events or ["commit", "branch_change", "dirty"])
                    matched: list[str] = []
                    if cur_git[0] != prev_git[0] and "commit" in events_wanted:
                        matched.append("commit")
                    if cur_git[1] != prev_git[1] and (
                        "branch_change" in events_wanted or "checkout" in events_wanted
                    ):
                        matched.append("branch_change")
                    if cur_git[2] != prev_git[2] and "dirty" in events_wanted:
                        matched.append("dirty")
                    self._git_snapshots[defn.id] = cur_git
                    if matched:
                        self._pending_debounce[defn.id] = (
                            now,
                            "git_event",
                            {"events": matched, "head": cur_git[0], "branch": cur_git[1]},
                        )

            pend = self._pending_debounce.get(defn.id)
            if pend is not None:
                changed_at, tkind, tpayload = pend
                if (now - changed_at) >= defn.trigger.debounce_s:
                    self._pending_debounce.pop(defn.id, None)
                    try:
                        run_res = await self.trigger_run(
                            defn.id,
                            workspace_root=ws,
                            trigger_kind=tkind,
                            trigger_payload=tpayload,
                        )
                        fired.append(run_res)
                    except RpcError:
                        pass

        return fired

    # -- Signed Webhook Trigger -------------------------------------------
    async def handle_webhook(
        self,
        automation_id: str,
        raw_body: bytes,
        headers: Mapping[str, str],
        *,
        workspace_root: str | None = None,
    ) -> dict[str, Any]:
        """Verify an HMAC-SHA256 signed webhook request and trigger its bound automation."""
        rec, defn = self._resolve_trigger_target(automation_id, workspace_root)
        if defn.trigger.kind != "webhook":
            raise RpcError(
                INVALID_PARAMS,
                f"Automation {automation_id!r} does not use webhook trigger",
            )
        hdr_name = (defn.trigger.hmac_header or "X-Tobi-Signature-256").lower()
        sig_val = ""
        for k, v in headers.items():
            if k.lower() == hdr_name:
                sig_val = v
                break

        secret_ref = defn.trigger.secret_ref or ""
        secret = self._secret_lookup(secret_ref) if (self._secret_lookup and secret_ref) else None
        if not secret and secret_ref:
            secret = os.environ.get(secret_ref)
        if not secret or not verify_webhook_signature(secret, raw_body, sig_val):
            raise RpcError(
                UNAUTHORIZED,
                f"Invalid or missing HMAC-SHA256 webhook signature for {automation_id!r}",
                {"automation_id": automation_id, "header": defn.trigger.hmac_header},
            )

        payload: dict[str, Any] = {}
        if raw_body:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    payload = parsed
            except (UnicodeDecodeError, ValueError):
                payload = {"raw": raw_body.decode("utf-8", errors="replace")}

        return await self.trigger_run(
            defn.id,
            workspace_root=rec.get("workspace_root") or workspace_root,
            trigger_kind="webhook",
            trigger_payload=payload,
        )

    # -- Plugin Event Trigger ---------------------------------------------
    async def on_plugin_trigger_event(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """Dispatch a plugin-emitted trigger event to matching ``plugin_event`` automations."""
        plugin_id = str(event.get("plugin_id") or "")
        event_type = str(event.get("event_type") or "")
        payload = dict(event.get("payload") or {})
        dedup_key = event.get("dedup_key")
        ev_ws = event.get("workspace_root") or None

        if not event_type:
            return []

        triggered: list[dict[str, Any]] = []
        for rec in self.list_automations(workspace_root=ev_ws, enabled=True):
            if rec.get("source") == "repo" and rec.get("trust_state") != "trusted":
                continue
            defn = AutomationDefinition.model_validate(rec["definition"])
            if defn.trigger.kind != "plugin_event":
                continue
            if defn.trigger.event_type != event_type:
                continue
            if defn.trigger.plugin_id and defn.trigger.plugin_id != plugin_id:
                continue
            if defn.trigger.filter and not all(
                payload.get(fk) == fv for fk, fv in defn.trigger.filter.items()
            ):
                continue

            try:
                res = await self.trigger_run(
                    defn.id,
                    workspace_root=rec.get("workspace_root") or ev_ws,
                    trigger_kind="plugin_event",
                    dedup_key=dedup_key,
                    trigger_payload={"plugin_id": plugin_id, "event_type": event_type, **payload},
                )
                triggered.append(res)
            except RpcError:
                pass
        return triggered

    # -- Background Scheduler Loop ----------------------------------------
    async def start_scheduler(self) -> bool:
        """Start the background scheduler loop if this process acquires the leader lock."""
        if self._scheduler_task is not None and not self._scheduler_task.done():
            return True
        if not self.acquire_scheduler_lock():
            return False
        self._scheduler_stop.clear()
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())
        return True

    async def stop_scheduler(self) -> None:
        """Stop the background scheduler loop, cancel active run tasks, and release the lock."""
        self._scheduler_stop.set()
        if self._scheduler_task is not None:
            self._scheduler_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._scheduler_task
            self._scheduler_task = None
        for rid, task in list(self._active_tasks.items()):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            self._active_tasks.pop(rid, None)
        self.release_scheduler_lock()

    async def _scheduler_loop(self) -> None:
        while not self._scheduler_stop.is_set():
            try:
                await self.tick_scheduler()
                await self.poll_watchers()
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(
                    self._scheduler_stop.wait(), timeout=self.scheduler_interval_s
                )
            except TimeoutError:
                continue
