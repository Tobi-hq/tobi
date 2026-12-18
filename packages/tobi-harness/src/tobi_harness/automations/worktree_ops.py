"""Automation isolated worktree management, Review Inbox, and sink delivery."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..errors import INVALID_PARAMS, RpcError
from ..sandbox.subproc import run_sync
from .guardrails import (
    AUTOMATION_RUN_NOT_FOUND,
    _iso_now,
    _rmtree_force,
)
from .models import (
    ACTIVE_RUN_STATUSES,
    AutomationDefinition,
    SinkTargetSpec,
)


class AutomationWorktreeMixin:
    """Mixin providing isolated Git worktree lifecycle, Review Inbox actions, and sink fan-out."""

    async def _create_worktree(self, workspace_root: str, name: str, branch: str) -> dict[str, Any]:
        if self._worktree_create is not None:
            return await self._worktree_create(workspace_root, name, branch)
        wt_path = Path(workspace_root) / ".tobi" / "worktrees" / name
        wt_path.parent.mkdir(parents=True, exist_ok=True)
        res = run_sync(
            ["git", "-C", workspace_root, "worktree", "add", "-b", branch, str(wt_path)],
            cwd=workspace_root,
            timeout=60,
        )
        if res.returncode != 0:
            raise RpcError(INVALID_PARAMS, f"git worktree add failed: {res.stderr[:300]}")
        return {"worktree_id": name, "path": str(wt_path), "branch": branch}

    async def _remove_worktree(
        self, workspace_root: str, worktree_id: str, force: bool = True
    ) -> dict[str, Any]:
        if self._worktree_remove is not None:
            return await self._worktree_remove(workspace_root, worktree_id, force)
        wt_path = Path(workspace_root) / ".tobi" / "worktrees" / worktree_id
        args = ["git", "-C", workspace_root, "worktree", "remove", str(wt_path)]
        if force:
            args.append("--force")
        run_sync(args, cwd=workspace_root, timeout=60)
        run_sync(["git", "-C", workspace_root, "worktree", "prune"], cwd=workspace_root, timeout=30)
        if wt_path.exists():
            _rmtree_force(wt_path)
        return {"removed": True, "worktree_id": worktree_id}

    async def _inspect_worktree_diff(self, wt_path: str) -> dict[str, Any]:
        if self._git_diff_fn is not None:
            return await self._git_diff_fn(wt_path)
        num = run_sync(["git", "-C", wt_path, "diff", "--numstat", "HEAD"], cwd=wt_path, timeout=20)
        files: list[str] = []
        add_total = 0
        del_total = 0
        if num.returncode == 0:
            for line in (num.stdout or "").splitlines():
                parts = line.split("\t")
                if len(parts) >= 3:
                    a, d, fp = parts[0], parts[1], parts[2]
                    if a.isdigit():
                        add_total += int(a)
                    if d.isdigit():
                        del_total += int(d)
                    files.append(fp)
        untracked = run_sync(
            ["git", "-C", wt_path, "ls-files", "--others", "--exclude-standard"],
            cwd=wt_path,
            timeout=20,
        )
        if untracked.returncode == 0:
            for fp in (untracked.stdout or "").splitlines():
                clean = fp.strip()
                if clean and clean not in files:
                    files.append(clean)
                    try:
                        add_total += len(
                            (Path(wt_path) / clean)
                            .read_text(encoding="utf-8", errors="replace")
                            .splitlines()
                        )
                    except OSError:
                        pass
        return {"files": files, "add": add_total, "del": del_total}

    # -- Review Inbox actions ---------------------------------------------
    def list_runs(
        self,
        *,
        automation_id: str | None = None,
        workspace_root: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List persisted automation runs with optional automation/workspace/status filters."""
        ws = str(Path(workspace_root).resolve()) if workspace_root else None
        return self.store.list_automation_runs(
            automation_id, workspace_root=ws, status=status, limit=limit, offset=offset
        )

    def get_run(self, run_id: str) -> dict[str, Any]:
        """Fetch a single automation run record or raise ``AUTOMATION_RUN_NOT_FOUND``."""
        row = self.store.get_automation_run(run_id)
        if row is None:
            raise RpcError(AUTOMATION_RUN_NOT_FOUND, f"Unknown automation run: {run_id!r}")
        return row

    async def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Cancel an active automation run, abort its turn, and mark it ``cancelled``."""
        row = self.get_run(run_id)
        task = self._active_tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self._cancel_turn_fn and row.get("thread_id"):
            with contextlib.suppress(Exception):
                await self._cancel_turn_fn(row["thread_id"], None)
        updated = (
            self.store.update_automation_run(run_id, status="cancelled", finished_at=_iso_now())
            or row
        )
        self._emit("automation.run.updated", {"run_id": run_id, "status": "cancelled"})
        return updated

    async def apply_run(
        self,
        run_id: str,
        *,
        target_branch: str | None = None,
        mode: str = "merge",
        cleanup_worktree: bool = True,
    ) -> dict[str, Any]:
        """Apply a ``needs_review`` worktree run's diff into the workspace and mark it ``applied``."""
        row = self.get_run(run_id)
        if row["status"] != "needs_review":
            raise RpcError(
                AUTOMATION_RUN_NOT_FOUND,
                f"Run {run_id!r} cannot be applied in status {row['status']!r}",
            )
        ws = row.get("workspace_root") or self.default_workspace
        wt_id = row.get("worktree_id")
        wt_path = row.get("worktree_path")
        if self._worktree_apply is not None and wt_id:
            await self._worktree_apply(ws, wt_id, target_branch, mode)
        elif wt_path and Path(wt_path).exists():
            # Apply tracked diff + copy untracked files from worktree into workspace_root
            diff_res = run_sync(["git", "-C", wt_path, "diff", "HEAD"], cwd=wt_path, timeout=60)
            patch = diff_res.stdout or ""
            if patch:
                # Write patch into a temp file to pass to git apply without shell
                # (works even when ws is itself a Git worktree where .git is a file).
                fd, tmp_patch = tempfile.mkstemp(prefix="tobi-apply-", suffix=".patch")
                patch_file = Path(tmp_patch)
                fd_closed = False
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                        fd_closed = True
                        fh.write(patch)
                    proc = run_sync(["git", "-C", ws, "apply", str(patch_file)], cwd=ws, timeout=60)
                    if proc.returncode != 0:
                        raise RpcError(INVALID_PARAMS, f"git apply failed: {proc.stderr[:300]}")
                finally:
                    if not fd_closed:
                        with contextlib.suppress(OSError):
                            os.close(fd)
                    patch_file.unlink(missing_ok=True)
            untracked = run_sync(
                ["git", "-C", wt_path, "ls-files", "--others", "--exclude-standard"],
                cwd=wt_path,
                timeout=20,
            )
            for fp in (untracked.stdout or "").splitlines():
                rel = fp.strip()
                if not rel:
                    continue
                src_f = Path(wt_path) / rel
                dst_f = Path(ws) / rel
                if src_f.is_file():
                    dst_f.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_f, dst_f)

        if cleanup_worktree and wt_id:
            await self._remove_worktree(ws, wt_id, True)

        updated = self.store.update_automation_run(run_id, status="applied") or row
        self._emit("automation.run.updated", {"run_id": run_id, "status": "applied"})
        return updated

    async def discard_run(self, run_id: str) -> dict[str, Any]:
        """Discard a completed automation run, remove its worktree, and mark it ``discarded``."""
        row = self.get_run(run_id)
        if row["status"] in ("applied", "discarded") or row["status"] in ACTIVE_RUN_STATUSES:
            raise RpcError(
                AUTOMATION_RUN_NOT_FOUND,
                f"Run {run_id!r} cannot be discarded in status {row['status']!r}",
            )
        ws = row.get("workspace_root") or self.default_workspace
        wt_id = row.get("worktree_id")
        if wt_id:
            await self._remove_worktree(ws, wt_id, True)
        updated = self.store.update_automation_run(run_id, status="discarded") or row
        self._emit("automation.run.updated", {"run_id": run_id, "status": "discarded"})
        return updated

    # -- Delivery Sinks fan-out -------------------------------------------
    async def _deliver_sinks(
        self, defn: AutomationDefinition, run_row: dict[str, Any], summary: str
    ) -> list[dict[str, Any]]:
        if not defn.delivery.sinks or self._sink_invoker is None:
            return []
        available = self._available_sinks_fn() if self._available_sinks_fn else []
        results: list[dict[str, Any]] = []
        base_payload = {
            "run_id": run_row["run_id"],
            "automation_id": defn.id,
            "automation_name": defn.name,
            "thread_id": run_row.get("thread_id") or "",
            "status": run_row.get("status") or "",
            "summary": summary,
            "diff_add": int(run_row.get("diff_add") or 0),
            "diff_del": int(run_row.get("diff_del") or 0),
            "cost_usd": run_row.get("cost_usd"),
            "pricing_source": run_row.get("pricing_source"),
            "worktree_branch": run_row.get("worktree_branch"),
            "error_message": run_row.get("error_message"),
        }
        for raw_sink in defn.delivery.sinks:
            if isinstance(raw_sink, str):
                if ":" in raw_sink:
                    plugin_id, sink_id = raw_sink.split(":", 1)
                else:
                    sink_id = raw_sink
                    plugin_id = next(
                        (
                            str(s.get("plugin_id") or "")
                            for s in available
                            if s.get("sink_id") == sink_id
                        ),
                        "",
                    )
                config: dict[str, Any] = {}
            elif isinstance(raw_sink, SinkTargetSpec):
                sink_id = raw_sink.sink_id
                plugin_id = raw_sink.plugin_id or next(
                    (
                        str(s.get("plugin_id") or "")
                        for s in available
                        if s.get("sink_id") == sink_id
                    ),
                    "",
                )
                config = dict(raw_sink.config)
            else:
                continue
            if not plugin_id or not sink_id:
                continue
            try:
                res = await self._sink_invoker(
                    plugin_id,
                    sink_id,
                    {**base_payload, "config": config},
                    config,
                    str(run_row.get("thread_id") or ""),
                    str(run_row.get("workspace_root") or self.default_workspace),
                )
                results.append({"plugin_id": plugin_id, "sink_id": sink_id, "result": res})
            except Exception as exc:  # noqa: BLE001
                results.append({"plugin_id": plugin_id, "sink_id": sink_id, "error": str(exc)})
        return results
