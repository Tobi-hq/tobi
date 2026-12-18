"""Kernel bridges for automation worktrees, secrets, sinks, and unattended runs."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


class KernelAutomationsMixin:
    """Mixin bridging ``AutomationEngine`` callbacks to kernel threads, worktrees, and sinks."""

    def _lookup_automation_secret(self, secret_ref: str) -> str | None:
        if not secret_ref:
            return None
        env_val = os.environ.get(secret_ref)
        if env_val:
            return env_val
        raw = self.secret_store._read_raw()
        direct = raw.get(secret_ref)
        if isinstance(direct, str) and direct:
            return direct
        for ns in ("automations", "webhooks", "secrets"):
            sub = raw.get(ns)
            if isinstance(sub, dict):
                val = sub.get(secret_ref)
                if isinstance(val, str) and val:
                    return val
        return None

    async def handle_automation_webhook(
        self, automation_id: str, raw_body: bytes, headers: dict[str, str]
    ) -> dict[str, Any]:
        """Forward an incoming signed automation webhook payload to ``AutomationEngine``."""
        return await self.automations.handle_webhook(automation_id, raw_body, headers)

    async def _automation_worktree_create(
        self, workspace_root: str, name: str, branch: str
    ) -> dict[str, Any]:
        return await self._rpc_worktree_create(
            {"workspace_root": workspace_root, "name": name, "branch": branch}
        )

    async def _automation_worktree_apply(
        self,
        workspace_root: str,
        worktree_id: str,
        target_branch: str | None,
        mode: str,
    ) -> dict[str, Any]:
        import shutil

        from ..errors import invalid_params
        from ..sandbox.subproc import run_sync

        ws = str(Path(workspace_root).resolve())
        wt_path = Path(ws) / ".tobi" / "worktrees" / worktree_id
        if not wt_path.exists():
            raise invalid_params(f"unknown worktree_id: {worktree_id}")

        branch_res = run_sync(
            ["git", "-C", str(wt_path), "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(wt_path),
            timeout=15,
        )
        branch = (branch_res.stdout or "").strip() if branch_res.returncode == 0 else ""
        if branch and branch != "HEAD" and mode in ("merge", "cherry_pick"):
            ahead = run_sync(
                ["git", "-C", ws, "rev-list", "--count", f"HEAD..{branch}"],
                cwd=ws,
                timeout=15,
            )
            ahead_n = int((ahead.stdout or "0").strip() or 0) if ahead.returncode == 0 else 0
            if ahead_n > 0:
                git_cmd = (
                    ["git", "-C", ws, "merge", "--no-edit", branch]
                    if mode == "merge"
                    else ["git", "-C", ws, "cherry-pick", f"HEAD..{branch}"]
                )
                proc = run_sync(git_cmd, cwd=ws, timeout=60)
                if proc.returncode != 0:
                    raise invalid_params(f"git {mode} failed: {(proc.stderr or proc.stdout)[:300]}")

        diff_res = run_sync(
            ["git", "-C", str(wt_path), "diff", "HEAD"],
            cwd=str(wt_path),
            timeout=60,
        )
        patch = diff_res.stdout or ""
        if patch:
            patch_file = Path(ws) / ".git" / f"tobi-auto-apply-{worktree_id}.patch"
            patch_file.write_text(patch, encoding="utf-8")
            try:
                apply_res = run_sync(
                    ["git", "-C", ws, "apply", str(patch_file)],
                    cwd=ws,
                    timeout=60,
                )
                if apply_res.returncode != 0:
                    raise invalid_params(f"git apply failed: {apply_res.stderr[:300]}")
            finally:
                patch_file.unlink(missing_ok=True)

        untracked = run_sync(
            ["git", "-C", str(wt_path), "ls-files", "--others", "--exclude-standard"],
            cwd=str(wt_path),
            timeout=20,
        )
        for fp in (untracked.stdout or "").splitlines():
            rel = fp.strip()
            if not rel:
                continue
            src_f = wt_path / rel
            dst_f = Path(ws) / rel
            if src_f.is_file():
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_f, dst_f)

        return {"applied": True, "worktree_id": worktree_id, "mode": mode}

    async def _automation_worktree_remove(
        self, workspace_root: str, worktree_id: str, force: bool = True
    ) -> dict[str, Any]:
        res = await self._rpc_worktree_remove(
            {"workspace_root": workspace_root, "worktree_id": worktree_id, "force": force}
        )
        wt_path = Path(workspace_root) / ".tobi" / "worktrees" / worktree_id
        if wt_path.exists():
            import shutil

            shutil.rmtree(wt_path, ignore_errors=True)
        return res

    async def _automation_cancel_turn(self, thread_id: str, turn_id: str | None = None) -> Any:
        if thread_id in self.threads:
            return await self._rpc_turn_cancel({"thread_id": thread_id, "turn_id": turn_id})
        return None

    async def _automation_invoke_sink(
        self,
        plugin_id: str,
        sink_id: str,
        payload: dict[str, Any],
        config: dict[str, Any],
        thread_id: str,
        workspace_root: str,
    ) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        return await self.plugin_host.invoke_sink(
            plugin_id,
            sink_id,
            payload,
            config=config,
            thread_id=thread_id,
            workspace_root=workspace_root,
        )

    async def _automation_run_executor(
        self,
        *,
        run: dict[str, Any],
        definition: Any,
        workspace_root: str,
        prompt: str,
        trigger_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from ..automations.repo_loader import min_restrictive_sandbox_policy

        await self._ensure_stable_plugins_loaded()
        exec_spec = definition.execution
        sandbox_policy = getattr(exec_spec, "sandbox_policy", "workspace-write")
        # Defense-in-depth: enforce persisted repo automation granted_policy cap at execution time.
        auto_id = getattr(definition, "id", None)
        trust_ws = str(run.get("workspace_root") or workspace_root or "")
        store = getattr(self, "store", None)
        if auto_id and trust_ws and store is not None and store.get_automation(auto_id) is None:
            trust_row = store.get_automation_trust(trust_ws, automation_id=auto_id)
            if trust_row is None:
                try:
                    resolved_ws = str(Path(trust_ws).resolve())
                except OSError:
                    resolved_ws = trust_ws
                if resolved_ws != trust_ws:
                    trust_row = store.get_automation_trust(resolved_ws, automation_id=auto_id)
            if trust_row and trust_row.get("granted_policy"):
                sandbox_policy = min_restrictive_sandbox_policy(
                    sandbox_policy, str(trust_row["granted_policy"])
                )
        create_params: dict[str, Any] = {
            "workspace_root": workspace_root,
            "title": f"Automation: {definition.name}",
            "sandbox_policy": sandbox_policy,
            "approval_policy": getattr(exec_spec, "approval_policy", "on-request"),
            "sandbox_backend": getattr(exec_spec, "sandbox_backend", "local-os"),
            "automation_id": definition.id,
            "run_id": run["run_id"],
        }
        sandbox_cfg = getattr(exec_spec, "sandbox_config", None)
        if sandbox_cfg:
            create_params["sandbox_config"] = sandbox_cfg
        if getattr(exec_spec, "model", None):
            create_params["model"] = exec_spec.model
        if getattr(exec_spec, "profile", None):
            create_params["profile"] = exec_spec.profile
        if getattr(exec_spec, "provider", None):
            create_params["provider"] = exec_spec.provider

        created = await self._rpc_thread_create(create_params)
        thread_id = str(created["thread_id"])
        st = self._require_thread(thread_id)
        self.store.update_automation_run(run["run_id"], thread_id=thread_id)

        await self._rpc_turn_start({"thread_id": thread_id, "prompt": prompt})
        if st.active_task is not None:
            await st.active_task

        summary = st.automation_assistant_text
        if not summary:
            for ev in reversed(self.store.events_since(thread_id, 0)):
                p = ev.get("payload") or {}
                if ev.get("event") == "item.completed" and p.get("kind") == "assistant_message":
                    summary = str(p.get("text") or "")
                    break

        pricing_source = st.cost_model.pricing_source
        cost_usd = None if pricing_source == "estimated_ratio" else st.cost_model.session_cost_usd
        out: dict[str, Any] = {
            "thread_id": thread_id,
            "summary": summary,
            "cost_usd": cost_usd,
            "pricing_source": pricing_source,
            "total_tokens": st.automation_total_tokens,
            "turns_used": max(1, st.automation_llm_turns or st.turn_index),
        }
        if st.automation_guardrail_status is not None:
            out["status"] = st.automation_guardrail_status
            out["error_message"] = st.automation_guardrail_reason
        else:
            for ev in reversed(self.store.events_since(thread_id, 0)):
                if ev.get("event") == "error":
                    err_info = (ev.get("payload") or {}).get("error") or {}
                    out["status"] = "failed"
                    out["error_message"] = str(err_info.get("message") or "Turn failed")
                    break
        return out
